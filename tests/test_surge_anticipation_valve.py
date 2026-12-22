"""Tests for the dual-pilot SurgeAnticipationValve (SAV) boundary model (Roadmap Item 9)."""
from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as rm


def test_sav_static_hold_stays_closed() -> None:
    """Static 300 ft line with low_set_head=200 ft and set_head=400 ft stays closed with zero drift."""
    s = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.elevation = 0.0
    r1.head = 300.0
    s.add_node(r1)

    sav = rm.NodeInput()
    sav.id = "SAV1"
    sav.type = "SurgeAnticipationValve"
    sav.elevation = 0.0
    sav.head = 300.0
    sav.set_head = 400.0
    sav.low_set_head = 200.0
    sav.sav_hold_time = 2.0
    sav.diameter = 4.0
    sav.loss_coeff_out = 0.6
    s.add_node(sav)

    j2 = rm.NodeInput()
    j2.id = "J2"
    j2.type = "Junction"
    j2.elevation = 0.0
    j2.head = 300.0
    j2.demand = 0.0
    s.add_node(j2)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "SAV1"
    p1.length = 1000.0
    p1.diameter = 12.0
    p1.roughness = 120.0
    p1.flow_gpm = 0.0
    s.add_pipe(p1)

    p2 = rm.PipeInput()
    p2.id = "P2"
    p2.from_node = "SAV1"
    p2.to_node = "J2"
    p2.length = 1000.0
    p2.diameter = 12.0
    p2.roughness = 120.0
    p2.flow_gpm = 0.0
    s.add_pipe(p2)

    res = s.run(total_time=10.0, dt=0.01)
    sav_h = np.asarray(res["node_head"]["SAV1"])
    sav_pos = np.asarray(res["valve_position"]["SAV1"])

    assert np.max(np.abs(sav_h - 300.0)) <= 0.01
    assert np.max(sav_pos) == 0.0


def test_sav_high_pressure_pilot_relieves_valve_closure_upsurge() -> None:
    """High-pressure pilot opens proportionally on valve-closure upsurge without crossing low_set_head."""
    s = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.elevation = 0.0
    r1.head = 200.0
    s.add_node(r1)

    sav = rm.NodeInput()
    sav.id = "SAV1"
    sav.type = "SAV"  # alias
    sav.elevation = 0.0
    sav.head = 197.0
    sav.set_head = 250.0
    sav.low_set_head = 80.0
    sav.sav_hold_time = 1.5
    sav.diameter = 3.0
    sav.loss_coeff_out = 0.6
    sav.opening_time = 0.08
    sav.closing_time = 0.40
    s.add_node(sav)

    v1 = rm.NodeInput()
    v1.id = "V1"
    v1.type = "Valve"
    v1.elevation = 0.0
    v1.head = 194.0
    v1.diameter = 12.0
    v1.current_setting = 100.0
    s.add_node(v1)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "PressureBoundary"
    r2.elevation = 0.0
    r2.head = 194.0
    s.add_node(r2)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "SAV1"
    p1.length = 2000.0
    p1.diameter = 12.0
    p1.roughness = 120.0
    p1.flow_gpm = 1000.0
    s.add_pipe(p1)

    p2 = rm.PipeInput()
    p2.id = "P2"
    p2.from_node = "SAV1"
    p2.to_node = "V1"
    p2.length = 2000.0
    p2.diameter = 12.0
    p2.roughness = 120.0
    p2.flow_gpm = 1000.0
    s.add_pipe(p2)

    p3 = rm.PipeInput()
    p3.id = "P3"
    p3.from_node = "V1"
    p3.to_node = "R2"
    p3.length = 40.0
    p3.diameter = 12.0
    p3.roughness = 120.0
    p3.flow_gpm = 1000.0
    s.add_pipe(p3)

    s.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])
    res = s.run(total_time=4.0, dt=0.01)

    pos = np.asarray(res["valve_position"]["SAV1"])
    assert pos[0] == 0.0
    assert np.max(pos) > 0.2
    assert float(np.max(np.abs(np.diff(pos)))) <= (0.01 / 0.08) + 1e-9


def _run_pump_trip_rising_main(*, with_sav: bool) -> dict:
    """Pump trip on a 3000 ft rising main with check valve, with or without SAV."""
    s = rm.MOCSolver()

    r_suc = rm.NodeInput()
    r_suc.id = "R_SUC"
    r_suc.type = "PressureBoundary"
    r_suc.elevation = 0.0
    r_suc.head = 50.0
    s.add_node(r_suc)

    pump = rm.NodeInput()
    pump.id = "PUMP"
    pump.type = "Pump"
    pump.elevation = 0.0
    pump.head = 220.0
    pump.design_head = 170.0
    pump.design_flow = 1200.0
    pump.current_speed = 100.0
    s.add_node(pump)

    cv = rm.NodeInput()
    cv.id = "CV"
    cv.type = "CheckValve"
    cv.elevation = 0.0
    cv.head = 220.0
    cv.diameter = 12.0
    s.add_node(cv)

    j_hdr = rm.NodeInput()
    j_hdr.id = "HDR"
    j_hdr.type = "SAV" if with_sav else "Junction"
    j_hdr.elevation = 0.0
    j_hdr.head = 220.0
    if with_sav:
        j_hdr.set_head = 280.0
        j_hdr.low_set_head = 175.0
        j_hdr.sav_hold_time = 3.5
        j_hdr.diameter = 2.0
        j_hdr.loss_coeff_out = 0.65
        j_hdr.opening_time = 0.05
        j_hdr.closing_time = 6.0
    s.add_node(j_hdr)

    r_top = rm.NodeInput()
    r_top.id = "R_TOP"
    r_top.type = "PressureBoundary"
    r_top.elevation = 150.0
    r_top.head = 210.0
    s.add_node(r_top)

    p_suc = rm.PipeInput()
    p_suc.id = "P_SUC"
    p_suc.from_node = "R_SUC"
    p_suc.to_node = "PUMP"
    p_suc.length = 40.0
    p_suc.diameter = 12.0
    p_suc.roughness = 130.0
    p_suc.flow_gpm = 1200.0
    s.add_pipe(p_suc)

    p_cv = rm.PipeInput()
    p_cv.id = "P_CV"
    p_cv.from_node = "PUMP"
    p_cv.to_node = "CV"
    p_cv.length = 40.0
    p_cv.diameter = 12.0
    p_cv.roughness = 130.0
    p_cv.flow_gpm = 1200.0
    s.add_pipe(p_cv)

    p_hdr = rm.PipeInput()
    p_hdr.id = "P_HDR"
    p_hdr.from_node = "CV"
    p_hdr.to_node = "HDR"
    p_hdr.length = 40.0
    p_hdr.diameter = 12.0
    p_hdr.roughness = 130.0
    p_hdr.flow_gpm = 1200.0
    s.add_pipe(p_hdr)

    p_main = rm.PipeInput()
    p_main.id = "P_MAIN"
    p_main.from_node = "HDR"
    p_main.to_node = "R_TOP"
    p_main.length = 3000.0
    p_main.diameter = 12.0
    p_main.roughness = 130.0
    p_main.flow_gpm = 1200.0
    s.add_pipe(p_main)

    # Rapid pump trip at t=0.20 s
    s.set_pump_schedule("PUMP", [(0.0, 100.0), (0.20, 100.0), (0.35, 0.0)])
    return s.run(total_time=12.0, dt=0.01)


def test_sav_low_pressure_anticipation_cuts_pump_trip_return_surge() -> None:
    """SAV opens preemptively on pump-trip downsurge, holds open, attenuates return surge, and closes slowly."""
    base = _run_pump_trip_rising_main(with_sav=False)
    prot = _run_pump_trip_rising_main(with_sav=True)

    t = np.asarray(prot["time"])
    h_base = np.asarray(base["node_head"]["HDR"])
    h_prot = np.asarray(prot["node_head"]["HDR"])
    pos = np.asarray(prot["valve_position"]["HDR"])

    # 1. Preemptive opening during downsurge (before 2L/a ~ 1.5 s return reflection arrives)
    assert pos[0] == 0.0
    early_mask = (t >= 0.25) & (t <= 1.20)
    assert np.max(pos[early_mask]) > 0.9, "SAV must open preemptively on pump-trip downsurge"

    # 2. Substantial attenuation of returning upsurge peak vs unprotected check-valve reflection
    peak_base = float(np.max(h_base[t >= 0.5]))
    peak_prot = float(np.max(h_prot[t >= 0.5]))
    assert peak_base > 250.0, f"Expected severe unprotected return surge, got {peak_base:.1f} ft"
    assert peak_prot < peak_base - 30.0, (
        f"SAV should attenuate return surge by >30 ft (base={peak_base:.1f}, sav={peak_prot:.1f})"
    )

    # 3. Rate-limited opening and slow controlled closing (no secondary slam)
    dpos = np.diff(pos)
    assert float(np.max(dpos)) <= (0.01 / 0.05) + 1e-9
    assert float(np.min(dpos)) >= -(0.01 / 6.0) - 1e-9
    # 4. Closes back down cleanly after hold timer expires
    assert pos[-1] < 0.05, f"SAV should close cleanly after hold timer, got {pos[-1]:.3f}"


def test_sav_si_node_helper_and_snapshot() -> None:
    """node_si() converts SAV SI setpoints/times and capture_step_snapshot() reports valve_position."""
    sav = rm.node_si(
        "SAV_SI",
        "SAV",
        elevation_m=10.0,
        head_m=80.0,
        diameter_mm=100.0,
        set_head_m=100.0,
        low_set_head_m=50.0,
        sav_hold_time_s=3.0,
        opening_time_s=0.05,
        closing_time_s=1.2,
    )
    assert sav.set_head == pytest.approx(100.0 / 0.3048, rel=1e-5)
    assert sav.low_set_head == pytest.approx(50.0 / 0.3048, rel=1e-5)
    assert sav.sav_hold_time == pytest.approx(3.0)
    assert sav.opening_time == pytest.approx(0.05)
    assert sav.closing_time == pytest.approx(1.2)

    s = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.elevation = 0.0
    r1.head = 200.0
    s.add_node(r1)
    s.add_node(sav)
    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "SAV_SI"
    p1.length = 400.0
    p1.diameter = 12.0
    p1.roughness = 130.0
    p1.flow_gpm = 0.0
    s.add_pipe(p1)
    s.set_dt(0.01)
    s.initGrid()
    s.stepMOC()
    snap = s.capture_step_snapshot()
    sav_snap = snap["nodes"]["SAV_SI"]
    assert "valve_position" in sav_snap
    assert 0.0 <= sav_snap["valve_position"] <= 1.0
