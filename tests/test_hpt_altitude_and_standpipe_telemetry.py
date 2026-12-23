"""Regression tests for altitude-aware HPT gas pressure and Standpipe tank_flow_gpm (Item 6)."""

from __future__ import annotations

import math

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


def test_hpt_gas_pressure_psi_uses_site_altitude_atmospheric_head() -> None:
    """At 5,000 ft site elevation, static HPT gauge gas_pressure_psi equals (head - elev) / psi_to_ft."""
    elev_ft = 5000.0
    h0 = 5150.0  # 150 ft gauge head above 5,000 ft ground
    expected_gauge_psi = (h0 - elev_ft) / rm.PSI_TO_FT

    solver = rm.MOCSolver()
    solver.set_site_elevation(elev_ft)
    h_atm = solver.get_atmospheric_head_ft()
    assert h_atm == pytest.approx(28.21, abs=0.1)

    solver.add_node(_node("R1", "PressureBoundary", elevation=elev_ft, head=h0))
    solver.add_node(
        _node(
            "HPT",
            "HydropneumaticTank",
            elevation=elev_ft,
            head=h0,
            diameter=6.0,
            gas_volume=20.0,
            tank_volume=60.0,
            polytropic_n=1.2,
            loss_coeff_in=0.7,
            loss_coeff_out=0.7,
        )
    )
    solver.add_pipe(_pipe("P1", "R1", "HPT", 400.0, 12.0, flow_gpm=0.0))

    solver.set_dt(0.01)
    solver.initGrid()
    for _ in range(10):
        solver.stepMOC()

    snap = solver.capture_step_snapshot()["nodes"]["HPT"]
    assert snap["gas_pressure_psi"] == pytest.approx(expected_gauge_psi, abs=1e-4), (
        f"At 5000 ft altitude, static HPT gas_pressure_psi should be {expected_gauge_psi:.4f} psi "
        f"(using H_atm={h_atm:.2f} ft), got {snap['gas_pressure_psi']:.4f} psi"
    )
    assert snap["gas_volume_ft3"] == pytest.approx(20.0, abs=1e-6)


def test_standpipe_reports_live_tank_flow_gpm_and_zero_when_drained() -> None:
    """Standpipe updates get_node_tank_flow_gpm() and snapshot tank_flow_gpm during inflow, outflow, and drain."""
    A_s = 4.0
    dt = 0.01

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=150.0))
    solver.add_node(_node("SP1", "Standpipe", elevation=0.0, head=150.0, tank_area=A_s))
    solver.add_pipe(_pipe("P1", "R1", "SP1", 400.0, 12.0, roughness=120.0, flow_gpm=0.0))

    solver.set_dt(dt)
    solver.initGrid()
    # Raise R1 to drive inflow into SP1
    solver.set_node_head("R1", 190.0)
    prev_level = solver.get_standpipe_level("SP1")
    saw_inflow = False
    for _ in range(60):
        solver.stepMOC()
        level = solver.get_standpipe_level("SP1")
        q_gpm = solver.get_node_tank_flow_gpm("SP1")
        snap = solver.capture_step_snapshot()["nodes"]["SP1"]
        assert snap["tank_flow_gpm"] == pytest.approx(q_gpm, abs=1e-12)
        assert snap["surge_level_ft"] == pytest.approx(level, abs=1e-12)
        expected_q_gpm = (A_s * (level - prev_level) / dt) / rm.GPM_TO_CFS
        assert q_gpm == pytest.approx(expected_q_gpm, abs=1e-6), (
            f"Standpipe tank_flow_gpm {q_gpm:.4f} != A_s*dH/dt {expected_q_gpm:.4f}"
        )
        if q_gpm > 100.0:
            saw_inflow = True
        prev_level = level
    assert saw_inflow, "Expected measurable positive inflow into standpipe"

    # Drained standpipe must report exactly 0.0 GPM tank flow
    s_drain = rm.MOCSolver()
    s_drain.add_node(_node("SP1", "Standpipe", elevation=100.0, head=100.5, tank_area=1.0))
    s_drain.add_node(_node("R2", "PressureBoundary", elevation=40.0, head=60.0))
    s_drain.add_pipe(_pipe("P1", "SP1", "R2", 400.0, 12.0, roughness=120.0, flow_gpm=400.0))
    s_drain.set_dt(dt)
    s_drain.initGrid()
    for _ in range(100):
        s_drain.stepMOC()
    assert s_drain.get_standpipe_level("SP1") == pytest.approx(100.0, abs=1e-9)
    assert s_drain.get_node_tank_flow_gpm("SP1") == pytest.approx(0.0, abs=1e-9)
    assert math.isfinite(s_drain.capture_step_snapshot()["nodes"]["SP1"]["tank_flow_gpm"])
