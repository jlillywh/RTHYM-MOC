"""Unit and physics tests for transient pipe forces and device sizing assistants (roadmap item 9)."""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as m


def test_dead_end_and_bend_thrust_analytical_us_and_si() -> None:
    # 12-in pipe, 100 psi static pressure, zero flow -> A = pi/4 * 144 = 113.0973 in^2 -> 11,309.73 lbf
    p_psi = np.array([100.0, 150.0])
    f_dead_us = m.dead_end_thrust_series(p_psi, diameter=12.0, unit_system="us")
    f_dead_si = m.dead_end_thrust_series(
        p_psi * m.PSI_TO_KPA, diameter=12.0 * m.IN_TO_MM, unit_system="si"
    )
    expected_static = p_psi * (0.25 * math.pi * 144.0)
    np.testing.assert_allclose(f_dead_us, expected_static, rtol=1e-12)
    np.testing.assert_allclose(f_dead_us * m.LBF_TO_KN, f_dead_si, rtol=1e-5)

    # 90-deg bend: F_R = sqrt(2) * F_axial; 180-deg U-bend: F_R = 2 * F_axial
    f_90 = m.bend_thrust_series(p_psi, diameter=12.0, angle_deg=90.0, unit_system="us")
    f_180 = m.bend_thrust_series(p_psi, diameter=12.0, angle_deg=180.0, unit_system="us")
    np.testing.assert_allclose(f_90, math.sqrt(2.0) * expected_static, rtol=1e-12)
    np.testing.assert_allclose(f_180, 2.0 * expected_static, rtol=1e-12)

    # US vs SI equivalence including momentum flux (exact lbf <-> kN match)
    q_gpm = np.array([1000.0, 2000.0])
    f_us = m.bend_thrust_series(p_psi, diameter=12.0, angle_deg=45.0, flow=q_gpm, unit_system="us")
    f_si = m.bend_thrust_series(
        p_psi * m.PSI_TO_KPA,
        diameter=12.0 * m.IN_TO_MM,
        angle_deg=45.0,
        flow=q_gpm * m.GPM_TO_M3S,
        unit_system="si",
    )
    np.testing.assert_allclose(f_us * m.LBF_TO_KN, f_si, rtol=1e-5)
    assert np.all(f_us > m.bend_thrust_series(p_psi, diameter=12.0, angle_deg=45.0))


def test_reducer_and_unbalanced_pipe_force_validation() -> None:
    p1 = np.array([100.0, 120.0])
    p2 = np.array([90.0, 80.0])
    # Single-pressure reducer 12 in -> 6 in: F = p * (A1 - A2)
    f_red_same = m.reducer_thrust_series(p1, diameter_up=12.0, diameter_dn=6.0)
    expected_a = 0.25 * math.pi * (144.0 - 36.0)
    np.testing.assert_allclose(f_red_same, p1 * expected_a, rtol=1e-12)

    # Differential pressure + momentum
    f_red_diff = m.reducer_thrust_series(
        p1, diameter_up=12.0, diameter_dn=6.0, pressure_dn=p2, flow=np.array([500.0, 500.0])
    )
    assert f_red_diff[1] > f_red_same[1]

    # Unbalanced straight-run pressure wave force: (p1 - p2) * A
    f_unbal = m.unbalanced_pipe_force_series(p1, p2, diameter=12.0)
    np.testing.assert_allclose(f_unbal, (p1 - p2) * (0.25 * math.pi * 144.0), rtol=1e-12)

    with pytest.raises(ValueError, match="diameter"):
        m.dead_end_thrust_series(p1, diameter=0.0)
    with pytest.raises(ValueError, match="specific_gravity"):
        m.dead_end_thrust_series(p1, diameter=12.0, specific_gravity=-1.0)
    with pytest.raises(ValueError, match="angle_deg"):
        m.bend_thrust_series(p1, diameter=12.0, angle_deg=0.0)
    with pytest.raises(ValueError, match="angle_deg"):
        m.bend_thrust_series(p1, diameter=12.0, angle_deg=181.0)


def test_summarize_pipe_forces_us_si_and_table() -> None:
    t = np.array([0.0, 0.1, 0.2, 0.3])
    us_res = {
        "time": t,
        "node_pressure": {
            "N1": np.array([50.0, 120.0, 40.0, 60.0]),
            "N2": np.array([48.0, 50.0, 130.0, 55.0]),
        },
        "pipe_flow_gpm": {"P1": np.array([400.0, 200.0, -50.0, 100.0])},
    }
    specs: list[m.FittingSpec] = [
        {"id": "B90", "kind": "bend", "node_id": "N1", "pipe_id": "P1", "diameter": 12.0, "angle_deg": 90.0},
        {"kind": "dead_end", "node_id": "N2", "diameter": 12.0},
        {"id": "RED", "kind": "reducer", "upstream_node_id": "N1", "downstream_node_id": "N2", "diameter": 12.0, "downstream_diameter": 6.0},
        {"id": "RUN", "kind": "pipe_run", "upstream_node_id": "N1", "downstream_node_id": "N2", "diameter": 12.0},
    ]
    summary = m.summarize_pipe_forces(us_res, specs)
    assert summary["unit_system"] == "us"
    assert summary["force_units"] == "lbf"
    assert set(summary["elements"].keys()) == {"B90", "dead_end_1", "RED", "RUN"}
    assert summary["elements"]["B90"]["max_time_s"] == pytest.approx(0.1)
    # RUN has p1-p2 = +70 psi at t=0.1 and -90 psi at t=0.2 -> peak_abs at t=0.2
    assert summary["elements"]["RUN"]["peak_abs_time_s"] == pytest.approx(0.2)
    assert summary["elements"]["RUN"]["min"] < 0.0 < summary["elements"]["RUN"]["max"]

    table = m.format_force_table(summary)
    assert "Transient Pipe Forces & Thrust Envelopes (lbf)" in table
    assert "B90" in table and "RUN" in table

    # SI auto-detect + explicit unit_system override
    si_res = {
        "time": t,
        "node_pressure_kpa": {"N1": us_res["node_pressure"]["N1"] * m.PSI_TO_KPA},
        "pipe_flow_m3s": {"P1": us_res["pipe_flow_gpm"]["P1"] * m.GPM_TO_M3S},
    }
    si_summary = m.summarize_pipe_forces(
        si_res,
        [{"id": "B90", "kind": "bend", "node_id": "N1", "pipe_id": "P1", "diameter": 12.0 * m.IN_TO_MM, "angle_deg": 90.0}],
    )
    assert si_summary["unit_system"] == "si"
    assert si_summary["force_units"] == "kN"
    assert si_summary["elements"]["B90"]["max"] == pytest.approx(
        summary["elements"]["B90"]["max"] * m.LBF_TO_KN, rel=1e-5
    )

    explicit_us = m.summarize_pipe_forces(
        us_res, [{"id": "DE", "kind": "dead_end", "node_id": "N1", "diameter": 12.0}], unit_system="us"
    )
    assert explicit_us["unit_system"] == "us"

    with pytest.raises(ValueError, match="Unsupported fitting kind"):
        m.summarize_pipe_forces(us_res, [{"id": "X", "kind": "invalid", "diameter": 12.0}])  # type: ignore[typeddict-item]


def test_sizing_valve_closure_time() -> None:
    # Slow closure required: L=4000 ft, a=4000 fps -> Tc=2.0 s, V0=4 fps -> dH_J = 496.9 ft
    res = m.size_valve_closure_time(
        pipe_length_ft=4000.0,
        wave_speed_fps=4000.0,
        initial_velocity_fps=4.0,
        allowable_surge_head_ft=100.0,
    )
    assert res["regime"] == "slow_closure_required"
    assert res["critical_period_s"] == pytest.approx(2.0)
    assert res["joukowsky_head_ft"] == pytest.approx(4000.0 * 4.0 / m.G_FT_S2)
    assert res["min_linear_closure_s"] == pytest.approx(2.0 * 4000.0 * 4.0 / (m.G_FT_S2 * 100.0))
    assert res["recommended_closure_s"] == pytest.approx(res["min_linear_closure_s"] * 1.25)

    # Rapid closure acceptable
    rapid = m.size_valve_closure_time(
        pipe_length_ft=1000.0,
        wave_speed_fps=4000.0,
        initial_velocity_fps=0.5,
        allowable_surge_head_ft=200.0,
    )
    assert rapid["regime"] == "rapid_acceptable"
    assert rapid["min_linear_closure_s"] == pytest.approx(0.5)
    assert rapid["surge_reduction_ratio"] == pytest.approx(1.0)

    with pytest.raises(ValueError, match="pipe_length_ft"):
        m.size_valve_closure_time(0.0, 4000.0, 4.0, 100.0)


def test_sizing_hydropneumatic_tank_air_valve_and_relief_valve() -> None:
    # Polytropic (n=1.2) vs isothermal (n=1.0) energy-balance sizing
    poly = m.size_hydropneumatic_tank(
        pipe_length_ft=3000.0,
        diameter_in=12.0,
        initial_flow_gpm=1000.0,
        initial_head_ft=180.0,
        min_allowable_head_ft=60.0,
        polytropic_n=1.2,
    )
    iso = m.size_hydropneumatic_tank(
        pipe_length_ft=3000.0,
        diameter_in=12.0,
        initial_flow_gpm=1000.0,
        initial_head_ft=180.0,
        min_allowable_head_ft=60.0,
        polytropic_n=1.0,
    )
    # Isothermal expansion delivers more work per unit initial gas volume -> smaller V0_min
    assert iso["min_gas_volume_ft3"] < poly["min_gas_volume_ft3"]
    assert poly["recommended_tank_volume_ft3"] > poly["max_expanded_gas_volume_ft3"] > poly["recommended_gas_volume_ft3"]
    assert poly["recommended_orifice_diameter_in"] == pytest.approx(6.0)

    with pytest.raises(ValueError, match="liquid_heel_fraction"):
        m.size_hydropneumatic_tank(3000.0, 12.0, 1000.0, 180.0, 60.0, liquid_heel_fraction=1.0)
    with pytest.raises(ValueError, match="Absolute minimum head"):
        m.size_hydropneumatic_tank(3000.0, 12.0, 1000.0, 180.0, -50.0)
    with pytest.raises(ValueError, match="must exceed min_allowable_head_ft"):
        m.size_hydropneumatic_tank(3000.0, 12.0, 1000.0, 60.0, 80.0)

    # Air valve sizing (standard size + oversized fallback > 24 in)
    av = m.size_air_valve(max_drain_flow_gpm=1500.0, max_vacuum_psi=3.0)
    assert av["nominal_intake_diameter_in"] >= av["min_intake_diameter_in"]
    assert av["recommended_release_diameter_in"] == pytest.approx(av["min_intake_diameter_in"] * 0.25)
    av_huge = m.size_air_valve(max_drain_flow_gpm=500000.0, max_vacuum_psi=1.0)
    assert av_huge["nominal_intake_diameter_in"] >= 25.0

    # Relief valve sizing (orifice check Q = Cd * A * sqrt(2*g*dH))
    srv = m.size_relief_valve(
        relief_flow_gpm=800.0, set_pressure_psi=120.0, max_pressure_psi=144.0
    )
    assert srv["overpressure_accumulation_pct"] == pytest.approx(20.0)
    q_check = (
        0.62
        * (srv["min_orifice_area_in2"] / 144.0)
        * math.sqrt(2.0 * m.G_FT_S2 * srv["driving_head_ft"])
    )
    assert q_check == pytest.approx(srv["relief_flow_cfs"], rel=1e-12)
    assert srv["nominal_diameter_in"] >= srv["min_orifice_diameter_in"]

    with pytest.raises(ValueError, match="backpressure_psi"):
        m.size_relief_valve(500.0, 100.0, 120.0, backpressure_psi=-5.0)
    with pytest.raises(ValueError, match="max_pressure_psi"):
        m.size_relief_valve(500.0, 120.0, 120.0)
    with pytest.raises(ValueError, match="set_pressure_psi"):
        m.size_relief_valve(500.0, 20.0, 120.0, backpressure_psi=25.0)


def _node(node_id: str, node_type: str, **kwargs: float) -> m.NodeInput:
    n = m.NodeInput()
    n.id = node_id
    n.type = node_type
    for k, v in kwargs.items():
        setattr(n, k, v)
    return n


def _pipe(pipe_id: str, frm: str, to: str, **kwargs: float) -> m.PipeInput:
    p = m.PipeInput()
    p.id = pipe_id
    p.from_node = frm
    p.to_node = to
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def test_sized_hydropneumatic_tank_protects_moc_pump_trip_and_force_audit() -> None:
    """End-to-end physics check: a tank sized by size_hydropneumatic_tank prevents vacuum on pump trip."""
    sizing = m.size_hydropneumatic_tank(
        pipe_length_ft=2000.0,
        diameter_in=12.0,
        initial_flow_gpm=1000.0,
        initial_head_ft=180.0,
        min_allowable_head_ft=100.0,
    )

    def _run(with_tank: bool) -> dict:
        s = m.MOCSolver()
        s.add_node(_node("R_SUCT", "PressureBoundary", head=20.0))
        s.add_node(
            _node(
                "PUMP",
                "Pump",
                elevation=0.0,
                head=180.0,
                design_head=160.0,
                design_flow=1000.0,
                inertia_wr2=5.0,
            )
        )
        s.add_node(_node("CV1", "CheckValve", elevation=0.0, head=180.0))
        if with_tank:
            s.add_node(
                _node(
                    "J_PROT",
                    "HydropneumaticTank",
                    elevation=0.0,
                    head=180.0,
                    gas_volume=sizing["recommended_gas_volume_ft3"],
                    tank_volume=sizing["recommended_tank_volume_ft3"],
                    polytropic_n=sizing["polytropic_n"],
                    diameter=sizing["recommended_orifice_diameter_in"],
                    loss_coeff_in=sizing["recommended_loss_coeff_in"],
                    loss_coeff_out=sizing["recommended_loss_coeff_out"],
                )
            )
        else:
            s.add_node(_node("J_PROT", "Junction", elevation=0.0, head=180.0))
        s.add_node(_node("R_DST", "PressureBoundary", head=175.0))
        s.add_pipe(_pipe("P_SUCT", "R_SUCT", "PUMP", length=200.0, diameter=12.0, roughness=130.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P_CV", "PUMP", "CV1", length=80.0, diameter=12.0, roughness=130.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P_DISCH", "CV1", "J_PROT", length=80.0, diameter=12.0, roughness=130.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P_MAIN", "J_PROT", "R_DST", length=2000.0, diameter=12.0, roughness=130.0, flow_gpm=1000.0))
        s.set_pump_schedule("PUMP", [(0.0, 100.0), (0.1, 100.0), (0.15, 0.0), (4.0, 0.0)])
        return s.run(total_time=3.0, dt=0.01)

    res_base = _run(with_tank=False)
    res_prot = _run(with_tank=True)
    min_h_base = float(np.min(res_base["node_head"]["J_PROT"]))
    min_h_prot = float(np.min(res_prot["node_head"]["J_PROT"]))
    assert min_h_prot > min_h_base + 50.0
    assert min_h_prot > 100.0

    # Also verify summarize_pipe_forces runs cleanly on live solver output
    forces = m.summarize_pipe_forces(
        res_prot,
        [
            {"id": "Discharge_Bend", "kind": "bend", "node_id": "J_PROT", "pipe_id": "P_MAIN", "diameter": 12.0, "angle_deg": 90.0},
            {"id": "Main_Anchor", "kind": "pipe_run", "upstream_node_id": "J_PROT", "downstream_node_id": "R_DST", "diameter": 12.0},
        ],
    )
    assert forces["elements"]["Discharge_Bend"]["peak_abs"] > 0.0
    assert forces["elements"]["Main_Anchor"]["peak_abs"] > 0.0
