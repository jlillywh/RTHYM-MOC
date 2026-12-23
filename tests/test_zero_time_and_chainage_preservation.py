"""Regression tests for total_time==0 running envelopes and chainage_air_valve field preservation (Item 9)."""

from __future__ import annotations

import pytest

import rthym_moc as rm


def test_run_zero_total_time_initializes_running_envelopes_from_initial_state() -> None:
    """run(total_time=0.0) reports initial node heads and pressures in min/max envelopes, not 0.0."""
    solver = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.elevation = 20.0
    r1.head = 220.0
    solver.add_node(r1)

    j1 = rm.NodeInput()
    j1.id = "J1"
    j1.type = "Junction"
    j1.elevation = 50.0
    j1.head = 200.0
    solver.add_node(j1)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "J1"
    p1.length = 400.0
    p1.diameter = 12.0
    p1.roughness = 120.0
    p1.flow_gpm = 0.0
    solver.add_pipe(p1)

    res = solver.run(total_time=0.0, dt=0.01)
    assert len(res["time"]) == 0
    assert res["node_min_head_ft"]["R1"] == pytest.approx(220.0, abs=1e-9)
    assert res["node_max_head_ft"]["R1"] == pytest.approx(220.0, abs=1e-9)
    assert res["node_min_pressure_psi"]["R1"] == pytest.approx((220.0 - 20.0) / rm.PSI_TO_FT, abs=1e-6)
    assert res["node_max_pressure_psi"]["R1"] == pytest.approx((220.0 - 20.0) / rm.PSI_TO_FT, abs=1e-6)
    assert res["node_min_head_ft"]["J1"] == pytest.approx(220.0, abs=1e-9)
    assert res["node_max_head_ft"]["J1"] == pytest.approx(220.0, abs=1e-9)


def test_split_pipe_at_chainage_preserves_friction_formula_creep_and_air_valve_physics() -> None:
    """split_pipe_at_chainage preserves friction_formula, viscoelastic creep, and polytropic/anti-slam air valve fields."""
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.elevation = 0.0
    r1.head = 200.0

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "PressureBoundary"
    r2.elevation = 10.0
    r2.head = 190.0

    pipe = rm.PipeInput()
    pipe.id = "P1"
    pipe.from_node = "R1"
    pipe.to_node = "R2"
    pipe.length = 2000.0
    pipe.diameter = 12.0
    pipe.friction_formula = rm.FrictionFormula.DarcyWeisbach
    pipe.roughness = 0.25
    pipe.youngs_modulus = 200_000.0
    pipe.wall_thickness = 0.6
    pipe.add_creep_element(1.0e-10, 0.05)
    pipe.add_creep_element(0.8e-10, 0.5)
    pipe.elevation_profile = [(0.0, 0.0), (1000.0, 90.0), (2000.0, 10.0)]

    split = rm.split_pipe_at_chainage(
        pipe,
        {"R1": r1, "R2": r2},
        1000.0,
        valve_node_id="AV_SUMMIT",
        air_valve_kwargs={
            "diameter": 6.0,
            "air_release_diameter": 0.25,
            "air_polytropic_n": 1.3,
            "air_anti_slam_diameter": 3.0,
            "air_float_switch_psi": 1.5,
        },
    )

    for sub_pipe in (split.upstream_pipe, split.downstream_pipe):
        assert sub_pipe.friction_formula == rm.FrictionFormula.DarcyWeisbach
        assert sub_pipe.creep_compliance == pytest.approx([1.0e-10, 0.8e-10])
        assert sub_pipe.retardation_times == pytest.approx([0.05, 0.5])

    assert split.valve_node.air_polytropic_n == pytest.approx(1.3)
    assert split.valve_node.air_anti_slam_diameter == pytest.approx(3.0)
    assert split.valve_node.air_float_switch_psi == pytest.approx(1.5)
