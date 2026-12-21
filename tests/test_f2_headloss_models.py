"""MOC Engine Audit F2 regression tests: H-W, D-W, and C-M headloss formulas & per-step NaN abort."""
from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _solve_steady_pipe_network(
    formula: rm.FrictionFormula,
    roughness: float,
    h_up: float = 220.0,
    h_dn: float = 180.0,
    L1: float = 2000.0,
    L2: float = 2000.0,
    L3: float = 500.0,
    d_in: float = 12.0,
    k_valve: float = 0.2,
) -> tuple[float, float, float, float]:
    """Compute exact steady flow (gpm) and junction/valve heads matching EPANET 2.2 US units."""
    d_ft = d_in / 12.0
    area = math.pi * d_ft * d_ft / 4.0
    g = rm.G_FT_S2
    nu = 1.1e-5
    L_tot = L1 + L2 + L3

    def friction_f(q_gpm: float) -> float:
        q_cfs = q_gpm * rm.GPM_TO_CFS
        v = q_cfs / area
        if formula == rm.FrictionFormula.HazenWilliams:
            hf = 10.44 * L_tot * (q_gpm ** 1.852) / ((roughness ** 1.852) * (d_in ** 4.871))
            return hf * d_ft * 2.0 * g / (L_tot * v * v)
        if formula == rm.FrictionFormula.DarcyWeisbach:
            re = v * d_ft / nu
            rel = (roughness / 1000.0) / d_ft
            return 0.25 / (math.log10(rel / 3.7 + 5.74 / (re ** 0.9)) ** 2)
        return (4.66 * roughness * roughness * area * area * 2.0 * g) / (d_ft ** (13.0 / 3.0))

    # Bisection for steady Q where friction + valve K loss = h_up - h_dn
    lo, hi = 1.0, 20000.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        v = mid * rm.GPM_TO_CFS / area
        f = friction_f(mid)
        hf = (f * L_tot / d_ft + k_valve) * v * v / (2.0 * g)
        if hf < (h_up - h_dn):
            lo = mid
        else:
            hi = mid
    q = 0.5 * (lo + hi)
    v = q * rm.GPM_TO_CFS / area
    f = friction_f(q)
    h_mid = h_up - f * (L1 / d_ft) * v * v / (2.0 * g)
    h_v_up = h_mid - f * (L2 / d_ft) * v * v / (2.0 * g)
    h_v_dn = h_dn + f * (L3 / d_ft) * v * v / (2.0 * g)
    return q, h_mid, h_v_up, h_v_dn


def _build_solver(
    formula: rm.FrictionFormula,
    roughness: float,
    h_up: float = 220.0,
    h_dn: float = 180.0,
    close_valve: bool = False,
) -> tuple[rm.MOCSolver, float, float, float]:
    q, h_mid, h_v_up, _ = _solve_steady_pipe_network(formula, roughness, h_up=h_up, h_dn=h_dn)
    s = rm.MOCSolver()
    s.set_friction_model(rm.TransientFrictionModel.VardyBrownIIR)
    s.set_cavitation_model(rm.CavitationModel.DVCM)
    s.set_interpolation_mode(True)

    r1 = rm.NodeInput()
    r1.id = "Res_A"; r1.type = "PressureBoundary"; r1.elevation = 100.0; r1.head = h_up
    s.add_node(r1)

    jm = rm.NodeInput()
    jm.id = "J_Mid"; jm.type = "Junction"; jm.elevation = 100.0; jm.head = h_mid; jm.demand = 0.0
    s.add_node(jm)

    v1 = rm.NodeInput()
    v1.id = "Valve_1"; v1.type = "Valve"; v1.elevation = 100.0; v1.head = h_v_up
    v1.diameter = 12.0; v1.k_open = 0.2; v1.current_setting = 100.0
    s.add_node(v1)

    r2 = rm.NodeInput()
    r2.id = "Res_B"; r2.type = "PressureBoundary"; r2.elevation = 100.0; r2.head = h_dn
    s.add_node(r2)

    for pid, fn, tn, length in [
        ("P1", "Res_A", "J_Mid", 2000.0),
        ("P2", "J_Mid", "Valve_1", 2000.0),
        ("P3", "Valve_1", "Res_B", 500.0),
    ]:
        p = rm.PipeInput()
        p.id = pid; p.from_node = fn; p.to_node = tn
        p.length = length; p.diameter = 12.0
        p.roughness = roughness
        p.friction_formula = formula
        p.flow_gpm = q
        p.wall_thickness = 0.375
        p.youngs_modulus = 29_000_000.0
        p.poissons_ratio = 0.3
        s.add_pipe(p)

    if close_valve:
        s.set_valve_schedule("Valve_1", [(0.0, 100.0), (0.01, 0.0)])

    return s, q, h_mid, h_v_up


def test_f2_hw_dw_cm_quiet_and_closure_equivalence():
    """Equivalent H-W, D-W, and C-M networks hold steady heads within 0.1 ft for 60 s and match peaks within 2%."""
    cases = [
        ("H-W", rm.FrictionFormula.HazenWilliams, 120.0),
        ("D-W", rm.FrictionFormula.DarcyWeisbach, 1.35),
        ("C-M", rm.FrictionFormula.ChezyManning, 0.01085),
    ]
    peaks = {}
    for label, formula, rough in cases:
        s_quiet, _, h_mid, h_v_up = _build_solver(formula, rough, close_valve=False)
        res_q = s_quiet.run(total_time=60.0, dt=0.01)
        j_series = np.asarray(res_q["node_head"]["J_Mid"])
        v_series = np.asarray(res_q["node_head"]["Valve_1"])
        assert np.all(np.isfinite(j_series)), f"{label}: NaN/Inf in quiet J_Mid"
        assert np.all(np.isfinite(v_series)), f"{label}: NaN/Inf in quiet Valve_1"
        assert np.max(np.abs(j_series - h_mid)) <= 0.1, (
            f"{label}: J_Mid drifted {np.max(np.abs(j_series - h_mid)):.4f} ft > 0.1 ft"
        )
        assert np.max(np.abs(v_series - h_v_up)) <= 0.1, (
            f"{label}: Valve_1 drifted {np.max(np.abs(v_series - h_v_up)):.4f} ft > 0.1 ft"
        )

        s_close, _, _, _ = _build_solver(formula, rough, close_valve=True)
        res_c = s_close.run(total_time=10.0, dt=0.01)
        v_surge = np.asarray(res_c["node_head"]["Valve_1"])
        assert np.all(np.isfinite(v_surge)), f"{label}: NaN/Inf in closure run"
        peaks[label] = float(np.max(v_surge))

    hw_peak = peaks["H-W"]
    for label in ("D-W", "C-M"):
        rel = abs(peaks[label] - hw_peak) / hw_peak
        assert rel <= 0.02, f"{label} peak {peaks[label]:.2f} ft vs H-W {hw_peak:.2f} ft ({rel*100:.2f}% > 2%)"


@pytest.mark.parametrize(
    "formula,roughness",
    [
        (rm.FrictionFormula.DarcyWeisbach, 0.15),
        (rm.FrictionFormula.ChezyManning, 0.011),
    ],
)
def test_f2_audit_dw_and_cm_cases_hold_steady_without_nan(formula, roughness):
    """Audit cases E/F (D-W 0.15 mft and C-M n=0.011) must hold within 0.1 ft for 60 s with zero NaN."""
    s, _, h_mid, _ = _build_solver(formula, roughness, h_up=220.0, h_dn=195.0, close_valve=False)
    res = s.run(total_time=60.0, dt=0.01)
    j_series = np.asarray(res["node_head"]["J_Mid"])
    assert np.all(np.isfinite(j_series))
    assert np.max(np.abs(j_series - h_mid)) <= 0.1


def test_f2_invalid_roughness_and_nan_step_abort():
    """Invalid roughness raises ValueError at init; non-finite state aborts immediately in stepMOC."""
    s_bad, _, _, _ = _build_solver(rm.FrictionFormula.ChezyManning, 0.011)
    p = rm.PipeInput()
    p.id = "P_bad"; p.from_node = "Res_A"; p.to_node = "Res_B"
    p.length = 500.0; p.diameter = 12.0; p.roughness = 0.0
    p.friction_formula = rm.FrictionFormula.ChezyManning
    s_bad.add_pipe(p)
    with pytest.raises(ValueError, match="Chezy-Manning"):
        s_bad.run(total_time=1.0, dt=0.01)

    s_nan, _, _, _ = _build_solver(rm.FrictionFormula.HazenWilliams, 120.0)
    s_nan.set_head_schedule("Res_A", [(0.0, 220.0), (0.01, float("nan"))])
    with pytest.raises(RuntimeError, match="Non-physical state|non-finite"):
        s_nan.run(total_time=0.5, dt=0.01)
