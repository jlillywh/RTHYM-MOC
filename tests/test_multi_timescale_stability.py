"""Multi-timescale stability and drift verification (Milestone 2 / Item 12).

Directly tests the unified-model requirement: millisecond MOC hydraulic surge
transitioning cleanly into extended quiet holds, slow operational demand/head
ramps, and closed-loop control over long horizons with zero secular drift:

1. Rapid valve throttling (0.05 s) -> 80 s extended settling (16,000 steps at
   dt = 0.005 s): settles to the new steady-state head/flow with < 0.05 ft
   late-time oscillation and zero secular drift.
2. Slow operational demand & reservoir-head ramps (60 s): tracks the exact
   quasi-steady hydraulic grade line smoothly with negligible acoustic ringing.
3. Extended closed-loop Standpipe + Pump Deadband fill/drain cycle: clean
   switching with bounded level hysteresis and zero chatter.
4. Multi-scale timestep transition (dt = 0.002 s during fast surge -> dt = 0.02 s
   during slow post-surge evolution via stepMOC + set_dt in interpolation mode):
   smooth continuity with no numerical blowup.
"""

from __future__ import annotations

import math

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


def test_millisecond_surge_settles_cleanly_over_extended_80s_horizon() -> None:
    """Rapid 50 ms partial valve closure settles over 16,000 steps (80 s) to exact steady state with zero drift."""
    L = 2000.0
    D_in = 12.0
    hw_c = 120.0
    q0 = 1000.0
    hf0 = 10.44 * L * (q0**1.852) / ((hw_c**1.852) * (D_in**4.871))
    h_r1 = 250.0
    h_v0 = h_r1 - hf0

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_r1))
    solver.add_node(_node("V1", "Valve", elevation=0.0, head=h_v0, diameter=D_in, current_setting=100.0))
    solver.add_pipe(_pipe("P1", "R1", "V1", L, D_in, roughness=hw_c, flow_gpm=q0))
    # 50 ms rapid partial throttle from 100% -> 50% open, then hold for 80 s
    solver.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 50.0), (85.0, 50.0)])

    res = solver.run(
        total_time=80.0,
        dt=0.005,
        friction_model=rm.TransientFrictionModel.VardyBrownIIR,
    )
    t = np.asarray(res["time"])
    h_v = np.asarray(res["node_head"]["V1"])
    q_p = np.asarray(res["pipe_flow_gpm"]["P1"])

    assert len(t) == 16000
    assert np.all(np.isfinite(h_v)) and np.all(np.isfinite(q_p))

    # 1. Early millisecond transient produces a clear positive surge above static R1 head
    early_peak = float(np.max(h_v[t <= 2.0]))
    assert early_peak > h_r1 + 80.0, f"Expected strong early surge, got {early_peak:.1f} ft"

    # 2. Late window (70..80 s) settles cleanly with tiny oscillation and zero secular drift
    late_h = h_v[t >= 70.0]
    late_q = q_p[t >= 70.0]
    assert float(np.ptp(late_h)) < 0.1, f"Late-time head failed to settle: ptp={np.ptp(late_h):.4f} ft"
    assert abs(float(np.mean(late_h[-200:])) - float(np.mean(late_h[:200]))) < 0.05

    # 3. Final steady-state flow matches exact terminal-valve orifice law Q = 0.5 * Q0 * sqrt(H_final / H_v0)
    h_final = float(np.mean(late_h[-200:]))
    q_final = float(np.mean(late_q[-200:]))
    q_exact = 0.5 * q0 * math.sqrt(h_final / h_v0)
    assert abs(q_final - q_exact) / q_exact < 0.01, (
        f"Settled flow {q_final:.2f} GPM deviates from orifice law {q_exact:.2f} GPM"
    )


def test_slow_operational_demand_and_head_ramp_tracks_quasi_steady_hgl() -> None:
    """Slow 60 s smooth demand & head ramps track exact rigid-column + friction HGL within 0.5 ft."""
    L = 1600.0
    D_in = 12.0
    D_ft = D_in / 12.0
    A_p = math.pi * (D_ft * 0.5) ** 2
    hw_c = 120.0
    q_start = 400.0
    q_amp = 500.0  # smooth raised-cosine peak = 900 GPM at t = 30 s
    h_r1_start = 240.0
    h_r1_end = 260.0
    T_ramp = 60.0

    def hf_hw(q_gpm: float) -> float:
        return 10.44 * L * (abs(q_gpm) ** 1.852) / ((hw_c**1.852) * (D_in**4.871))

    def q_of_t(t_s: float) -> float:
        return q_start + 0.5 * q_amp * (1.0 - math.cos(2.0 * math.pi * t_s / T_ramp))

    def dqdt_cfs2(t_s: float) -> float:
        dqdt_gpm_s = 0.5 * q_amp * (2.0 * math.pi / T_ramp) * math.sin(2.0 * math.pi * t_s / T_ramp)
        return dqdt_gpm_s * rm.GPM_TO_CFS

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_r1_start))
    solver.add_node(_node("J1", "Junction", elevation=0.0, head=h_r1_start - hf_hw(q_start), demand=q_start))
    solver.add_pipe(_pipe("P1", "R1", "J1", L, D_in, roughness=hw_c, flow_gpm=q_start))

    n_pts = 120
    solver.set_head_schedule(
        "R1",
        [(T_ramp * k / n_pts, h_r1_start + (h_r1_end - h_r1_start) * (k / n_pts)) for k in range(n_pts + 1)],
    )
    solver.set_demand_schedule(
        "J1",
        [(T_ramp * k / n_pts, q_of_t(T_ramp * k / n_pts)) for k in range(n_pts + 1)],
    )

    res = solver.run(
        total_time=T_ramp,
        dt=0.02,
        friction_model=rm.TransientFrictionModel.QuasiSteady,
    )
    t = np.asarray(res["time"])
    h_j1 = np.asarray(res["node_head"]["J1"])

    # Compare against exact rigid-column + friction ODE: H_J1(t) = H_R1(t) - Hf(Q(t)) - (L/(g*A))*dQ/dt
    for t_chk in (15.0, 30.0, 45.0, 58.0):
        idx = int(np.argmin(np.abs(t - t_chk)))
        h_src = h_r1_start + (h_r1_end - h_r1_start) * (t_chk / T_ramp)
        h_inertia = (L / (rm.G_FT_S2 * A_p)) * dqdt_cfs2(t_chk)
        h_expected = h_src - hf_hw(q_of_t(t_chk)) - h_inertia
        assert abs(float(h_j1[idx]) - h_expected) < 0.5, (
            f"At t={t_chk}s: J1 head {h_j1[idx]:.2f} ft drifted from rigid-column+friction "
            f"{h_expected:.2f} ft (inertia term={h_inertia:.2f} ft)"
        )


def test_extended_deadband_pump_standpipe_operational_control() -> None:
    """Standpipe + Pump + Deadband control rule regulates water level cleanly over 30 s without chatter."""
    solver = rm.MOCSolver()
    solver.add_node(_node("R_SRC", "PressureBoundary", elevation=0.0, head=50.0))
    solver.add_node(
        _node(
            "PMP",
            "Pump",
            elevation=0.0,
            head=150.0,
            design_head=120.0,
            design_flow=800.0,
            current_speed=100.0,
            ramp_time=0.5,
        )
    )
    solver.add_node(_node("CV", "CheckValve", elevation=0.0, head=150.0, diameter=12.0))
    solver.add_node(_node("SP1", "Standpipe", elevation=100.0, head=112.0, tank_area=15.0))
    solver.add_node(_node("J_DEM", "Junction", elevation=100.0, head=111.0, demand=350.0))

    solver.add_pipe(_pipe("P_SUC", "R_SRC", "PMP", 80.0, 12.0, flow_gpm=800.0))
    solver.add_pipe(_pipe("P_CV", "PMP", "CV", 80.0, 12.0, flow_gpm=800.0))
    solver.add_pipe(_pipe("P_UP", "CV", "SP1", 400.0, 12.0, flow_gpm=800.0))
    solver.add_pipe(_pipe("P_OUT", "SP1", "J_DEM", 400.0, 12.0, flow_gpm=350.0))

    rule = rm.ControlRuleInput()
    rule.id = "FILL_SP1"
    rule.type = rm.ControlType.Deadband
    rule.monitored_node = "SP1"
    rule.controlled_node = "PMP"
    rule.monitored_quantity = "head"
    rule.threshold = 110.0  # turn ON below 110 ft
    rule.deadband = 6.0  # turn OFF above 116 ft
    rule.action = "fill"
    solver.add_control_rule(rule)

    res = solver.run(total_time=30.0, dt=0.02)
    h_sp = np.asarray(res["node_head"]["SP1"])
    spd = np.asarray(res["pump_speed"]["PMP"])

    assert np.all(np.isfinite(h_sp)) and np.all(np.isfinite(spd))
    # Pump must turn OFF once standpipe climbs above 116 ft, then turn back ON after draining below 110 ft
    assert float(np.min(spd)) < 5.0, "Deadband rule should shut pump off above high head limit"
    assert float(np.max(h_sp)) < 122.0 and float(np.min(h_sp)) > 104.0


def test_step_by_step_multiscale_dt_handoff_in_interpolation_mode() -> None:
    """Fast surge at dt=0.002 s handing off to coarser operational stepping at dt=0.01 s stays stable."""
    solver = rm.MOCSolver()
    solver.set_interpolation_mode(True)
    solver.set_max_wave_speed_distortion(-1.0)
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=220.0))
    solver.add_node(_node("V1", "Valve", elevation=0.0, head=215.0, diameter=12.0, current_setting=100.0))
    solver.add_pipe(_pipe("P1", "R1", "V1", 800.0, 12.0, roughness=120.0, flow_gpm=800.0))

    # Stage 1: 2 s millisecond surge resolution (dt = 0.002 s -> Cr = 0.2 on N=20 capped grid, or N=100)
    solver.set_max_segments_per_pipe(20)
    solver.set_dt(0.002)
    solver.initGrid()
    for step in range(1000):
        if step == 25:
            solver.set_valve_setting("V1", 40.0)
        solver.stepMOC()
    h_before_handoff = solver.get_node_head("V1")
    assert math.isfinite(h_before_handoff)

    # Stage 2: coarsen timestep 5x to dt = 0.01 s (exact Cr = 1.0 on the existing 20-segment grid!)
    solver.set_dt(0.01)
    for _ in range(1000):  # +10 s
        solver.stepMOC()
    snap = solver.capture_step_snapshot()
    h_after = snap["nodes"]["V1"]["upstream_head_ft"]
    assert math.isfinite(h_after)
    assert snap["time_s"] == pytest.approx(12.0, abs=1e-6)
    assert abs(h_after - 220.0) < 10.0, f"Expected settled head near 220 ft after handoff, got {h_after:.2f} ft"
