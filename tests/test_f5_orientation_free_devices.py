"""MOC Engine Audit F5 regression tests: orientation-free inline devices, terminal valve, and strict multi-pipe errors."""
from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _run_check_valve_layout(layout: str) -> dict:
    """Run identical R1 -- P1 -- CV -- P2 -- R2 transient across 4 pipe-drawing orientations.

    Source R1 drops from 250 ft to 120 ft over 0.2 s while R2 holds 200 ft, triggering
    flow deceleration and check-valve closure.
    """
    L = 1000.0
    d_in = 12.0
    hw_c = 120.0
    q0 = 1000.0
    h_r1 = 250.0
    h_r2 = 200.0

    s = rm.MOCSolver()
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = h_r1
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = h_r2
    cv = rm.NodeInput()
    cv.id = "CV"; cv.type = "CheckValve"; cv.head = 225.0; cv.diameter = d_in; cv.closure_time = 0.05
    if layout != "horizontal":
        cv.upstream_pipe = "P1"

    p1 = rm.PipeInput(); p1.id = "P1"; p1.length = L; p1.diameter = d_in; p1.roughness = hw_c
    p2 = rm.PipeInput(); p2.id = "P2"; p2.length = L; p2.diameter = d_in; p2.roughness = hw_c

    if layout == "horizontal":
        # Standard: R1 -> CV -> R2
        p1.from_node, p1.to_node, p1.flow_gpm = "R1", "CV", q0
        p2.from_node, p2.to_node, p2.flow_gpm = "CV", "R2", q0
    elif layout == "vertical_2_out":
        # 0 in, 2 out: CV -> R1 (flow -q0) and CV -> R2 (flow +q0)
        p1.from_node, p1.to_node, p1.flow_gpm = "CV", "R1", -q0
        p2.from_node, p2.to_node, p2.flow_gpm = "CV", "R2", q0
    elif layout == "vertical_2_in":
        # 2 in, 0 out: R1 -> CV (flow +q0) and R2 -> CV (flow -q0)
        p1.from_node, p1.to_node, p1.flow_gpm = "R1", "CV", q0
        p2.from_node, p2.to_node, p2.flow_gpm = "R2", "CV", -q0
    elif layout == "rotated_180":
        # Both pipes reversed: CV -> R1 (flow -q0) and R2 -> CV (flow -q0)
        p1.from_node, p1.to_node, p1.flow_gpm = "CV", "R1", -q0
        p2.from_node, p2.to_node, p2.flow_gpm = "R2", "CV", -q0
    else:
        raise ValueError(layout)

    s.add_node(r1); s.add_node(cv); s.add_node(r2)
    s.add_pipe(p1); s.add_pipe(p2)
    s.set_head_schedule("R1", [(0.0, h_r1), (0.5, h_r1), (0.7, 120.0), (6.0, 120.0)])
    return s.run(total_time=6.0, dt=0.01)


def test_f5_check_valve_horizontal_vertical_and_rotated_180_are_identical():
    """Audit F5: CheckValve drawn horizontal, vertical (2-out / 2-in), and rotated 180 deg give identical traces."""
    ref = _run_check_valve_layout("horizontal")
    ref_h = np.asarray(ref["node_head"]["CV"])
    ref_pos = np.asarray(ref["valve_position"]["CV"])
    ref_q1 = np.asarray(ref["pipe_flow_gpm"]["P1"])

    # Verify check valve actually closed when source dropped below R2
    t = np.asarray(ref["time"])
    assert ref_pos[-1] < 0.01, f"Expected check valve to close on head drop, final pos={ref_pos[-1]}"
    assert abs(float(np.mean(ref_q1[t >= 4.0]))) < 10.0, (
        f"Expected mean pipe flow to stop after closure, got {float(np.mean(ref_q1[t >= 4.0])):.2f} gpm"
    )

    for layout, sign_p1 in [("vertical_2_out", -1.0), ("vertical_2_in", 1.0), ("rotated_180", -1.0)]:
        res = _run_check_valve_layout(layout)
        np.testing.assert_allclose(res["node_head"]["CV"], ref_h, rtol=0.0, atol=1e-9)
        np.testing.assert_allclose(res["valve_position"]["CV"], ref_pos, rtol=0.0, atol=1e-9)
        np.testing.assert_allclose(sign_p1 * np.asarray(res["pipe_flow_gpm"]["P1"]), ref_q1, rtol=0.0, atol=1e-8)


def test_f5_terminal_valve_orientation_free_follows_sqrt_dh():
    """Terminal valve connected at from_node (0 in, 1 out) matches 1-in/0-out sqrt(dH) law within 1%."""
    L = 2000.0
    d_in = 12.0
    hw_c = 120.0
    q0 = 1000.0
    hf0 = 10.44 * L * (q0 ** 1.852) / ((hw_c ** 1.852) * (d_in ** 4.871))
    h_r0 = 250.0 + hf0

    s = rm.MOCSolver()
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = h_r0
    v1 = rm.NodeInput(); v1.id = "V1"; v1.type = "Valve"; v1.head = 250.0; v1.diameter = d_in; v1.current_setting = 100.0
    p1 = rm.PipeInput()
    p1.id = "P1"; p1.from_node = "V1"; p1.to_node = "R1"  # drawn backwards!
    p1.length = L; p1.diameter = d_in; p1.roughness = hw_c; p1.flow_gpm = -q0

    s.add_node(r1); s.add_node(v1); s.add_pipe(p1)
    s.set_head_schedule("R1", [(0.0, h_r0), (1.0, h_r0 + 50.0), (15.0, h_r0 + 50.0)])
    res = s.run(total_time=15.0, dt=0.01)

    t = np.asarray(res["time"])
    late = t >= 12.0
    h_late = float(np.mean(np.asarray(res["node_head"]["V1"])[late]))
    q_late = float(np.mean(-np.asarray(res["pipe_flow_gpm"]["P1"])[late]))
    q_expected = q0 * math.sqrt(h_late / 250.0)
    assert abs(q_late - q_expected) / q_expected <= 0.01


def test_f5_multi_pipe_valve_raises_exception_not_reservoir():
    """Audit F5: a Valve with 3 connected pipes must raise ValueError, not silently act as a fixed-head reservoir."""
    s = rm.MOCSolver()
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 200.0
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 150.0
    r3 = rm.NodeInput(); r3.id = "R3"; r3.type = "PressureBoundary"; r3.head = 150.0
    v1 = rm.NodeInput(); v1.id = "V1"; v1.type = "Valve"; v1.head = 180.0; v1.diameter = 12.0

    p1 = rm.PipeInput(); p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"; p1.length = 400.0; p1.diameter = 12.0
    p2 = rm.PipeInput(); p2.id = "P2"; p2.from_node = "V1"; p2.to_node = "R2"; p2.length = 400.0; p2.diameter = 12.0
    p3 = rm.PipeInput(); p3.id = "P3"; p3.from_node = "V1"; p3.to_node = "R3"; p3.length = 400.0; p3.diameter = 12.0

    s.add_node(r1); s.add_node(r2); s.add_node(r3); s.add_node(v1)
    s.add_pipe(p1); s.add_pipe(p2); s.add_pipe(p3)

    with pytest.raises(ValueError, match="unsupported topology"):
        s.run(total_time=0.1, dt=0.01)


def test_f5_ambiguous_same_side_zero_flow_check_valve_raises():
    """2 outgoing pipes at a zero-flow CheckValve without upstream_pipe raises ValueError."""
    s = rm.MOCSolver()
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 200.0
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 200.0
    cv = rm.NodeInput(); cv.id = "CV"; cv.type = "CheckValve"; cv.head = 200.0; cv.diameter = 12.0

    p1 = rm.PipeInput(); p1.id = "P1"; p1.from_node = "CV"; p1.to_node = "R1"; p1.length = 400.0; p1.diameter = 12.0; p1.flow_gpm = 0.0
    p2 = rm.PipeInput(); p2.id = "P2"; p2.from_node = "CV"; p2.to_node = "R2"; p2.length = 400.0; p2.diameter = 12.0; p2.flow_gpm = 0.0

    s.add_node(r1); s.add_node(r2); s.add_node(cv)
    s.add_pipe(p1); s.add_pipe(p2)

    with pytest.raises(ValueError, match="upstream_pipe"):
        s.run(total_time=0.1, dt=0.01)
