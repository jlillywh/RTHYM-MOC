"""F9 regression tests: valve closure curves tau(s) and connected-pipe default diameter.

Covers:
  1. Preset valve characteristics (Linear, Gate, Butterfly, Globe, PowerLaw, Custom).
  2. Wylie & Streeter textbook downstream-valve closure with tau(t) = (1 - t/t_c)^1.5
     matching an independent exact MOC implementation within < 1% (audit bar: 2%).
  3. Gate preset under a constant-speed linear stroke strictly exceeding Linear-tau peak head
     (for both terminal and inline valves).
  4. Default NodeInput.diameter (0.0) inheriting the connected pipe diameter (e.g., 24 in main)
     instead of the legacy 8 in constant that distorted K_eq by (24/8)^4 = 81x.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _wylie_streeter_reference(
    L_ft: float,
    D_ft: float,
    a_fps: float,
    f_darcy: float,
    H_res_ft: float,
    Q0_cfs: float,
    t_c: float,
    em: float,
    total_time: float,
    N: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Independent Wylie & Streeter (Ch. 3, Eq. 3-22) single-pipe MOC reference solver."""
    g = rm.G_FT_S2
    A = math.pi * (D_ft * 0.5) ** 2
    dx = L_ft / N
    dt = dx / a_fps
    B = a_fps / (g * A)
    R = f_darcy * dx / (2.0 * g * D_ft * A * A)

    H = np.array([H_res_ft - i * R * Q0_cfs * abs(Q0_cfs) for i in range(N + 1)], dtype=float)
    Q = np.full(N + 1, Q0_cfs, dtype=float)
    H_v0 = H[-1]
    assert H_v0 > 0.0

    steps = int(round(total_time / dt))
    times = np.zeros(steps + 1, dtype=float)
    valve_head = np.zeros(steps + 1, dtype=float)
    valve_head[0] = H[-1]

    for step in range(1, steps + 1):
        t = step * dt
        H_new = np.empty_like(H)
        Q_new = np.empty_like(Q)

        # Upstream constant-head reservoir
        CM_0 = H[1] - B * Q[1] + R * Q[1] * abs(Q[1])
        H_new[0] = H_res_ft
        Q_new[0] = (H_res_ft - CM_0) / B

        # Interior points
        for i in range(1, N):
            CP = H[i - 1] + B * Q[i - 1] - R * Q[i - 1] * abs(Q[i - 1])
            CM = H[i + 1] - B * Q[i + 1] + R * Q[i + 1] * abs(Q[i + 1])
            H_new[i] = 0.5 * (CP + CM)
            Q_new[i] = (CP - CM) / (2.0 * B)

        # Downstream valve: tau(t) = (1 - t/t_c)^em (Wylie & Streeter Eq. 3-22)
        CP_n = H[N - 1] + B * Q[N - 1] - R * Q[N - 1] * abs(Q[N - 1])
        s = max(0.0, 1.0 - t / t_c)
        tau = s**em if s > 0.0 else 0.0
        if tau <= 1e-8 or CP_n <= 0.0:
            Q_new[N] = 0.0
            H_new[N] = CP_n
        else:
            Cv = ((tau * Q0_cfs) ** 2) / (2.0 * H_v0)
            Q_new[N] = -B * Cv + math.sqrt((B * Cv) ** 2 + 2.0 * Cv * CP_n)
            H_new[N] = CP_n - B * Q_new[N]

        H, Q = H_new, Q_new
        times[step] = t
        valve_head[step] = H[-1]

    return times, valve_head


def test_evaluate_valve_tau_presets_and_monotonicity() -> None:
    """Every valve curve maps [0, 100]% -> [0, 1] monotonically with expected shape."""
    strokes = [0.0, 10.0, 20.0, 30.0, 50.0, 70.0, 80.0, 100.0]

    for curve in (
        rm.ValveCurve.Linear,
        rm.ValveCurve.Gate,
        rm.ValveCurve.Butterfly,
        rm.ValveCurve.Globe,
        rm.ValveCurve.PowerLaw,
    ):
        n = rm.NodeInput()
        n.valve_curve = curve
        n.valve_curve_exponent = 1.5
        vals = [rm.evaluate_valve_tau(n, s) for s in strokes]
        assert vals[0] == pytest.approx(0.0, abs=1e-12)
        assert vals[-1] == pytest.approx(1.0, abs=1e-12)
        assert all(vals[i] < vals[i + 1] for i in range(len(vals) - 1))

    # Ordering at 50% stroke: Butterfly < Linear < Globe < Gate
    def tau_at_50(curve: rm.ValveCurve) -> float:
        n = rm.NodeInput()
        n.valve_curve = curve
        return rm.evaluate_valve_tau(n, 50.0)

    t_bfly = tau_at_50(rm.ValveCurve.Butterfly)
    t_lin = tau_at_50(rm.ValveCurve.Linear)
    t_globe = tau_at_50(rm.ValveCurve.Globe)
    t_gate = tau_at_50(rm.ValveCurve.Gate)
    assert t_bfly < t_lin < t_globe < t_gate
    assert t_lin == pytest.approx(0.5, abs=1e-12)
    assert t_gate == pytest.approx(0.70, abs=1e-12)

    # PowerLaw exponent 1.5 matches (s/100)^1.5 exactly
    n_pow = rm.NodeInput()
    n_pow.valve_curve = rm.ValveCurve.PowerLaw
    n_pow.valve_curve_exponent = 1.5
    assert rm.evaluate_valve_tau(n_pow, 36.0) == pytest.approx(0.36**1.5, rel=1e-12)

    # Custom curve sorts unsorted points and linearly interpolates
    n_cust = rm.NodeInput()
    n_cust.valve_curve = rm.ValveCurve.Custom
    n_cust.valve_tau_curve = [(100.0, 1.0), (0.0, 0.0), (50.0, 0.8)]
    assert rm.evaluate_valve_tau(n_cust, 25.0) == pytest.approx(0.4, abs=1e-12)
    assert rm.evaluate_valve_tau(n_cust, 75.0) == pytest.approx(0.9, abs=1e-12)


def test_wylie_streeter_downstream_valve_power_law_1_5() -> None:
    """Wylie & Streeter downstream valve with tau = (1 - t/t_c)^1.5 matches textbook <= 2%."""
    # Exact Courant=1 single horizontal pipe discharging through terminal valve to atmosphere.
    # L = 2000 ft, D = 20 in, a = 4000 ft/s (rigid pipe), 2L/a = 1.0 s, t_c = 2.1 s, Em = 1.5.
    L_ft = 2000.0
    D_in = 20.0
    D_ft = D_in / 12.0
    a_fps = 4000.0
    H_res_ft = 492.0  # ~150 m
    Q0_cfs = 16.0  # V0 ~ 7.33 ft/s
    Q0_gpm = Q0_cfs / rm.GPM_TO_CFS
    t_c = 2.1
    em = 1.5
    total_time = 4.5
    N = 20
    dt = (L_ft / N) / a_fps  # 0.025 s, exact Courant=1

    # Use Darcy-Weisbach with smooth-to-moderate wall roughness eps = 0.002 ft (2.0 millifeet)
    eps_mft = 2.0
    eps_ft = eps_mft * 1e-3
    area = math.pi * (D_ft * 0.5) ** 2
    V0 = Q0_cfs / area
    Re0 = V0 * D_ft / 1.08e-5
    # Swamee-Jain Darcy f matching moc_solver.cpp
    f_darcy = 0.25 / (math.log10(eps_ft / (3.7 * D_ft) + 5.74 / (Re0**0.9)) ** 2)
    hf = f_darcy * (L_ft / D_ft) * (V0**2) / (2.0 * rm.G_FT_S2)
    H_v0 = H_res_ft - hf

    _, ref_head = _wylie_streeter_reference(
        L_ft=L_ft,
        D_ft=D_ft,
        a_fps=a_fps,
        f_darcy=f_darcy,
        H_res_ft=H_res_ft,
        Q0_cfs=Q0_cfs,
        t_c=t_c,
        em=em,
        total_time=total_time,
        N=N,
    )
    ref_peak = float(np.max(ref_head))

    solver = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "Tank"
    r1.elevation = 0.0
    r1.head = H_res_ft
    solver.add_node(r1)

    v1 = rm.NodeInput()
    v1.id = "V1"
    v1.type = "Valve"
    v1.elevation = 0.0
    v1.head = H_v0
    v1.current_setting = 100.0
    v1.valve_curve = rm.ValveCurve.PowerLaw
    v1.valve_curve_exponent = em
    # Leave v1.diameter at 0.0 to exercise connected-pipe auto-sizing too!
    solver.add_node(v1)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "V1"
    p1.length = L_ft
    p1.diameter = D_in
    p1.friction_formula = rm.FrictionFormula.DarcyWeisbach
    p1.roughness = eps_mft
    p1.flow_gpm = Q0_gpm
    solver.add_pipe(p1)

    solver.set_valve_schedule("V1", [(0.0, 100.0), (t_c, 0.0)])
    res = solver.run(
        total_time=total_time,
        dt=dt,
        friction_model=rm.TransientFrictionModel.QuasiSteady,
    )
    sim_head = res["node_head"]["V1"]
    sim_peak = float(np.max(sim_head))

    rel_err = abs(sim_peak - ref_peak) / ref_peak
    assert rel_err < 0.01, (
        f"Wylie & Streeter tau=(1-t/tc)^1.5 peak mismatch: "
        f"sim={sim_peak:.2f} ft vs ref={ref_peak:.2f} ft (rel_err={rel_err:.4%})"
    )
    # Surge must be substantial (> 100 ft above static reservoir head)
    assert sim_peak > H_res_ft + 100.0


def test_gate_preset_exceeds_linear_tau_peak_under_linear_stroke() -> None:
    """Under a linear stem closure, Gate valve produces a higher peak surge than Linear tau."""
    L_ft = 2000.0
    D_in = 24.0
    H_res = 250.0
    Q0_gpm = 6000.0
    t_c = 4.0  # slow closure: 4 * (2L/a)

    def run_terminal(curve: rm.ValveCurve, custom_pts=None) -> float:
        solver = rm.MOCSolver()
        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "Tank"
        r1.head = H_res
        solver.add_node(r1)

        v1 = rm.NodeInput()
        v1.id = "V1"
        v1.type = "Valve"
        v1.head = H_res - 10.0
        v1.current_setting = 100.0
        v1.valve_curve = curve
        if custom_pts is not None:
            v1.valve_tau_curve = custom_pts
        solver.add_node(v1)

        p1 = rm.PipeInput()
        p1.id = "P1"
        p1.from_node = "R1"
        p1.to_node = "V1"
        p1.length = L_ft
        p1.diameter = D_in
        p1.roughness = 130.0
        p1.flow_gpm = Q0_gpm
        solver.add_pipe(p1)

        solver.set_valve_schedule("V1", [(0.0, 100.0), (t_c, 0.0)])
        res = solver.run(total_time=6.0, dt=0.025)
        return float(np.max(res["node_head"]["V1"]))

    peak_linear = run_terminal(rm.ValveCurve.Linear)
    peak_globe = run_terminal(rm.ValveCurve.Globe)
    peak_gate = run_terminal(rm.ValveCurve.Gate)
    peak_bfly = run_terminal(rm.ValveCurve.Butterfly)

    assert peak_gate > peak_linear + 15.0, (
        f"Gate peak ({peak_gate:.2f} ft) must clearly exceed Linear peak ({peak_linear:.2f} ft)"
    )
    assert peak_gate > peak_globe > peak_linear
    assert math.isfinite(peak_bfly) and peak_bfly > H_res

    # Custom curve identical to Gate table reproduces Gate peak exactly
    gate_table = [
        (0.0, 0.000),
        (10.0, 0.180),
        (20.0, 0.340),
        (30.0, 0.480),
        (40.0, 0.600),
        (50.0, 0.700),
        (60.0, 0.785),
        (70.0, 0.855),
        (80.0, 0.915),
        (90.0, 0.965),
        (100.0, 1.000),
    ]
    peak_custom_gate = run_terminal(rm.ValveCurve.Custom, custom_pts=gate_table)
    assert peak_custom_gate == pytest.approx(peak_gate, abs=1e-9)

    # Also verify inline valve (2 pipes) shows Gate peak > Linear peak
    def run_inline(curve: rm.ValveCurve) -> float:
        solver = rm.MOCSolver()
        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "Tank"
        r1.head = 260.0
        solver.add_node(r1)

        v1 = rm.NodeInput()
        v1.id = "V1"
        v1.type = "Valve"
        v1.head = 220.0
        v1.k_open = 0.5
        v1.current_setting = 100.0
        v1.valve_curve = curve
        solver.add_node(v1)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "Tank"
        r2.head = 180.0
        solver.add_node(r2)

        p1 = rm.PipeInput()
        p1.id = "P1"
        p1.from_node = "R1"
        p1.to_node = "V1"
        p1.length = 2000.0
        p1.diameter = D_in
        p1.roughness = 130.0
        p1.flow_gpm = Q0_gpm
        solver.add_pipe(p1)

        p2 = rm.PipeInput()
        p2.id = "P2"
        p2.from_node = "V1"
        p2.to_node = "R2"
        p2.length = 500.0
        p2.diameter = D_in
        p2.roughness = 130.0
        p2.flow_gpm = Q0_gpm
        solver.add_pipe(p2)

        solver.set_valve_schedule("V1", [(0.0, 100.0), (t_c, 0.0)])
        res = solver.run(total_time=6.0, dt=0.025)
        return float(np.max(res["node_head"]["V1"]))

    inline_lin = run_inline(rm.ValveCurve.Linear)
    inline_gate = run_inline(rm.ValveCurve.Gate)
    assert inline_gate > inline_lin + 10.0, (
        f"Inline Gate peak ({inline_gate:.2f} ft) must exceed Linear ({inline_lin:.2f} ft)"
    )


def test_default_valve_diameter_matches_connected_pipe() -> None:
    """Omitting NodeInput.diameter (default 0.0) sizes a Valve to its connected pipe, not 8 in."""

    def run_inline_valve(valve_diam: float | None) -> np.ndarray:
        solver = rm.MOCSolver()
        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "Tank"
        r1.head = 260.0
        solver.add_node(r1)

        v1 = rm.NodeInput()
        v1.id = "V1"
        v1.type = "Valve"
        v1.head = 220.0
        v1.k_open = 0.25
        v1.current_setting = 100.0
        if valve_diam is not None:
            v1.diameter = valve_diam
        else:
            assert v1.diameter == 0.0
        solver.add_node(v1)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "Tank"
        r2.head = 180.0
        solver.add_node(r2)

        for pid, fn, tn, length in (("P1", "R1", "V1", 2000.0), ("P2", "V1", "R2", 500.0)):
            p = rm.PipeInput()
            p.id = pid
            p.from_node = fn
            p.to_node = tn
            p.length = length
            p.diameter = 24.0
            p.roughness = 130.0
            p.flow_gpm = 6000.0
            solver.add_pipe(p)

        solver.set_valve_schedule("V1", [(0.0, 100.0), (3.0, 0.0)])
        return solver.run(total_time=4.5, dt=0.025)["node_head"]["V1"]

    h_default = run_inline_valve(None)
    h_explicit_24 = run_inline_valve(24.0)
    h_legacy_8 = run_inline_valve(8.0)

    # Auto-sized valve on 24 in main must match explicit 24 in bit-identically
    np.testing.assert_allclose(h_default, h_explicit_24, rtol=0.0, atol=1e-12)
    # And must NOT match the bogus 8 in default (which had 81x higher K_eq)
    assert float(np.max(np.abs(h_default - h_legacy_8))) > 20.0
