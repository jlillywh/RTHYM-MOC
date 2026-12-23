"""Spatial/temporal h-convergence and Courant-number interpolation studies (Milestone 2).

Verifies:
1. Grid-refinement (h-convergence) study at exact Cr = 1.0 over N = 10, 20, 40, 80
   against a fine N = 320 reference on a smooth gradual-closure transient with
   friction: monotonic L2 and Linf error reduction and measured convergence order >= 0.9.
2. Courant-number sweep Cr in {0.3, 0.5, 0.75, 0.9, 1.0} in interpolation_mode=True:
   exact zero wave-speed distortion, von Neumann stability (no spurious amplification),
   and monotonic accuracy improvement as Cr -> 1.0.
3. Multi-pipe incommensurate-length network comparing interpolation_mode=True
   (zero wave-speed distortion, exact arrival timing) vs wave-speed adjustment
   against a fine-grid reference.
"""

from __future__ import annotations

import math

import numpy as np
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
    flow_gpm: float = 1000.0,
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


def _run_gradual_closure(num_segments: int) -> tuple[np.ndarray, np.ndarray]:
    """Run smooth gradual closure on L=2000 ft pipe at exact Cr=1.0 with N segments."""
    L_ft = 2000.0
    a_fps = 4000.0
    D_in = 12.0
    hw_c = 120.0
    q0_gpm = 1200.0
    H_res = 250.0
    t_c = 2.0
    total_time = 4.0
    dt = (L_ft / num_segments) / a_fps
    hf = 10.44 * L_ft * (q0_gpm**1.852) / ((hw_c**1.852) * (D_in**4.871))

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "Tank", elevation=0.0, head=H_res))
    v1 = _node("V1", "Valve", elevation=0.0, head=H_res - hf, diameter=D_in, current_setting=100.0)
    v1.valve_curve = rm.ValveCurve.PowerLaw
    v1.valve_curve_exponent = 1.5
    solver.add_node(v1)
    solver.add_pipe(_pipe("P1", "R1", "V1", L_ft, D_in, roughness=hw_c, flow_gpm=q0_gpm))
    solver.set_valve_schedule("V1", [(0.0, 100.0), (t_c, 0.0)])

    res = solver.run(
        total_time=total_time,
        dt=dt,
        friction_model=rm.TransientFrictionModel.QuasiSteady,
    )
    assert res["pipe_num_segments"]["P1"] == num_segments
    assert res["pipe_courant_number"]["P1"] == pytest.approx(1.0, abs=1e-9)
    return np.asarray(res["time"]), np.asarray(res["node_head"]["V1"])


def test_h_refinement_monotonic_convergence_and_order() -> None:
    """Grid refinement N=10,20,40,80 converges monotonically to N=320 with order >= 0.9."""
    t_ref, h_ref = _run_gradual_closure(320)

    grids = [10, 20, 40, 80]
    l2_errors: list[float] = []
    linf_errors: list[float] = []
    peak_errors: list[float] = []

    for n_seg in grids:
        t_n, h_n = _run_gradual_closure(n_seg)
        # Every coarse timestamp aligns exactly with a stride of the N=320 fine grid
        stride = 320 // n_seg
        h_ref_sub = h_ref[stride - 1 :: stride]
        assert len(h_ref_sub) == len(h_n), f"Timestamp alignment mismatch for N={n_seg}"
        assert np.max(np.abs(t_ref[stride - 1 :: stride] - t_n)) < 1e-12

        diff = h_n - h_ref_sub
        l2_errors.append(float(np.sqrt(np.mean(diff * diff))))
        linf_errors.append(float(np.max(np.abs(diff))))
        peak_errors.append(abs(float(np.max(h_n)) - float(np.max(h_ref))))

    # 1. Strictly monotonic reduction in L2 and Linf errors
    for i in range(len(grids) - 1):
        assert l2_errors[i + 1] < l2_errors[i], (
            f"L2 error not decreasing from N={grids[i]} ({l2_errors[i]:.4f}) "
            f"to N={grids[i+1]} ({l2_errors[i+1]:.4f})"
        )
        assert linf_errors[i + 1] < linf_errors[i], (
            f"Linf error not decreasing from N={grids[i]} ({linf_errors[i]:.4f}) "
            f"to N={grids[i+1]} ({linf_errors[i+1]:.4f})"
        )

    # 2. Observed convergence order p = log2(E_N / E_2N) >= 0.9 across each doubling
    orders = [math.log2(l2_errors[i] / l2_errors[i + 1]) for i in range(len(grids) - 1)]
    for i, order in enumerate(orders):
        assert order >= 0.9, (
            f"Convergence order from N={grids[i]} to {grids[i+1]} too low: "
            f"p={order:.3f} (L2: {l2_errors[i]:.4f} -> {l2_errors[i+1]:.4f})"
        )

    # 3. Finest tested grid (N=80) matches N=320 tightly (< 0.5% relative L2 and peak error)
    peak_ref = float(np.max(h_ref))
    assert l2_errors[-1] / peak_ref < 0.005, (
        f"N=80 relative L2 error {l2_errors[-1]/peak_ref:.4%} >= 0.5%"
    )
    assert peak_errors[-1] / peak_ref < 0.005, (
        f"N=80 peak relative error too large: {peak_errors[-1]:.4f} ft"
    )


def test_courant_number_sweep_interpolation_damping_and_monotonicity() -> None:
    """In interpolation_mode=True, Cr in {0.3,0.5,0.75,0.9,1.0} has zero distortion, is non-amplifying,
    and converges monotonically toward exact Cr=1.0."""
    L_ft = 2000.0
    a_fps = 4000.0
    n_cap = 20  # dx = 100 ft -> exact Cr=1.0 at dt = 0.025 s
    dx = L_ft / n_cap
    h0 = 200.0
    dh_amp = 25.0
    t_pulse = 0.40  # smooth raised-cosine pulse over 0.4 s
    total_time = 2.0

    def run_for_cr(cr_target: float) -> tuple[np.ndarray, np.ndarray, dict]:
        dt = cr_target * dx / a_fps
        solver = rm.MOCSolver()
        solver.set_interpolation_mode(True)
        solver.set_max_segments_per_pipe(n_cap)
        solver.add_node(_node("R1", "PressureBoundary", head=h0))
        solver.add_node(_node("DEAD", "Junction", head=h0, demand=0.0))
        solver.add_pipe(_pipe("P1", "R1", "DEAD", L_ft, 12.0, roughness=10000.0, flow_gpm=0.0))

        # Smooth raised-cosine pulse sampled densely so schedule resolution is independent of dt
        n_sched = 80
        sched = [
            (
                t_pulse * k / n_sched,
                h0 + 0.5 * dh_amp * (1.0 - math.cos(2.0 * math.pi * k / n_sched)),
            )
            for k in range(n_sched + 1)
        ]
        sched.append((total_time + 1.0, h0))
        solver.set_head_schedule("R1", sched)

        res = solver.run(
            total_time=total_time,
            dt=dt,
            friction_model=rm.TransientFrictionModel.Steady,
        )
        return np.asarray(res["time"]), np.asarray(res["node_head"]["DEAD"]), res

    t_exact, h_exact, res_exact = run_for_cr(1.0)
    assert res_exact["pipe_courant_number"]["P1"] == pytest.approx(1.0, abs=1e-9)
    assert res_exact["pipe_distortion_pct"]["P1"] == pytest.approx(0.0, abs=1e-9)
    peak_exact = float(np.max(h_exact))

    crs = [0.3, 0.5, 0.75, 0.9]
    rms_vs_exact: list[float] = []
    peaks: list[float] = []
    for cr in crs:
        t_c, h_c, res_c = run_for_cr(cr)
        assert res_c["pipe_num_segments"]["P1"] == n_cap
        assert res_c["pipe_courant_number"]["P1"] == pytest.approx(cr, abs=1e-6)
        assert res_c["pipe_distortion_pct"]["P1"] == pytest.approx(0.0, abs=1e-9)

        # Interpolate fine/arbitrary time trace onto exact timestamps to measure trace RMS error
        h_interp = np.interp(t_exact, t_c, h_c)
        rms = float(np.sqrt(np.mean((h_interp - h_exact) ** 2)))
        rms_vs_exact.append(rms)
        peaks.append(float(np.max(h_c)))

        # Von Neumann stability: linear interpolation is purely dissipative (no overshoot)
        assert peaks[-1] <= peak_exact + 0.05, (
            f"Cr={cr}: interpolation peak {peaks[-1]:.3f} ft amplified above Cr=1.0 ({peak_exact:.3f} ft)"
        )

    # Error decreases monotonically as Cr approaches 1.0
    for i in range(len(crs) - 1):
        assert rms_vs_exact[i + 1] < rms_vs_exact[i], (
            f"Expected RMS error to decrease as Cr increases: "
            f"Cr={crs[i]} ({rms_vs_exact[i]:.4f}) -> Cr={crs[i+1]} ({rms_vs_exact[i+1]:.4f})"
        )
    # At Cr=0.9, RMS over 4 pipe traverses stays under 8% of the doubled pulse height (2 * dh_amp)
    assert rms_vs_exact[-1] / (2.0 * dh_amp) < 0.08, (
        f"Cr=0.9 relative RMS error unexpectedly high: {rms_vs_exact[-1]/(2.0*dh_amp):.3%}"
    )


def test_incommensurate_series_pipes_interpolation_preserves_arrival_time() -> None:
    """On incommensurate pipe lengths, interpolation_mode=True eliminates wave-speed timing shift."""
    # P1 = 1000 ft (exact 10 segs at dt=0.025), P2 = 1140 ft (11.4 segs -> 11 segs in rigid mode -> +3.6% a)
    L1, L2 = 1000.0, 1140.0
    a = 4000.0
    h0 = 200.0
    dh = 20.0
    t_arrival_exact = (L1 + L2) / a  # 0.535 s

    def run_series(dt: float, interp: bool) -> tuple[np.ndarray, np.ndarray, dict]:
        solver = rm.MOCSolver()
        solver.set_interpolation_mode(interp)
        solver.set_max_wave_speed_distortion(-1.0)
        solver.add_node(_node("R1", "PressureBoundary", head=h0))
        solver.add_node(_node("J1", "Junction", head=h0, demand=0.0))
        solver.add_node(_node("DEAD", "Junction", head=h0, demand=0.0))
        solver.add_pipe(_pipe("P1", "R1", "J1", L1, 12.0, roughness=10000.0, flow_gpm=0.0))
        solver.add_pipe(_pipe("P2", "J1", "DEAD", L2, 12.0, roughness=10000.0, flow_gpm=0.0))
        # Smooth ramp over 0.15 s so arrival midpoint is cleanly measurable
        solver.set_head_schedule("R1", [(0.0, h0), (0.15, h0 + dh), (2.0, h0 + dh)])
        res = solver.run(
            total_time=1.2,
            dt=dt,
            friction_model=rm.TransientFrictionModel.Steady,
        )
        return np.asarray(res["time"]), np.asarray(res["node_head"]["DEAD"]), res

    # Measure actual wave transit time: half-rise at DEAD minus half-rise at R1
    def transit_time(res: dict) -> float:
        t = np.asarray(res["time"])
        h_r1 = np.asarray(res["node_head"]["R1"])
        h_dead = np.asarray(res["node_head"]["DEAD"])

        def crossing(h: np.ndarray, target: float) -> float:
            idx = int(np.where(h >= target)[0][0])
            frac = (target - h[idx - 1]) / (h[idx] - h[idx - 1])
            return float(t[idx - 1] + frac * (t[idx] - t[idx - 1]))

        t50_r1 = crossing(h_r1, h0 + 0.5 * dh)
        t50_dead = crossing(h_dead, h0 + dh)  # 50% of doubled 2*dh step at dead end
        return t50_dead - t50_r1

    _, _, res_fine = run_series(dt=0.001, interp=False)
    _, _, res_interp = run_series(dt=0.025, interp=True)
    _, _, res_adj = run_series(dt=0.025, interp=False)

    dt_fine = transit_time(res_fine)
    dt_interp = transit_time(res_interp)
    dt_adj = transit_time(res_adj)

    # Fine-grid transit matches exact (L1 + L2) / a = 0.535 s
    assert dt_fine == pytest.approx(t_arrival_exact, abs=0.003)
    # Interpolation mode has 0% wave-speed distortion vs >3% for adjusted mode
    assert res_interp["pipe_distortion_pct"]["P2"] == pytest.approx(0.0, abs=1e-9)
    assert res_adj["pipe_distortion_pct"]["P2"] > 3.0
    # Interpolation mode preserves exact transit time much more accurately than distorted wave-speed mode
    err_interp = abs(dt_interp - t_arrival_exact)
    err_adj = abs(dt_adj - t_arrival_exact)
    assert err_interp < 0.003, f"Interpolation transit error too large: {err_interp:.4f}s"
    assert err_interp < 0.3 * err_adj, (
        f"Expected interpolation transit error ({err_interp:.4f}s) << "
        f"wave-speed-adjusted error ({err_adj:.4f}s)"
    )
