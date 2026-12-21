"""MOC Engine Audit F8 regression tests: SRV set_head + smooth ramp & terminal valve orifice outlet."""
from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def test_f8_srv_static_hold_no_false_transient():
    """Audit E4: static 300 ft system with SRV trigger at 400 ft holds 300 +/- 0.01 ft for 60 s."""
    s = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"; r1.type = "PressureBoundary"; r1.elevation = 0.0; r1.head = 300.0
    s.add_node(r1)

    srv = rm.NodeInput()
    srv.id = "SRV"; srv.type = "SurgeReliefValve"; srv.elevation = 0.0
    srv.head = 300.0
    srv.set_head = 400.0
    srv.diameter = 4.0
    srv.loss_coeff_out = 0.6
    s.add_node(srv)

    j2 = rm.NodeInput()
    j2.id = "J2"; j2.type = "Junction"; j2.elevation = 0.0; j2.head = 300.0; j2.demand = 0.0
    s.add_node(j2)

    p1 = rm.PipeInput()
    p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "SRV"
    p1.length = 1000.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 0.0
    s.add_pipe(p1)

    p2 = rm.PipeInput()
    p2.id = "P2"; p2.from_node = "SRV"; p2.to_node = "J2"
    p2.length = 1000.0; p2.diameter = 12.0; p2.roughness = 120.0; p2.flow_gpm = 0.0
    s.add_pipe(p2)

    res = s.run(total_time=60.0, dt=0.01)
    srv_h = np.asarray(res["node_head"]["SRV"])
    j2_h = np.asarray(res["node_head"]["J2"])
    srv_pos = np.asarray(res["valve_position"]["SRV"])

    assert np.max(np.abs(srv_h - 300.0)) <= 0.01, f"SRV head drifted: {np.min(srv_h):.4f}..{np.max(srv_h):.4f}"
    assert np.max(np.abs(j2_h - 300.0)) <= 0.01, f"J2 head drifted: {np.min(j2_h):.4f}..{np.max(j2_h):.4f}"
    assert np.max(srv_pos) == 0.0, "SRV must remain closed in static 300 ft system with 400 ft trigger"


def test_f8_srv_smooth_relief_single_cycle_on_surge():
    """Valve closure triggering SRV gives smooth proportional opening/closing with no bang-bang chatter."""
    s = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"; r1.type = "PressureBoundary"; r1.elevation = 0.0; r1.head = 200.0
    s.add_node(r1)

    srv = rm.NodeInput()
    srv.id = "SRV"; srv.type = "SurgeReliefValve"; srv.elevation = 0.0
    srv.head = 197.0
    srv.set_head = 250.0
    srv.diameter = 3.0
    srv.loss_coeff_out = 0.6
    srv.opening_time = 0.10
    srv.closing_time = 0.40
    s.add_node(srv)

    v1 = rm.NodeInput()
    v1.id = "V1"; v1.type = "Valve"; v1.elevation = 0.0; v1.head = 194.0
    v1.diameter = 12.0; v1.current_setting = 100.0
    s.add_node(v1)

    r2 = rm.NodeInput()
    r2.id = "R2"; r2.type = "PressureBoundary"; r2.elevation = 0.0; r2.head = 194.0
    s.add_node(r2)

    p1 = rm.PipeInput()
    p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "SRV"
    p1.length = 2000.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 1000.0
    s.add_pipe(p1)

    p2 = rm.PipeInput()
    p2.id = "P2"; p2.from_node = "SRV"; p2.to_node = "V1"
    p2.length = 2000.0; p2.diameter = 12.0; p2.roughness = 120.0; p2.flow_gpm = 1000.0
    s.add_pipe(p2)

    p3 = rm.PipeInput()
    p3.id = "P3"; p3.from_node = "V1"; p3.to_node = "R2"
    p3.length = 40.0; p3.diameter = 12.0; p3.roughness = 120.0; p3.flow_gpm = 1000.0
    s.add_pipe(p3)

    s.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])
    res = s.run(total_time=6.0, dt=0.01)

    pos = np.asarray(res["valve_position"]["SRV"])
    assert pos[0] == 0.0
    assert np.max(pos) > 0.2, "SRV should open during surge"
    # Smooth motion: single-step position jump bounded by dt / opening_time
    max_step_jump = float(np.max(np.abs(np.diff(pos))))
    assert max_step_jump <= (0.01 / 0.10) + 1e-9, f"Bang-bang step jump detected: {max_step_jump:.4f}"
    # Intermediate partial positions exist (not purely 0/1)
    assert np.any((pos > 0.05) & (pos < 0.95)), "SRV trace must ramp smoothly through partial positions"
    # At most one open-close cycle on the primary surge window (0..2.0 s)
    t = np.asarray(res["time"])
    w = pos[t <= 2.0] > 1e-6
    rising_edges = int(np.sum((~w[:-1]) & w[1:]))
    assert rising_edges <= 1, f"Expected <=1 open cycle on primary surge, saw {rising_edges}"


def test_f8_terminal_valve_follows_sqrt_dh_orifice_law():
    """Audit E3c: terminal valve to atmosphere follows Q = tau * Q0 * sqrt(dH / dH0) within 1%."""
    L = 2000.0
    d_in = 12.0
    hw_c = 120.0
    q0_gpm = 1000.0
    hf0 = 10.44 * L * (q0_gpm ** 1.852) / ((hw_c ** 1.852) * (d_in ** 4.871))
    h_r0 = 250.0 + hf0
    h_v0 = 250.0

    s = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"; r1.type = "PressureBoundary"; r1.elevation = 0.0; r1.head = h_r0
    s.add_node(r1)

    v1 = rm.NodeInput()
    v1.id = "V1"; v1.type = "Valve"; v1.elevation = 0.0; v1.head = h_v0
    v1.diameter = d_in; v1.current_setting = 100.0
    s.add_node(v1)

    p1 = rm.PipeInput()
    p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"
    p1.length = L; p1.diameter = d_in; p1.roughness = hw_c; p1.flow_gpm = q0_gpm
    s.add_pipe(p1)

    # Reservoir rises +50 ft over 1 s, then holds for 14 s to reach new steady state
    s.set_head_schedule("R1", [(0.0, h_r0), (1.0, h_r0 + 50.0), (15.0, h_r0 + 50.0)])
    res = s.run(total_time=15.0, dt=0.01)

    t = np.asarray(res["time"])
    h_v = np.asarray(res["node_head"]["V1"])
    q_p = np.asarray(res["pipe_flow_gpm"]["P1"])

    late = t >= 12.0
    h_late = float(np.mean(h_v[late]))
    q_late = float(np.mean(q_p[late]))

    # Must NOT stay frozen at 250 ft!
    assert h_late > h_v0 + 40.0, f"Terminal valve acted like fixed-head reservoir: H_late={h_late:.2f} ft"

    q_expected = q0_gpm * math.sqrt(h_late / h_v0)
    rel_err = abs(q_late - q_expected) / q_expected
    assert rel_err <= 0.01, f"Terminal valve Q={q_late:.2f} gpm vs sqrt(dH)={q_expected:.2f} gpm ({rel_err*100:.3f}%)"
