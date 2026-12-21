"""MOC Engine Audit F6 & F7 regression tests: default 5% wave-speed distortion warning & every-step extremes."""
from __future__ import annotations

import warnings

import numpy as np
import pytest

import rthym_moc as rm


def test_f6_e2_short_pipe_warns_by_default_at_five_percent():
    """Audit E2: 50 ft pipe at dt=0.01 (4000 -> 5000 ft/s, +25%) emits a default warning naming p1."""
    s = rm.MOCSolver()
    assert s.get_max_wave_speed_distortion() == pytest.approx(0.05)

    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 200.0
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 199.0
    p1 = rm.PipeInput()
    p1.id = "p1"; p1.from_node = "R1"; p1.to_node = "R2"
    p1.length = 50.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 500.0
    s.add_node(r1); s.add_node(r2); s.add_pipe(p1)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = s.run(total_time=0.1, dt=0.01)

    warn_text = s.get_grid_distortion_warning()
    assert "p1" in warn_text, f"Expected pipe 'p1' in distortion_warning, got: {warn_text!r}"
    assert any("p1" in str(w.message) for w in caught), "Expected UserWarning naming p1"
    assert res["pipe_distortion_pct"]["p1"] > 20.0
    assert "p1" in res["pipe_courant_number"]
    assert res["pipe_courant_number"]["p1"] == pytest.approx(1.0, abs=1e-6)


def test_f6_interpolation_mode_short_pipe_also_warns():
    """In interpolation mode, a pipe shorter than a*dt slows a=L/dt and still warns above 5%."""
    s = rm.MOCSolver()
    s.set_interpolation_mode(True)
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 200.0
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 199.0
    p1 = rm.PipeInput()
    p1.id = "short_p"; p1.from_node = "R1"; p1.to_node = "R2"
    p1.length = 20.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 500.0
    s.add_node(r1); s.add_node(r2); s.add_pipe(p1)

    rep = s.get_grid_report(0.01, warn=False)
    assert rep["distortion_limit_exceeded"] is True
    assert "short_p" in rep["distortion_warning"]


def test_f7_every_step_extremes_capture_short_spike_in_sampled_headless_loop():
    """Audit F7: 300 ft pipe at dt=0.001 with instant closure; headless 50-step sampling captures exact peak."""
    def _build() -> rm.MOCSolver:
        s = rm.MOCSolver()
        s.set_max_wave_speed_distortion(-1.0)
        r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 200.0
        v1 = rm.NodeInput()
        v1.id = "V1"; v1.type = "Valve"; v1.elevation = 0.0; v1.head = 199.0
        v1.diameter = 12.0; v1.current_setting = 100.0
        r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 198.5
        p1 = rm.PipeInput()
        p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"
        p1.length = 300.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 1000.0
        p2 = rm.PipeInput()
        p2.id = "P2"; p2.from_node = "V1"; p2.to_node = "R2"
        p2.length = 40.0; p2.diameter = 12.0; p2.roughness = 120.0; p2.flow_gpm = 1000.0
        s.add_node(r1); s.add_node(v1); s.add_node(r2)
        s.add_pipe(p1); s.add_pipe(p2)
        return s

    dt = 0.001
    n_steps = 500

    # 1) Full step-by-step trace
    s_full = _build()
    s_full.set_valve_schedule("V1", [(0.0, 100.0), (0.010, 100.0), (0.011, 0.0)])
    res_full = s_full.run(total_time=n_steps * dt, dt=dt)
    full_max_h = float(np.max(res_full["node_head"]["V1"]))
    full_min_h = float(np.min(res_full["node_head"]["V1"]))
    assert res_full["node_max_head_ft"]["V1"] == pytest.approx(full_max_h, abs=1e-12)
    assert res_full["node_min_head_ft"]["V1"] == pytest.approx(full_min_h, abs=1e-12)
    assert float(np.max(res_full["pipe_max_head_ft"]["P1"])) >= full_max_h - 1e-9

    # 2) Headless 50-step sampled loop (mirrors transientWorker.js 50ms headless cadence)
    s_step = _build()
    s_step.set_dt(dt)
    s_step.initGrid()
    sampled_instant_max = -1e9
    for step in range(n_steps):
        t_cur = step * dt
        if t_cur >= 0.011 - 1e-12:
            s_step.set_valve_setting("V1", 0.0)
        s_step.stepMOC()
        if (step + 1) % 50 == 0:
            snap = s_step.capture_step_snapshot()
            sampled_instant_max = max(sampled_instant_max, snap["nodes"]["V1"]["upstream_head_ft"])

    final_snap = s_step.capture_step_snapshot()["nodes"]["V1"]
    # Running C++ envelope equals full-trace max & min EXACTLY even when only sampled every 50 steps!
    assert final_snap["max_head_ft"] == pytest.approx(full_max_h, abs=1e-12)
    assert final_snap["min_head_ft"] == pytest.approx(full_min_h, abs=1e-12)
    assert final_snap["max_head_ft"] > sampled_instant_max, (
        "Sanity check: 50-step instant sampling missed a peak that C++ running envelope captured"
    )
