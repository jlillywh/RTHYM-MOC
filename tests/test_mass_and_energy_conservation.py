"""Global & local mass-conservation and mechanical-energy conservation audits (Milestone 3).

Verifies fundamental physical conservation laws across RTHYM-MOC:
1. Local Kirchhoff junction mass conservation at every step (to < 1e-9 cfs) across
   branched/looped networks with constant and time-varying demands.
2. Surge-device mass conservation:
   - Standpipe: A_s * (H_end - H_start) == integral (Q_in - Q_out) dt
   - HydropneumaticTank: -(V_g_end - V_g_start) == integral Q_tank dt
   - DVCM cavity: V_c(t) == integral (Q_out - Q_in) dt across open-grow-collapse cycles.
3. Pipe mechanical energy conservation + friction dissipation balance:
     E(t) = integral_0^L [ (g*A)/(2*a^2) * (H - H0)^2 + (A/(2*g)) * V^2 ] dx
   verifying E(t) + integral_0^t P_fric(tau) dtau == E(0) within 1.5% on a
   damped reservoir-pipe-closed-valve free oscillation.
4. Strict passivity (no spurious energy creation) across all friction models
   (Steady, QuasiSteady, VardyBrownIIR, Vitkovsky, VitkovskyCorrected),
   viscoelastic pipe walls, and Courant interpolation mode.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _node(node_id: str, node_type: str, **kwargs: float) -> rm.NodeInput:
    n = rm.NodeInput()
    n.id = node_id
    n.type = node_type
    for k, v in kwargs.items():
        setattr(n, k, v)
    return n


def _pipe(
    pipe_id: str,
    from_node: str,
    to_node: str,
    length_ft: float,
    diameter_in: float,
    *,
    roughness: float = 120.0,
    flow_gpm: float = 0.0,
) -> rm.PipeInput:
    p = rm.PipeInput()
    p.id = pipe_id
    p.from_node = from_node
    p.to_node = to_node
    p.length = length_ft
    p.diameter = diameter_in
    p.roughness = roughness
    p.flow_gpm = flow_gpm
    return p


def test_kirchhoff_junction_mass_conservation_every_step() -> None:
    """Branched + looped network satisfies sum(Q_in) - sum(Q_out) == Q_demand to < 1e-9 cfs at every step."""
    # Network: R1 -> J1 -> (P2 -> J2, P3 -> J2) loop, plus J2 -> P4 -> R2
    # J1 has a time-varying demand schedule; J2 has constant demand 150 GPM.
    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=250.0))
    solver.add_node(_node("J1", "Junction", head=240.0, demand=100.0))
    solver.add_node(_node("J2", "Junction", head=225.0, demand=150.0))
    solver.add_node(_node("R2", "PressureBoundary", head=200.0))

    pipes_meta = [
        ("P1", "R1", "J1", 800.0, 16.0, 800.0),
        ("P2", "J1", "J2", 1200.0, 12.0, 400.0),
        ("P3", "J1", "J2", 1600.0, 10.0, 300.0),
        ("P4", "J2", "R2", 800.0, 14.0, 550.0),
    ]
    areas: dict[str, float] = {}
    for pid, fn, tn, L, d_in, q in pipes_meta:
        solver.add_pipe(_pipe(pid, fn, tn, L, d_in, roughness=120.0, flow_gpm=q))
        areas[pid] = math.pi * (d_in / 24.0) ** 2

    # Schedule on J1: 100 GPM -> 350 GPM ramp -> 50 GPM drop
    sched = [(0.0, 100.0), (0.5, 100.0), (1.0, 350.0), (1.5, 50.0), (3.0, 50.0)]
    solver.set_demand_schedule("J1", sched)
    dt = 0.01
    res = solver.run(total_time=2.5, dt=dt, record_pipe_profiles=True)

    t = np.asarray(res["time"])
    v_prof = {pid: np.asarray(res["pipe_profile_velocity_fps"][pid]) for pid in areas}

    # Expected J1 demand at each step (applied at start of step: t_now = step * dt = t[k] - dt)
    t_sched = np.array([p[0] for p in sched])
    q_sched = np.array([p[1] for p in sched])
    q_j1_expected_cfs = np.interp(t - dt, t_sched, q_sched) * rm.GPM_TO_CFS
    q_j2_expected_cfs = np.full_like(t, 150.0 * rm.GPM_TO_CFS)

    # J1: P1 enters (index -1), P2 & P3 leave (index 0)
    net_j1_cfs = (
        v_prof["P1"][:, -1] * areas["P1"]
        - v_prof["P2"][:, 0] * areas["P2"]
        - v_prof["P3"][:, 0] * areas["P3"]
    )
    # J2: P2 & P3 enter (index -1), P4 leaves (index 0)
    net_j2_cfs = (
        v_prof["P2"][:, -1] * areas["P2"]
        + v_prof["P3"][:, -1] * areas["P3"]
        - v_prof["P4"][:, 0] * areas["P4"]
    )

    err_j1 = float(np.max(np.abs(net_j1_cfs - q_j1_expected_cfs)))
    err_j2 = float(np.max(np.abs(net_j2_cfs - q_j2_expected_cfs)))
    assert err_j1 < 1e-9, f"J1 Kirchhoff continuity violated: max residual {err_j1:.3e} cfs"
    assert err_j2 < 1e-9, f"J2 Kirchhoff continuity violated: max residual {err_j2:.3e} cfs"


def test_standpipe_and_hpt_cumulative_volume_conservation() -> None:
    """Cumulative pipe net inflow matches stored volume change in Standpipe and HPT to < 1e-6 ft^3."""
    dt = 0.01
    D_in = 12.0
    A_p = math.pi * (D_in / 24.0) ** 2

    # 1. Standpipe mass balance
    A_s = 5.0
    s_sp = rm.MOCSolver()
    s_sp.add_node(_node("R1", "PressureBoundary", head=150.0))
    s_sp.add_node(_node("SP1", "Standpipe", elevation=0.0, head=150.0, tank_area=A_s))
    s_sp.add_node(_node("R2", "PressureBoundary", head=150.0))
    s_sp.add_pipe(_pipe("P1", "R1", "SP1", 800.0, D_in, roughness=120.0, flow_gpm=0.0))
    s_sp.add_pipe(_pipe("P2", "SP1", "R2", 800.0, D_in, roughness=120.0, flow_gpm=0.0))
    s_sp.set_head_schedule("R1", [(0.0, 150.0), (0.1, 180.0), (3.0, 180.0)])
    res_sp = s_sp.run(total_time=3.0, dt=dt, record_pipe_profiles=True)

    v1_end = np.asarray(res_sp["pipe_profile_velocity_fps"]["P1"])[:, -1]
    v2_beg = np.asarray(res_sp["pipe_profile_velocity_fps"]["P2"])[:, 0]
    vol_in_sp = float(np.sum((v1_end - v2_beg) * A_p) * dt)
    level_end = s_sp.get_standpipe_level("SP1")
    vol_stored_sp = A_s * (level_end - 150.0)
    assert abs(vol_in_sp - vol_stored_sp) < 1e-6, (
        f"Standpipe mass conservation error: integral(Q*dt)={vol_in_sp:.8f} ft^3 vs dV={vol_stored_sp:.8f} ft^3"
    )

    # 2. HydropneumaticTank mass balance
    V_g0 = 30.0
    s_hpt = rm.MOCSolver()
    s_hpt.add_node(_node("R1", "PressureBoundary", head=150.0))
    s_hpt.add_node(
        _node(
            "HPT",
            "HydropneumaticTank",
            elevation=0.0,
            head=150.0,
            diameter=6.0,
            gas_volume=V_g0,
            tank_volume=100.0,
            polytropic_n=1.2,
            loss_coeff_in=0.7,
            loss_coeff_out=0.8,
        )
    )
    s_hpt.add_pipe(_pipe("P1", "R1", "HPT", 800.0, D_in, roughness=120.0, flow_gpm=0.0))
    s_hpt.set_head_schedule("R1", [(0.0, 150.0), (0.1, 200.0), (1.5, 110.0), (3.0, 110.0)])
    res_hpt = s_hpt.run(total_time=3.0, dt=dt, record_pipe_profiles=True)

    v_in_hpt = np.asarray(res_hpt["pipe_profile_velocity_fps"]["P1"])[:, -1]
    vol_in_hpt = float(np.sum(v_in_hpt * A_p) * dt)
    vg_end = s_hpt.get_node_gas_volume("HPT")
    vol_stored_hpt = V_g0 - vg_end
    assert abs(vol_in_hpt - vol_stored_hpt) < 1e-6, (
        f"HPT mass conservation error: integral(Q*dt)={vol_in_hpt:.8f} ft^3 vs -dVg={vol_stored_hpt:.8f} ft^3"
    )


def test_dvcm_cavity_mass_balance_across_open_grow_collapse_cycle() -> None:
    """DVCM cavity volume step matches (Q_out - Q_in)*dt to machine precision across active cycle."""
    L = 1000.0
    D_in = 12.0
    A_p = math.pi * (D_in / 24.0) ** 2
    Q0 = 2000.0
    H_res = 180.0
    dt = 0.001

    solver = rm.MOCSolver()
    solver.set_friction_model(rm.TransientFrictionModel.Steady)
    solver.set_cavitation_model(rm.CavitationModel.DVCM)
    solver.add_node(_node("R1", "PressureBoundary", head=H_res))
    solver.add_node(_node("V1", "Valve", head=H_res - 5.0, diameter=D_in, current_setting=0.0))
    solver.add_pipe(_pipe("P1", "R1", "V1", L, D_in, roughness=130.0, flow_gpm=Q0))

    res = solver.run(total_time=4.0, dt=dt, p_vapor_psi=-14.0, record_pipe_profiles=True)
    v_cav = np.asarray(res["node_cavity_volume"]["V1"])
    active = np.asarray(res["node_cavity_active"]["V1"])
    collapses = np.asarray(res["node_cavity_collapse_count"]["V1"])
    v_end = np.asarray(res["pipe_profile_velocity_fps"]["P1"])[:, -1]

    assert int(collapses[-1]) >= 1, "Expected at least one full cavity collapse cycle"
    assert float(np.max(v_cav)) > 0.1, "Expected measurable vapor cavity"

    # At every active step k, V_c[k] - V_c[k-1] == (0 - Q_in[k]) * dt = -A_p * v_end[k] * dt
    active_steps = np.where(active == 1)[0]
    assert len(active_steps) > 50
    max_step_err = 0.0
    for k in active_steps:
        v_prev = float(v_cav[k - 1]) if k > 0 else 0.0
        expected_dv = -A_p * float(v_end[k]) * dt
        err = abs((float(v_cav[k]) - v_prev) - expected_dv)
        if err > max_step_err:
            max_step_err = err
    assert max_step_err < 1e-12, f"DVCM cavity continuity residual {max_step_err:.3e} ft^3 >= 1e-12"


def _pipe_energy_and_friction_series(
    res: dict,
    pipe_id: str,
    H0: float,
    D_in: float,
    f_darcy: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute pipe mechanical energy E(t) [ft^4] and friction dissipation power P_f(t) [ft^4/s]."""
    H = np.asarray(res["pipe_profile_head"][pipe_id])
    V = np.asarray(res["pipe_profile_velocity_fps"][pipe_id])
    x = np.asarray(res["pipe_profile_chainage_ft"][pipe_id])
    a = float(res["pipe_wave_speed_adjusted_fps"][pipe_id])
    D_ft = D_in / 12.0
    A = math.pi * (D_ft * 0.5) ** 2
    g = rm.G_FT_S2

    # Specific energy density per unit length (divided by rho*g):
    #   e_pot = (g*A / (2*a^2)) * (H - H0)^2
    #   e_kin = (A / (2*g)) * V^2
    e_density = (g * A / (2.0 * a * a)) * ((H - H0) ** 2) + (A / (2.0 * g)) * (V**2)
    energy_t = np.trapezoid(e_density, x, axis=1)

    # Friction dissipation power per unit weight: P_f = integral (f*A / (2*g*D)) * |V|^3 dx
    p_density = (f_darcy * A / (2.0 * g * D_ft)) * (np.abs(V) ** 3)
    power_fric_t = np.trapezoid(p_density, x, axis=1)
    return energy_t, power_fric_t


def _run_closed_valve_free_decay(
    *,
    hw_c: float,
    friction_model: rm.TransientFrictionModel,
    total_time: float = 10.0,
    dt: float = 0.005,
    interp: bool = False,
    creep: list[tuple[float, float]] | None = None,
) -> tuple[dict, float, float]:
    """Reservoir-pipe-closed-valve free oscillation with zero boundary power relative to H0."""
    L = 2000.0
    D_in = 12.0
    D_ft = D_in / 12.0
    A = math.pi * (D_ft * 0.5) ** 2
    V0 = 2.0
    Q0_gpm = (V0 * A) / rm.GPM_TO_CFS
    H0 = 400.0

    solver = rm.MOCSolver()
    solver.set_interpolation_mode(interp)
    solver.set_max_wave_speed_distortion(-1.0)
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=H0))
    solver.add_node(_node("V1", "Valve", elevation=0.0, head=H0, diameter=D_in, current_setting=0.0))

    p1 = _pipe("P1", "R1", "V1", L, D_in, roughness=hw_c, flow_gpm=Q0_gpm)
    if creep:
        p1.youngs_modulus = 207_400.0  # HDPE-like elastic modulus (psi)
        p1.wall_thickness = 1.0
        for comp, tau in creep:
            p1.add_creep_element(comp, tau)
    solver.add_pipe(p1)

    res = solver.run(
        total_time=total_time,
        dt=dt,
        friction_model=friction_model,
        record_pipe_profiles=True,
    )
    f_used = solver.get_pipe_friction_factor("P1")
    return res, H0, f_used


def test_mechanical_energy_conservation_and_friction_dissipation_balance() -> None:
    """In frictionless & damped free oscillation, E(t) + integral(P_fric dt) == E(0) within 1.5%."""
    dt = 0.005

    # 1. Near-frictionless standing wave (HW C=10000 -> f_min=0.001): E(t) conserved within 2% over 5 periods
    res_fl, H0, f_fl = _run_closed_valve_free_decay(
        hw_c=10000.0,
        friction_model=rm.TransientFrictionModel.Steady,
        total_time=10.0,  # 5 full periods (4L/a = 2.0 s)
        dt=dt,
    )
    e_fl, p_fl = _pipe_energy_and_friction_series(res_fl, "P1", H0, 12.0, f_fl)
    e0_fl = float(e_fl[0])
    cum_diss_fl = np.cumsum(p_fl) * dt
    total_budget_fl = e_fl + cum_diss_fl
    rel_budget_err_fl = float(np.max(np.abs(total_budget_fl - e0_fl)) / e0_fl)
    assert float(e_fl[-1]) / e0_fl > 0.96, (
        f"Near-frictionless standing wave lost too much energy over 5 periods: {e_fl[-1]/e0_fl:.4f}"
    )
    assert rel_budget_err_fl < 0.015, (
        f"Near-frictionless energy+dissipation budget drifted by {rel_budget_err_fl:.3%}"
    )

    # 2. Moderately damped pipe (HW C=90, >25% energy dissipated): E(t) + int(P_fric dt) == E(0) within 1.5%
    res_d, H0_d, f_d = _run_closed_valve_free_decay(
        hw_c=90.0,
        friction_model=rm.TransientFrictionModel.Steady,
        total_time=10.0,
        dt=dt,
    )
    e_d, p_d = _pipe_energy_and_friction_series(res_d, "P1", H0_d, 12.0, f_d)
    e0_d = float(e_d[0])
    cum_diss_d = np.cumsum(p_d) * dt
    # Confirm significant friction dissipation actually occurred
    assert float(e_d[-1]) < 0.75 * e0_d, (
        f"Expected >25% friction dissipation at C=90, got E_end/E0={e_d[-1]/e0_d:.3f}"
    )
    total_budget_d = e_d + cum_diss_d
    rel_budget_err_d = float(np.max(np.abs(total_budget_d - e0_d)) / e0_d)
    assert rel_budget_err_d < 0.015, (
        f"Damped pipe energy+dissipation budget drifted by {rel_budget_err_d:.3%}"
    )


@pytest.mark.parametrize(
    ("label", "fm", "interp", "creep"),
    [
        ("Steady", rm.TransientFrictionModel.Steady, False, None),
        ("QuasiSteady", rm.TransientFrictionModel.QuasiSteady, False, None),
        ("VardyBrownIIR", rm.TransientFrictionModel.VardyBrownIIR, False, None),
        ("Vitkovsky", rm.TransientFrictionModel.Vitkovsky, False, None),
        ("VitkovskyCorrected", rm.TransientFrictionModel.VitkovskyCorrected, False, None),
        ("Interpolated_Cr0.75", rm.TransientFrictionModel.Steady, True, None),
        ("Viscoelastic_HDPE", rm.TransientFrictionModel.QuasiSteady, False, [(1.0e-10, 0.05), (1.0e-10, 0.5)]),
    ],
)
def test_passive_energy_decay_across_all_dissipation_models(
    label: str,
    fm: rm.TransientFrictionModel,
    interp: bool,
    creep: list[tuple[float, float]] | None,
) -> None:
    """No active friction, viscoelastic, or interpolation model may create spurious mechanical energy."""
    dt = 0.005 if not interp else 0.0075  # 0.0075 on L=2000 -> N=66, Cr=0.99 (or use capped Cr)
    res, H0, f_used = _run_closed_valve_free_decay(
        hw_c=120.0,
        friction_model=fm,
        total_time=12.0,
        dt=dt,
        interp=interp,
        creep=creep,
    )
    energy_t, _ = _pipe_energy_and_friction_series(res, "P1", H0, 12.0, f_used)
    e0 = float(energy_t[0])
    assert e0 > 0.0

    # No spurious energy creation at any time step
    max_ratio = float(np.max(energy_t) / e0)
    assert max_ratio <= 1.005, (
        f"{label}: spurious energy growth detected: max E(t)/E(0) = {max_ratio:.5f}"
    )
    # Net energy must decay strictly over 12 s
    assert float(energy_t[-1]) < 0.90 * e0, (
        f"{label}: expected net passive decay over 12 s, got E_end/E0 = {energy_t[-1]/e0:.4f}"
    )
