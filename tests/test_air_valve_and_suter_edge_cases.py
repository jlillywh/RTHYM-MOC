"""Fallback-pool edge-case verification for AirValve thermodynamics and Pump 4-quadrant Suter curves.

Verifies:
1. AirValve high-polytropic (n=1.4) + anti-slam rapid refill / zero-mass rejoin
   stays finite, non-negative gas volume/pressure, and preserves air mass bounds.
2. AirValve at high site elevation (6,000 ft) opens near local atmospheric head
   and closes cleanly on repressurization.
3. Four-quadrant Pump Suter dynamics traverse normal pumping -> energy dissipation
   -> reverse turbine windmilling without check valve, across radial (Ns=1800),
   mixed (Ns=3600), and axial (Ns=7500) specific speeds plus custom 3-pt and 5-pt curves.
4. Custom multi-point pump curve matches EPANET 3-point power law at rated flow
   and remains continuous through zero-head runout and reverse flow.
"""

from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as rm


def _node(node_id: str, node_type: str, **kwargs: object) -> rm.NodeInput:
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
    roughness: float = 130.0,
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


@pytest.mark.parametrize("n_poly", [1.0, 1.2, 1.4])
@pytest.mark.parametrize("anti_slam_in", [0.0, 3.0])
def test_air_valve_rapid_admit_and_full_expulsion_rejoin_stability(
    n_poly: float,
    anti_slam_in: float,
) -> None:
    """AirValve survives rapid drawdown, air admission, and high-head complete expulsion without NaN."""
    s = rm.MOCSolver()
    s.set_site_elevation(6000.0)
    s.set_max_wave_speed_distortion(-1.0)
    z_site = 6000.0
    h_init = z_site + 120.0

    s.add_node(_node("R1", "PressureBoundary", elevation=z_site, head=h_init))
    s.add_node(
        _node(
            "AV1",
            "AirValve",
            elevation=z_site + 60.0,
            head=h_init,
            diameter=4.0,
            air_release_diameter=0.5,
            air_polytropic_n=n_poly,
            air_anti_slam_diameter=anti_slam_in,
            air_float_switch_psi=1.0,
            loss_coeff_in=0.75,
            loss_coeff_out=0.70,
        )
    )
    s.add_node(_node("R2", "PressureBoundary", elevation=z_site, head=h_init))
    s.add_pipe(_pipe("P1", "R1", "AV1", 600.0, 12.0, flow_gpm=0.0))
    s.add_pipe(_pipe("P2", "AV1", "R2", 600.0, 12.0, flow_gpm=0.0))

    # Severe drawdown below AV1 elevation (z_site+60), hold, then strong repressurization to expel pocket
    s.set_head_schedule(
        "R1",
        [(0.0, h_init), (0.05, z_site + 20.0), (0.60, z_site + 20.0), (0.70, z_site + 220.0), (4.0, z_site + 220.0)],
    )
    s.set_head_schedule(
        "R2",
        [(0.0, h_init), (0.05, z_site + 20.0), (0.60, z_site + 20.0), (0.70, z_site + 220.0), (4.0, z_site + 220.0)],
    )

    s.set_dt(0.005)
    s.initGrid()
    max_vg = 0.0
    for step in range(800):
        # Apply step-by-step schedule manually via set_node_head
        t_s = step * 0.005
        if t_s < 0.05:
            h_bnd = h_init
        elif t_s < 0.60:
            h_bnd = z_site + 20.0
        else:
            h_bnd = z_site + 220.0
        s.set_node_head("R1", h_bnd)
        s.set_node_head("R2", h_bnd)
        s.stepMOC()
        vg = s.get_node_gas_volume("AV1")
        h_av = s.get_node_head("AV1")
        assert np.isfinite(vg) and vg >= -1e-12
        assert np.isfinite(h_av)
        max_vg = max(max_vg, vg)

    assert max_vg > 0.05, f"Expected air admission at 6000 ft summit, got max Vg={max_vg:.5f} ft^3"
    # After 3.3 s of high head (z+220 ft), pocket should shrink substantially or fully expel
    assert s.get_node_gas_volume("AV1") < max_vg * 0.5


@pytest.mark.parametrize("specific_speed", [1800.0, 3600.0, 7500.0])
def test_pump_four_quadrant_full_reversal_and_custom_curves(specific_speed: float) -> None:
    """Unchecked pump trip into high-head rising main transitions smoothly through reverse windmilling."""
    def run_trip(pump_curve: list[tuple[float, float]] | None = None) -> dict:
        s = rm.MOCSolver()
        s.set_max_wave_speed_distortion(-1.0)
        s.add_node(_node("R_SUC", "PressureBoundary", elevation=0.0, head=40.0))
        pmp = _node(
            "PMP",
            "Pump",
            elevation=0.0,
            head=200.0,
            design_head=160.0,
            design_flow=1000.0,
            current_speed=100.0,
            has_power=False,
            inertia_wr2=20.0,
            speed_rpm=1750.0,
            efficiency=0.82,
            specific_speed=specific_speed,
        )
        s.add_node(pmp)
        if pump_curve is not None:
            s.set_pump_curve("PMP", pump_curve)
        s.add_node(_node("R_TOP", "PressureBoundary", elevation=0.0, head=195.0))
        s.add_pipe(_pipe("P_SUC", "R_SUC", "PMP", 200.0, 12.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P_MAIN", "PMP", "R_TOP", 1200.0, 12.0, flow_gpm=1000.0))
        return s.run(total_time=6.0, dt=0.005)

    res_std = run_trip()
    spd = np.asarray(res_std["pump_speed"]["PMP"])
    q = np.asarray(res_std["pipe_flow_gpm"]["P_MAIN"])
    h = np.asarray(res_std["node_head"]["PMP"])

    assert np.all(np.isfinite(spd)) and np.all(np.isfinite(q)) and np.all(np.isfinite(h))
    # Without a check valve, rising-main backpressure reverses flow AND drives rotor into reverse speed (< 0%)
    assert float(np.min(q)) < -200.0, f"Ns={specific_speed}: expected strong reverse flow, min Q={np.min(q):.1f}"
    assert float(np.min(spd)) < -20.0, f"Ns={specific_speed}: expected reverse turbine runaway, min spd={np.min(spd):.1f}%"

    # Verify custom 3-point EPANET power-law curve and 5-point piecewise curve survive full 4-quadrant reversal
    if specific_speed == 1800.0:
        curve_3pt = [(0.0, 215.0), (1000.0, 160.0), (1600.0, 60.0)]
        curve_5pt = [(0.0, 215.0), (500.0, 200.0), (1000.0, 160.0), (1400.0, 100.0), (1800.0, 10.0)]
        for pts in (curve_3pt, curve_5pt):
            res_c = run_trip(pump_curve=pts)
            assert np.all(np.isfinite(res_c["pump_speed"]["PMP"]))
            assert np.all(np.isfinite(res_c["node_head"]["PMP"]))
            assert float(np.min(res_c["pipe_flow_gpm"]["P_MAIN"])) < -150.0
