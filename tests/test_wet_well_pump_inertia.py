"""Regression tests for wet-well / non-inline Pump rotational inertia coast-down (Item 7)."""

from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as rm


def _run_wet_well_power_outage(*, inertia_wr2: float, total_time: float = 4.0) -> dict:
    """Single-pipe wet-well pump losing power (has_power=False) with configurable WR^2."""
    solver = rm.MOCSolver()

    pmp = rm.NodeInput()
    pmp.id = "PMP"
    pmp.type = "Pump"
    pmp.elevation = 0.0
    pmp.head = 180.0
    pmp.design_head = 150.0
    pmp.design_flow = 1000.0
    pmp.current_speed = 100.0
    pmp.has_power = False
    pmp.inertia_wr2 = inertia_wr2
    pmp.speed_rpm = 1750.0
    pmp.efficiency = 0.80
    solver.add_node(pmp)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "PressureBoundary"
    r2.elevation = 0.0
    r2.head = 170.0
    solver.add_node(r2)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "PMP"
    p1.to_node = "R2"
    p1.length = 2000.0
    p1.diameter = 12.0
    p1.roughness = 130.0
    p1.flow_gpm = 1000.0
    solver.add_pipe(p1)

    return solver.run(total_time=total_time, dt=0.01)


def test_wet_well_pump_with_inertia_coasts_down_smoothly_and_reduces_downsurge() -> None:
    """Wet-well pump with inertia_wr2 > 0 coasts down smoothly on power loss instead of snapping to 0%."""
    res_zero = _run_wet_well_power_outage(inertia_wr2=0.0)
    res_low = _run_wet_well_power_outage(inertia_wr2=40.0)
    res_high = _run_wet_well_power_outage(inertia_wr2=200.0)

    spd_zero = np.asarray(res_zero["pump_speed"]["PMP"])
    spd_low = np.asarray(res_low["pump_speed"]["PMP"])
    spd_high = np.asarray(res_high["pump_speed"]["PMP"])

    # 1. Zero-inertia pump snaps to 0% speed immediately
    assert spd_zero[0] == pytest.approx(0.0, abs=1e-9)

    # 2. Finite-inertia pumps coast down smoothly and monotonically, higher WR^2 coasts slower
    assert spd_low[0] > 90.0, f"Expected smooth initial coast-down (>90%), got {spd_low[0]:.2f}%"
    assert spd_high[0] > spd_low[0]
    assert np.all(np.diff(spd_low) <= 1e-9), "Coast-down speed must be monotonically non-increasing"
    assert np.all(np.diff(spd_high) <= 1e-9), "Coast-down speed must be monotonically non-increasing"
    assert spd_low[-1] < spd_low[0] - 50.0, "Low-inertia pump must substantially decelerate over 4 s"
    assert spd_high[100] > spd_low[100] + 15.0, (
        f"Higher WR^2 must retain higher speed at t=1.0s: high={spd_high[100]:.1f}% vs low={spd_low[100]:.1f}%"
    )

    # 3. Higher rotational inertia attenuates the initial pump-trip downsurge
    min_h_zero = float(np.min(res_zero["node_head"]["PMP"]))
    min_h_low = float(np.min(res_low["node_head"]["PMP"]))
    min_h_high = float(np.min(res_high["node_head"]["PMP"]))
    assert min_h_high > min_h_low > min_h_zero, (
        f"Expected downsurge attenuation with increasing WR^2: "
        f"zero={min_h_zero:.1f} ft, low={min_h_low:.1f} ft, high={min_h_high:.1f} ft"
    )
