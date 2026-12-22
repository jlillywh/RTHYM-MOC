"""Validation tests for AirValve polytropic thermodynamics and dual-stage anti-slam float mechanics (Roadmap Item 8)."""
from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as rm


def _run_air_valve_trip_and_restart(
    *,
    air_polytropic_n: float = 1.0,
    air_release_diameter: float = 0.25,
    air_anti_slam_diameter: float = 0.0,
    air_float_switch_psi: float = 1.0,
    total_time: float = 8.0,
    restart_time: float = 2.5,
) -> dict:
    """Pump trip into a high-point air valve followed by pump restart to recompress and expel the air pocket."""
    s = rm.MOCSolver()

    for nid, ntype, kw in [
        ("Rlow", "PressureBoundary", {"head": 100.0}),
        ("PumpIn", "Junction", {"head": 100.0}),
        (
            "Pump_A",
            "Pump",
            {"design_head": 120.0, "design_flow": 500.0, "current_speed": 100.0, "head": 220.0},
        ),
        ("Jd", "Junction", {"head": 220.0}),
        (
            "Vent",
            "AirValve",
            {
                "elevation": 0.0,
                "head": 160.0,
                "diameter": 6.0,
                "air_release_diameter": air_release_diameter,
                "air_polytropic_n": air_polytropic_n,
                "air_anti_slam_diameter": air_anti_slam_diameter,
                "air_float_switch_psi": air_float_switch_psi,
                "loss_coeff_in": 0.8,
                "loss_coeff_out": 0.7,
            },
        ),
        ("Rhigh", "PressureBoundary", {"head": 160.0}),
    ]:
        nd = rm.NodeInput()
        nd.id = nid
        nd.type = ntype
        for k, v in kw.items():
            setattr(nd, k, v)
        s.add_node(nd)

    for pid, a, b, length_ft, flow_gpm in [
        ("Ps", "Rlow", "PumpIn", 500.0, 800.0),
        ("Ppump", "Pump_A", "Jd", 40.0, 800.0),
        ("Pstub", "Jd", "Vent", 40.0, 800.0),
        ("Pmain", "Vent", "Rhigh", 4000.0, 800.0),
    ]:
        p = rm.PipeInput()
        p.id = pid
        p.from_node = a
        p.to_node = b
        p.length = length_ft
        p.diameter = 12.0
        p.roughness = 130.0
        p.flow_gpm = flow_gpm
        s.add_pipe(p)

    s.set_pump_schedule(
        "Pump_A",
        [
            (0.0, 100.0),
            (0.99, 100.0),
            (1.0, 0.0),
            (restart_time - 0.01, 0.0),
            (restart_time, 100.0),
            (total_time, 100.0),
        ],
    )
    return s.run(total_time=total_time, dt=0.01)


def test_air_valve_default_isothermal_bit_identical() -> None:
    """Default air_polytropic_n=1.0 and air_anti_slam_diameter=0.0 match explicit isothermal single-orifice run."""
    r_default = _run_air_valve_trip_and_restart(total_time=5.0)
    r_explicit = _run_air_valve_trip_and_restart(
        air_polytropic_n=1.0,
        air_anti_slam_diameter=0.0,
        air_float_switch_psi=1.0,
        total_time=5.0,
    )
    np.testing.assert_array_equal(r_default["node_head"]["Vent"], r_explicit["node_head"]["Vent"])
    np.testing.assert_array_equal(r_default["node_pressure"]["Vent"], r_explicit["node_pressure"]["Vent"])


def test_air_valve_polytropic_compression_stiffens_pocket_cushion() -> None:
    """Polytropic compression (n=1.0 < 1.2 < 1.4) monotonically stiffens the cushion on restart (Martin 1976)."""
    # Nearly sealed pocket (tiny 0.0001 in bleed) isolates thermodynamic p ~ (rho/rho_atm)^n compression
    runs = {
        n: _run_air_valve_trip_and_restart(air_polytropic_n=n, air_release_diameter=0.0001, total_time=5.0)
        for n in (1.0, 1.2, 1.4)
    }

    early_heads: dict[float, float] = {}
    peak_heads: dict[float, float] = {}
    for n, r in runs.items():
        t = np.asarray(r["time"])
        h = np.asarray(r["node_head"]["Vent"])
        p = np.asarray(r["node_pressure"]["Vent"])
        # Admitted air during trip holds pocket near atmospheric
        trip_p = p[(t >= 1.0) & (t <= 2.5)]
        assert float(np.min(trip_p)) < 1.0
        # Early compression cushion head at t = 2.80 s (0.30 s into restart)
        early_heads[n] = float(h[int(np.argmin(np.abs(t - 2.80)))])
        peak_heads[n] = float(np.max(h[t >= 2.5]))

    # Stiffer polytropic exponent produces strictly higher early cushion resistance (> +40% for n=1.4 vs n=1.0)
    assert early_heads[1.4] > early_heads[1.2] > early_heads[1.0]
    assert early_heads[1.4] > early_heads[1.0] * 1.40, (
        f"Expected adiabatic cushion at t=2.80s ({early_heads[1.4]:.2f} ft) > 1.4x isothermal ({early_heads[1.0]:.2f} ft)"
    )
    # Classic Martin (1976) / Wylie & Streeter §8.4 energy balance: stiffer adiabatic cushion decelerates
    # the incoming water column sooner, producing a slightly lower ultimate collapse peak than isothermal
    assert peak_heads[1.0] > peak_heads[1.2] > peak_heads[1.4]


def test_air_valve_anti_slam_float_cuts_rejoining_peak_vs_unthrottled_large_orifice() -> None:
    """Dual-stage anti-slam float vents rapidly at low dp then throttles to small orifice, cutting slam peak."""
    # Unthrottled large 4.0 in release exhausts rapidly and slams hard on pocket closure
    r_large = _run_air_valve_trip_and_restart(
        air_polytropic_n=1.2,
        air_release_diameter=4.0,
        air_anti_slam_diameter=0.0,
        total_time=8.0,
    )
    # Dual-stage anti-slam valve: 4.0 in bulk exhaust below 1.0 psi, throttling to 0.25 in above 1.0 psi
    r_anti_1psi = _run_air_valve_trip_and_restart(
        air_polytropic_n=1.2,
        air_release_diameter=0.25,
        air_anti_slam_diameter=4.0,
        air_float_switch_psi=1.0,
        total_time=8.0,
    )
    # Higher float switch threshold (2.0 psi) stays in bulk-exhaust stage longer, between 1.0 psi and unthrottled
    r_anti_2psi = _run_air_valve_trip_and_restart(
        air_polytropic_n=1.2,
        air_release_diameter=0.25,
        air_anti_slam_diameter=4.0,
        air_float_switch_psi=2.0,
        total_time=8.0,
    )

    def post_peak(r: dict) -> float:
        t = np.asarray(r["time"])
        h = np.asarray(r["node_head"]["Vent"])
        return float(np.max(h[t >= 2.5]))

    peak_large = post_peak(r_large)
    peak_anti_1 = post_peak(r_anti_1psi)
    peak_anti_2 = post_peak(r_anti_2psi)

    assert peak_large > 315.0, f"Expected large-orifice slam peak > 315 ft, got {peak_large:.1f} ft"
    assert peak_anti_1 < peak_large - 15.0, (
        f"Anti-slam float staging (1 psi switch) should cut slam peak by >15 ft (large={peak_large:.1f}, anti={peak_anti_1:.1f})"
    )
    assert peak_anti_1 < peak_anti_2 < peak_large, (
        f"Expected monotonic peak ordering anti(1psi) < anti(2psi) < unthrottled, got {peak_anti_1:.1f}, {peak_anti_2:.1f}, {peak_large:.1f}"
    )


def test_air_valve_si_node_helper() -> None:
    """node_si() converts air_polytropic_n, air_anti_slam_diameter_mm, and air_float_switch_kpa cleanly."""
    av = rm.node_si(
        "AV_SI",
        "AirValve",
        elevation_m=40.0,
        head_m=60.0,
        diameter_mm=100.0,
        air_release_diameter_mm=10.0,
        air_polytropic_n=1.3,
        air_anti_slam_diameter_mm=75.0,
        air_float_switch_kpa=10.0,
    )
    assert av.air_polytropic_n == pytest.approx(1.3)
    assert av.air_anti_slam_diameter == pytest.approx(75.0 / 25.4, rel=1e-5)
    assert av.air_float_switch_psi == pytest.approx(10.0 / 6.894757, rel=1e-4)
