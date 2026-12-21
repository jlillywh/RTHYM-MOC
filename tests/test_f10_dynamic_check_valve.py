"""F10 regression tests: dynamic check-valve reverse flow and Thorley slam surge.

Covers:
  1. Thorley V_R(|dV/dt|) characteristic ordering across Ideal, Nozzle, DualPlate,
     TiltingDisc, Swing, and Custom curves.
  2. Pump trip into a 2,000 ft rising main with a Swing check valve:
     - Reverse velocity at closure V_R > 0 and matches Thorley curve within <= 10%.
     - Downstream slam pressure surge clearly exceeds the Ideal (zero-reverse-flow) model.
     - Peak reverse velocity and slam surge follow Swing > TiltingDisc > DualPlate > Nozzle > Ideal.
  3. Post-closure zero-leakage hold, reopening when forward head returns, and flipped orientation.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def test_thorley_vr_curves_ordering_and_units() -> None:
    """Thorley presets produce monotone V_R(|dV/dt|) ordered Ideal < Nozzle < DualPlate < TiltingDisc < Swing."""
    m_to_ft = 1.0 / 0.3048
    decel_10_mps2_in_fps2 = 10.0 * m_to_ft

    vals: dict[str, float] = {}
    for name, ctype in (
        ("Ideal", rm.CheckValveType.Ideal),
        ("Nozzle", rm.CheckValveType.Nozzle),
        ("DualPlate", rm.CheckValveType.DualPlate),
        ("TiltingDisc", rm.CheckValveType.TiltingDisc),
        ("Swing", rm.CheckValveType.Swing),
    ):
        n = rm.NodeInput()
        n.check_valve_type = ctype
        assert rm.evaluate_check_valve_vr(n, 0.0) == 0.0
        vals[name] = rm.evaluate_check_valve_vr(n, decel_10_mps2_in_fps2) / m_to_ft  # m/s

    assert vals["Ideal"] == 0.0
    assert vals["Ideal"] < vals["Nozzle"] < vals["DualPlate"] < vals["TiltingDisc"] < vals["Swing"]
    # Textbook Provoost / Thorley swing valve at 10 m/s^2 is ~1.0 m/s
    assert vals["Swing"] == pytest.approx(1.0, abs=0.05)
    assert vals["Nozzle"] < 0.10

    # Custom piecewise-linear table
    n_tbl = rm.NodeInput()
    n_tbl.check_valve_type = rm.CheckValveType.Custom
    n_tbl.check_valve_thorley_curve = [(10.0, 2.0), (2.0, 0.4)]
    assert rm.evaluate_check_valve_vr(n_tbl, 6.0) == pytest.approx(1.2, abs=1e-12)
    assert rm.evaluate_check_valve_vr(n_tbl, 1.0) == pytest.approx(0.2, abs=1e-12)

    # Custom power-law coeff/exp
    n_pow = rm.NodeInput()
    n_pow.check_valve_type = rm.CheckValveType.Custom
    n_pow.check_valve_thorley_coeff = 0.5
    n_pow.check_valve_thorley_exp = 0.5
    assert rm.evaluate_check_valve_vr(n_pow, 4.0) == pytest.approx(1.0, abs=1e-12)


def _run_rising_main_pump_trip(cv_type: rm.CheckValveType, dt: float = 0.005) -> dict:
    """Pump trip into a 2,000 ft rising main with a discharge check valve."""
    D_in = 12.0
    Q0_gpm = 1500.0
    H_suction = 50.0
    H_tank = 230.0  # 180 ft static lift -> strong column deceleration on pump trip

    solver = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "Tank"
    r1.elevation = 0.0
    r1.head = H_suction
    solver.add_node(r1)

    pump = rm.NodeInput()
    pump.id = "PMP"
    pump.type = "Pump"
    pump.elevation = 0.0
    pump.head = 240.0
    pump.design_head = 200.0
    pump.design_flow = Q0_gpm
    pump.current_speed = 100.0
    pump.inertia_wr2 = 30.0
    pump.speed_rpm = 1750.0
    pump.efficiency = 0.80
    solver.add_node(pump)

    cv = rm.NodeInput()
    cv.id = "CV1"
    cv.type = "CheckValve"
    cv.elevation = 0.0
    cv.head = 240.0
    cv.diameter = D_in
    cv.check_valve_type = cv_type
    solver.add_node(cv)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "Tank"
    r2.elevation = 0.0
    r2.head = H_tank
    solver.add_node(r2)

    p_suc = rm.PipeInput()
    p_suc.id = "P_SUC"
    p_suc.from_node = "R1"
    p_suc.to_node = "PMP"
    p_suc.length = 40.0
    p_suc.diameter = D_in
    p_suc.roughness = 130.0
    p_suc.flow_gpm = Q0_gpm
    solver.add_pipe(p_suc)

    p_hdr = rm.PipeInput()
    p_hdr.id = "P_HDR"
    p_hdr.from_node = "PMP"
    p_hdr.to_node = "CV1"
    p_hdr.length = 40.0
    p_hdr.diameter = D_in
    p_hdr.roughness = 130.0
    p_hdr.flow_gpm = Q0_gpm
    solver.add_pipe(p_hdr)

    p_main = rm.PipeInput()
    p_main.id = "P_MAIN"
    p_main.from_node = "CV1"
    p_main.to_node = "R2"
    p_main.length = 2000.0
    p_main.diameter = D_in
    p_main.roughness = 130.0
    p_main.flow_gpm = Q0_gpm
    solver.add_pipe(p_main)

    # Power failure / pump trip at t = 0.05 s
    solver.set_pump_schedule("PMP", [(0.0, 100.0), (0.05, 0.0)])
    return solver.run(
        total_time=4.5,
        dt=dt,
        record_pipe_profiles=True,
    )


def test_pump_trip_rising_main_swing_check_valve_matches_thorley_and_slams() -> None:
    """Audit F10 test: 2,000 ft rising main pump trip reverses through swing CV and matches Thorley within 10%."""
    D_ft = 1.0  # 12 in
    area_ft2 = math.pi * (D_ft * 0.5) ** 2
    dt = 0.005

    results: dict[str, dict] = {}
    vr_measured: dict[str, float] = {}
    slam_head_peak: dict[str, float] = {}

    for name, ctype in (
        ("Ideal", rm.CheckValveType.Ideal),
        ("Nozzle", rm.CheckValveType.Nozzle),
        ("DualPlate", rm.CheckValveType.DualPlate),
        ("TiltingDisc", rm.CheckValveType.TiltingDisc),
        ("Swing", rm.CheckValveType.Swing),
    ):
        res = _run_rising_main_pump_trip(ctype, dt=dt)
        results[name] = res
        # Velocity at the rising main inlet (index 0 = immediately downstream of CV1)
        v_inlet = np.asarray(res["pipe_profile_velocity_fps"]["P_MAIN"])[:, 0]
        h_inlet = np.asarray(res["pipe_profile_head"]["P_MAIN"])[:, 0]
        vr_measured[name] = float(max(0.0, -np.min(v_inlet)))
        slam_head_peak[name] = float(np.max(h_inlet))

    # 1. Swing check valve must allow reverse flow V_R > 0 and beat Ideal slam peak substantially
    assert vr_measured["Swing"] > 0.5, f"Expected substantial swing reverse velocity, got {vr_measured['Swing']:.3f} ft/s"
    assert vr_measured["Ideal"] < 1e-4, f"Ideal CV must block reverse flow, got {vr_measured['Ideal']:.5f} ft/s"
    assert slam_head_peak["Swing"] > slam_head_peak["Ideal"] + 80.0, (
        f"Swing slam peak ({slam_head_peak['Swing']:.1f} ft) must exceed Ideal ({slam_head_peak['Ideal']:.1f} ft) by > 80 ft"
    )

    # 2. Verify reverse velocity at closure matches the Thorley curve within <= 10%
    # Measure actual deceleration |dV/dt| just prior to zero-crossing in the Swing run.
    v_swing = np.asarray(results["Swing"]["pipe_profile_velocity_fps"]["P_MAIN"])[:, 0]
    neg_indices = np.where(v_swing <= 0.0)[0]
    assert len(neg_indices) > 0, "Expected rising-main flow reversal after pump trip"
    k0 = int(neg_indices[0])
    # Compute deceleration over the 5 steps leading into zero-crossing
    k_start = max(0, k0 - 5)
    decel_measured = float((v_swing[k_start] - v_swing[k0]) / ((k0 - k_start) * dt))
    assert decel_measured > 0.5

    cv_swing = rm.NodeInput()
    cv_swing.check_valve_type = rm.CheckValveType.Swing
    vr_thorley = rm.evaluate_check_valve_vr(cv_swing, decel_measured)
    rel_err = abs(vr_measured["Swing"] - vr_thorley) / vr_thorley
    assert rel_err <= 0.10, (
        f"Swing reverse velocity {vr_measured['Swing']:.3f} ft/s must match Thorley "
        f"{vr_thorley:.3f} ft/s (at dV/dt={decel_measured:.2f} ft/s^2) within 10% (got {rel_err:.2%})"
    )

    # 3. Verify strict physical ordering across check valve types
    assert (
        vr_measured["Swing"]
        > vr_measured["TiltingDisc"]
        > vr_measured["DualPlate"]
        > vr_measured["Nozzle"]
        > vr_measured["Ideal"]
    )
    assert (
        slam_head_peak["Swing"]
        > slam_head_peak["TiltingDisc"]
        > slam_head_peak["DualPlate"]
        > slam_head_peak["Nozzle"]
        >= slam_head_peak["Ideal"]
    )

    # Sanity check: pipe_flow_gpm also reflects negative reverse flow prior to slam
    q_main_gpm = np.asarray(results["Swing"]["pipe_flow_gpm"]["P_MAIN"])
    assert float(np.min(q_main_gpm)) < -vr_measured["Swing"] * area_ft2 / rm.GPM_TO_CFS * 0.5


def test_dynamic_check_valve_holds_shut_and_reopens_on_forward_head() -> None:
    """After slamming shut, a dynamic check valve holds zero leakage and reopens when forward head returns."""
    solver = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.head = 180.0
    solver.add_node(r1)

    cv = rm.NodeInput()
    cv.id = "CV1"
    cv.type = "CheckValve"
    cv.head = 160.0
    cv.diameter = 12.0
    cv.check_valve_type = rm.CheckValveType.DualPlate
    solver.add_node(cv)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "PressureBoundary"
    r2.head = 140.0
    solver.add_node(r2)

    for pid, fn, tn in (("P1", "R1", "CV1"), ("P2", "CV1", "R2")):
        p = rm.PipeInput()
        p.id = pid
        p.from_node = fn
        p.to_node = tn
        p.length = 400.0
        p.diameter = 12.0
        p.roughness = 130.0
        p.flow_gpm = 400.0
        solver.add_pipe(p)

    # Reverse head during [0.1, 1.0] s, then restore forward head during [1.0, 2.0] s
    solver.set_head_schedule("R2", [(0.0, 140.0), (0.09, 140.0), (0.10, 260.0), (1.00, 260.0), (1.05, 120.0), (2.0, 120.0)])
    res = solver.run(total_time=2.0, dt=0.01, record_pipe_profiles=True)

    t = np.asarray(res["time"])
    v_cv = np.asarray(res["pipe_profile_velocity_fps"]["P2"])[:, 0]
    pos = np.asarray(res["valve_position"]["CV1"])

    # During reversal window (after slam closure at ~0.62 s), valve stays shut with zero reverse leakage
    closed_window = (t >= 0.65) & (t <= 0.98)
    assert float(np.max(pos[closed_window])) == 0.0
    assert float(np.max(np.abs(v_cv[closed_window]))) < 1e-4

    # After forward head returns (t > 1.25 s), valve reopens and carries forward flow again
    reopen_window = t >= 1.35
    assert float(np.mean(pos[reopen_window])) > 0.9
    assert float(np.mean(v_cv[reopen_window])) > 1.0
