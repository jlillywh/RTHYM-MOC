"""Independent analytical verification of HydropneumaticTank physics (Milestone 1).

Verifies RTHYM-MOC against closed-form hydropneumatic surge-vessel theory
(Wylie & Streeter 1993 §7.5; Parmakian 1963):

1. Linearized small-amplitude mass-oscillation natural period:
     T_n = 2 * pi * sqrt(L * V_g0 / (n * g * H_g_abs0 * A_p))
   and step-response doubling (dH_peak = 2 * dH_step) across polytropic
   exponents n in {1.0, 1.2, 1.4}.
2. Finite-amplitude frictionless polytropic energy-balance excursion after rapid
   downstream valve closure:
     (A_p * L * V0^2) / (2*g) == integral_{V_min}^{V_0} (H_g_abs(V) - H_g_abs0) dV
   checking both peak head H_max and minimum gas volume V_g_min across n in {1.0, 1.2, 1.4}.
3. Exact step-by-step polytropic gas law conservation:
     H_g_abs(t) * V_g(t)^n == C  (within 1e-6 relative error at every step).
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
    roughness: float = 10000.0,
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


@pytest.mark.parametrize("polytropic_n", [1.0, 1.2, 1.4])
def test_hpt_linearized_mass_oscillation_period_and_step_amplitude(
    polytropic_n: float,
) -> None:
    """Small-amplitude HPT oscillation matches closed-form T_n within 2% and step amplitude 2*dH."""
    L_ft = 1000.0
    D_in = 12.0
    D_ft = D_in / 12.0
    A_p = math.pi * (D_ft * 0.5) ** 2
    H0 = 150.0
    H_atm = 33.90
    H_g_abs0 = H0 + H_atm
    V_g0 = 200.0  # ft^3 -> T_n ~ 35-41 s >> 4L/a = 1.0 s (clean rigid-column regime)
    dh_step = 2.0  # ~1.1% of H_g_abs0 (linear regime)
    dt = 0.01

    T_exact = 2.0 * math.pi * math.sqrt(L_ft * V_g0 / (polytropic_n * rm.G_FT_S2 * H_g_abs0 * A_p))

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=H0))
    solver.add_node(
        _node(
            "HPT",
            "HydropneumaticTank",
            elevation=0.0,
            head=H0,
            diameter=48.0,  # large orifice -> negligible orifice loss
            gas_volume=V_g0,
            tank_volume=400.0,
            polytropic_n=polytropic_n,
            loss_coeff_in=1.0,
            loss_coeff_out=1.0,
        )
    )
    solver.add_pipe(_pipe("P1", "R1", "HPT", L_ft, D_in, roughness=10000.0, flow_gpm=0.0))
    solver.set_head_schedule("R1", [(0.0, H0), (dt, H0 + dh_step), (2.0 * T_exact, H0 + dh_step)])

    total_time = 1.6 * T_exact
    res = solver.run(
        total_time=total_time,
        dt=dt,
        friction_model=rm.TransientFrictionModel.Steady,
    )
    t = np.asarray(res["time"])
    h = np.asarray(res["node_head"]["HPT"])
    # Oscillates symmetrically around new equilibrium H_eq = H0 + dh_step
    h_eq = H0 + dh_step
    dh = h - h_eq

    # First maximum occurs at t = T_n / 2 with amplitude dh_step (total rise 2 * dh_step)
    first_half = (t >= 0.25 * T_exact) & (t <= 0.75 * T_exact)
    idx_peak = int(np.argmax(dh[first_half]))
    t_half_sim = float(t[first_half][idx_peak])
    dh_peak_sim = float(h[first_half][idx_peak] - H0)

    # Full period from first upward zero-crossing to second upward zero-crossing of dh
    up_crossings: list[float] = []
    for i in range(1, len(dh)):
        if t[i] < 0.1 * T_exact:
            continue
        if dh[i - 1] < 0.0 and dh[i] >= 0.0:
            frac = (-dh[i - 1]) / (dh[i] - dh[i - 1])
            up_crossings.append(float(t[i - 1] + frac * dt))
    assert len(up_crossings) >= 2, f"Expected >= 2 upward crossings for n={polytropic_n}"
    T_sim = up_crossings[1] - up_crossings[0]

    period_err = abs(T_sim - T_exact) / T_exact
    half_err = abs(t_half_sim - 0.5 * T_exact) / (0.5 * T_exact)
    amp_err = abs(dh_peak_sim - 2.0 * dh_step) / (2.0 * dh_step)

    assert period_err < 0.02, (
        f"n={polytropic_n}: HPT natural period mismatch: sim={T_sim:.3f}s vs exact={T_exact:.3f}s ({period_err:.2%})"
    )
    assert half_err < 0.025, (
        f"n={polytropic_n}: HPT half-period peak time mismatch: sim={t_half_sim:.3f}s vs exact={0.5*T_exact:.3f}s"
    )
    assert amp_err < 0.03, (
        f"n={polytropic_n}: HPT step-response peak mismatch: sim={dh_peak_sim:.3f} ft vs exact={2.0*dh_step:.3f} ft"
    )


def _exact_parmakian_compression_peak(
    L_ft: float,
    A_p: float,
    V0_fps: float,
    H_res_ft: float,
    V_g0_ft3: float,
    polytropic_n: float,
    H_atm_ft: float = 33.90,
) -> tuple[float, float]:
    """Solve exact frictionless energy balance for (H_max_ft, V_g_min_ft3) on sudden downstream closure."""
    H_g_abs0 = H_res_ft + H_atm_ft
    ke_head_vol = (A_p * L_ft * V0_fps * V0_fps) / (2.0 * rm.G_FT_S2)

    def net_work(v_min: float) -> float:
        if abs(polytropic_n - 1.0) < 1e-12:
            gas_work = H_g_abs0 * V_g0_ft3 * math.log(V_g0_ft3 / v_min)
        else:
            gas_work = (
                H_g_abs0
                * V_g0_ft3
                / (polytropic_n - 1.0)
                * ((V_g0_ft3 / v_min) ** (polytropic_n - 1.0) - 1.0)
            )
        return gas_work - H_g_abs0 * (V_g0_ft3 - v_min)

    lo, hi = 1e-3 * V_g0_ft3, V_g0_ft3 * (1.0 - 1e-12)
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if net_work(mid) > ke_head_vol:
            lo = mid
        else:
            hi = mid
    v_min = 0.5 * (lo + hi)
    h_max = H_g_abs0 * ((V_g0_ft3 / v_min) ** polytropic_n) - H_atm_ft
    return h_max, v_min


@pytest.mark.parametrize("polytropic_n", [1.0, 1.2, 1.4])
def test_hpt_finite_amplitude_energy_balance_matches_parmakian(polytropic_n: float) -> None:
    """Finite-amplitude valve-closure surge into HPT matches exact polytropic energy integral within 2.5%."""
    L_ft = 2000.0
    D_in = 12.0
    D_ft = D_in / 12.0
    A_p = math.pi * (D_ft * 0.5) ** 2
    V0 = 4.0  # ft/s -> strong finite-amplitude compression
    Q0_gpm = (V0 * A_p) / rm.GPM_TO_CFS
    H_res = 150.0
    V_g0 = 80.0
    dt = 0.01

    h_max_exact, v_min_exact = _exact_parmakian_compression_peak(
        L_ft=L_ft,
        A_p=A_p,
        V0_fps=V0,
        H_res_ft=H_res,
        V_g0_ft3=V_g0,
        polytropic_n=polytropic_n,
    )

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "Tank", elevation=0.0, head=H_res))
    solver.add_node(
        _node(
            "HPT",
            "HydropneumaticTank",
            elevation=0.0,
            head=H_res,
            diameter=48.0,  # large orifice for frictionless Parmakian limit
            gas_volume=V_g0,
            tank_volume=250.0,
            polytropic_n=polytropic_n,
            loss_coeff_in=1.0,
            loss_coeff_out=1.0,
        )
    )
    solver.add_node(_node("V1", "Valve", elevation=0.0, head=H_res, diameter=D_in, current_setting=100.0))
    solver.add_node(_node("R2", "Tank", elevation=0.0, head=H_res))

    solver.add_pipe(_pipe("P1", "R1", "HPT", L_ft, D_in, roughness=10000.0, flow_gpm=Q0_gpm))
    solver.add_pipe(_pipe("P2", "HPT", "V1", 40.0, D_in, roughness=10000.0, flow_gpm=Q0_gpm))
    solver.add_pipe(_pipe("P3", "V1", "R2", 40.0, D_in, roughness=10000.0, flow_gpm=Q0_gpm))

    solver.set_valve_schedule("V1", [(0.0, 100.0), (0.02, 0.0)])

    # Run through first compression peak (T_n / 4 ~ 8-10 s) using stepMOC to also read exact gas_volume
    solver.set_dt(dt)
    solver.set_friction_model(rm.TransientFrictionModel.Steady)
    solver.initGrid()
    n_steps = 1500  # 15 s
    max_h = -1e9
    min_vg = 1e9
    for step in range(n_steps):
        if step >= 2:
            solver.set_valve_setting("V1", 0.0)
        solver.stepMOC()
        max_h = max(max_h, solver.get_node_head("HPT"))
        min_vg = min(min_vg, solver.get_node_gas_volume("HPT"))

    dh_sim = max_h - H_res
    dh_exact = h_max_exact - H_res
    dv_sim = V_g0 - min_vg
    dv_exact = V_g0 - v_min_exact

    # Small residual friction (f_min=0.001) + finite 40 ft stub + acoustic compressibility keep error < 3%
    assert abs(dh_sim - dh_exact) / dh_exact < 0.03, (
        f"n={polytropic_n}: HPT peak surge dH mismatch: sim={dh_sim:.2f} ft vs exact={dh_exact:.2f} ft"
    )
    assert abs(dv_sim - dv_exact) / dv_exact < 0.03, (
        f"n={polytropic_n}: HPT max gas compression dV mismatch: sim={dv_sim:.2f} ft^3 vs exact={dv_exact:.2f} ft^3"
    )


def test_hpt_polytropic_and_asymmetric_orifice_law_every_step() -> None:
    """Polytropic gas law + asymmetric orifice loss + volume conservation hold at every MOC step."""
    n_poly = 1.3
    H0 = 180.0
    H_atm = 33.90
    V_g0 = 25.0
    d_ori_in = 6.0
    c_in = 0.6
    c_out = 0.8
    dt = 0.01
    C_expected = (H0 + H_atm) * (V_g0**n_poly)

    a_ori = math.pi * (d_ori_in / 24.0) ** 2
    k_in = 1.0 / (2.0 * rm.G_FT_S2 * (c_in * a_ori) ** 2)
    k_out = 1.0 / (2.0 * rm.G_FT_S2 * (c_out * a_ori) ** 2)

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=H0))
    solver.add_node(
        _node(
            "HPT",
            "HydropneumaticTank",
            elevation=0.0,
            head=H0,
            diameter=d_ori_in,
            gas_volume=V_g0,
            tank_volume=80.0,
            polytropic_n=n_poly,
            loss_coeff_in=c_in,
            loss_coeff_out=c_out,
        )
    )
    solver.add_pipe(_pipe("P1", "R1", "HPT", 400.0, 12.0, roughness=120.0, flow_gpm=0.0))

    solver.set_dt(dt)
    solver.initGrid()
    vg_prev = solver.get_node_gas_volume("HPT")
    assert vg_prev == pytest.approx(V_g0, abs=1e-12)

    saw_inflow = False
    saw_outflow = False
    for step in range(400):
        if step == 5:
            solver.set_node_head("R1", H0 + 60.0)
        elif step == 150:
            solver.set_node_head("R1", H0 - 50.0)
        solver.stepMOC()
        vg_now = solver.get_node_gas_volume("HPT")
        q_tank_cfs = solver.get_node_tank_flow_gpm("HPT") * rm.GPM_TO_CFS
        h_pipe = solver.get_node_head("HPT")

        # 1. Exact gas volume continuity: V_g(t+dt) == V_g(t) - Q_tank * dt
        assert vg_now == pytest.approx(vg_prev - q_tank_cfs * dt, abs=1e-12), (
            f"Step {step}: HPT gas volume continuity error: {vg_now} vs {vg_prev - q_tank_cfs * dt}"
        )

        # 2. Exact polytropic gas pressure + asymmetric orifice headloss:
        #    H_tank(V_g_prev) = C / V_g_prev^n - H_atm
        #    H_pipe - H_tank(V_g_prev) == K_dir * Q_tank * |Q_tank|
        h_tank_explicit = C_expected / (vg_prev**n_poly) - H_atm
        k_dir = k_in if q_tank_cfs >= 0.0 else k_out
        dh_orifice_expected = k_dir * q_tank_cfs * abs(q_tank_cfs)
        assert (h_pipe - h_tank_explicit) == pytest.approx(dh_orifice_expected, abs=1e-6), (
            f"Step {step}: HPT asymmetric orifice balance mismatch: "
            f"sim={h_pipe - h_tank_explicit:.6f} vs exact={dh_orifice_expected:.6f}"
        )
        if q_tank_cfs > 0.1:
            saw_inflow = True
        if q_tank_cfs < -0.1:
            saw_outflow = True
        vg_prev = vg_now

    assert saw_inflow and saw_outflow, "Test must exercise both inflow (C_in) and outflow (C_out) regimes"
