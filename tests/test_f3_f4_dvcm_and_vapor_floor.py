"""MOC Engine Audit F3 & F4 regression tests: true volume-tracking DVCM & level-pipe interior vapor floor."""
from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _independent_python_dvcm(
    L: float,
    D_in: float,
    a: float,
    f: float,
    H_res: float,
    Q0_gpm: float,
    dt: float,
    total_time: float,
    p_vapor_psi: float = -14.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Independent 30-line Wylie & Streeter reservoir-pipe-valve DVCM reference (steady friction)."""
    g = rm.G_FT_S2
    D = D_in / 12.0
    A = math.pi * D * D / 4.0
    N = round(L / (a * dt))
    dx = L / N
    B = a / g
    R = f * dx / (2.0 * g * D)
    H_vap = p_vapor_psi * rm.PSI_TO_FT

    V0 = Q0_gpm * rm.GPM_TO_CFS / A
    Hf = f * (L / D) * V0 * V0 / (2.0 * g)
    H = np.linspace(H_res, H_res - Hf, N + 1)
    V = np.full(N + 1, V0)
    V_cav = 0.0

    steps = int(round(total_time / dt))
    t_arr = np.zeros(steps)
    h_val = np.zeros(steps)
    v_cav_arr = np.zeros(steps)

    for k in range(steps):
        Hn = np.empty(N + 1)
        Vn = np.empty(N + 1)
        # Interior points (liquid-full; test case cavitates at valve face)
        Cp = H[:-2] + B * V[:-2] - R * V[:-2] * np.abs(V[:-2])
        Cm = H[2:] - B * V[2:] + R * V[2:] * np.abs(V[2:])
        Hn[1:-1] = 0.5 * (Cp + Cm)
        Vn[1:-1] = (Cp - Cm) / (2.0 * B)
        # Upstream reservoir
        Cm0 = H[1] - B * V[1] + R * V[1] * np.abs(V[1])
        Hn[0] = H_res
        Vn[0] = (H_res - Cm0) / B
        # Closed terminal valve with true DVCM volume integration
        CpN = H[N - 1] + B * V[N - 1] - R * V[N - 1] * np.abs(V[N - 1])
        if V_cav <= 0.0 and CpN >= H_vap:
            Hn[N] = CpN
            Vn[N] = 0.0
        else:
            q_in = A * (CpN - H_vap) / B
            V_new = V_cav + dt * (0.0 - q_in)
            if V_new > 0.0:
                V_cav = V_new
                Hn[N] = H_vap
                Vn[N] = q_in / A
            else:
                V_cav = 0.0
                Hn[N] = max(H_vap, CpN)
                Vn[N] = 0.0
        H, V = Hn, Vn
        t_arr[k] = (k + 1) * dt
        h_val[k] = H[N]
        v_cav_arr[k] = V_cav
    return t_arr, h_val, v_cav_arr


def test_f3_dvcm_matches_independent_python_dvcm_and_differs_from_legacy_clamp():
    """Audit F3: cavity duration, collapse time, and collapse spike match independent Python DVCM within 2%,
    cavity volume returns to exact 0 at collapse, and DVCM differs from LegacyClamp."""
    L = 1000.0
    D_in = 12.0
    D = D_in / 12.0
    A = math.pi * D * D / 4.0
    a = 4000.0
    hw_c = 130.0
    Q0 = 2000.0
    dt = 0.001
    total_time = 2.0
    H_res = 200.0

    V0 = Q0 * rm.GPM_TO_CFS / A
    Hf = 10.44 * L * (Q0 ** 1.852) / ((hw_c ** 1.852) * (D_in ** 4.871))
    f_eq = (Hf * D * 2.0 * rm.G_FT_S2) / (L * V0 * V0)

    def _run_cpp(cav_model):
        s = rm.MOCSolver()
        s.set_friction_model(rm.TransientFrictionModel.Steady)
        s.set_cavitation_model(cav_model)
        r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = H_res
        v1 = rm.NodeInput(); v1.id = "V1"; v1.type = "Valve"; v1.head = H_res - Hf
        v1.diameter = D_in; v1.current_setting = 0.0  # instant closure at t = 0
        p1 = rm.PipeInput(); p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"
        p1.length = L; p1.diameter = D_in; p1.roughness = hw_c; p1.flow_gpm = Q0
        s.add_node(r1); s.add_node(v1); s.add_pipe(p1)
        return s.run(total_time=total_time, dt=dt, p_vapor_psi=-14.0)

    res_dvcm = _run_cpp(rm.CavitationModel.DVCM)
    res_clamp = _run_cpp(rm.CavitationModel.LegacyClamp)

    t_ref, h_ref, vc_ref = _independent_python_dvcm(L, D_in, a, f_eq, H_res, Q0, dt, total_time)
    t_cpp = np.asarray(res_dvcm["time"])
    h_cpp = np.asarray(res_dvcm["node_head"]["V1"])
    vc_cpp = np.asarray(res_dvcm["node_cavity_volume"]["V1"])
    h_clamp = np.asarray(res_clamp["node_head"]["V1"])

    # Locate first cavity opening and collapse in both traces
    ref_open = np.where(vc_ref > 0.0)[0]
    cpp_open = np.where(vc_cpp > 0.0)[0]
    assert len(ref_open) > 50 and len(cpp_open) > 50, "Expected sustained first vapor cavity"

    ref_t_start, ref_t_end = t_ref[ref_open[0]], t_ref[ref_open[-1]]
    # Isolate first contiguous cavity
    ref_breaks = np.where(np.diff(ref_open) > 1)[0]
    cpp_breaks = np.where(np.diff(cpp_open) > 1)[0]
    ref_first_end_idx = ref_open[ref_breaks[0]] if len(ref_breaks) > 0 else ref_open[-1]
    cpp_first_end_idx = cpp_open[cpp_breaks[0]] if len(cpp_breaks) > 0 else cpp_open[-1]

    ref_dur = t_ref[ref_first_end_idx] - t_ref[ref_open[0]]
    cpp_dur = t_cpp[cpp_first_end_idx] - t_cpp[cpp_open[0]]
    assert abs(cpp_dur - ref_dur) / ref_dur <= 0.02, f"Cavity duration mismatch: cpp={cpp_dur:.4f}s vs ref={ref_dur:.4f}s"

    # Cavity volume must return to exact 0.0 at collapse
    assert vc_cpp[cpp_first_end_idx + 1] == 0.0, f"Expected exact 0 volume at collapse, got {vc_cpp[cpp_first_end_idx + 1]}"

    # Collapse spike time and magnitude within 2%
    ref_win = (t_ref >= t_ref[ref_first_end_idx]) & (t_ref <= t_ref[ref_first_end_idx] + 0.15)
    cpp_win = (t_cpp >= t_cpp[cpp_first_end_idx]) & (t_cpp <= t_cpp[cpp_first_end_idx] + 0.15)
    ref_spike_h = float(np.max(h_ref[ref_win]))
    cpp_spike_h = float(np.max(h_cpp[cpp_win]))
    ref_spike_t = float(t_ref[ref_win][np.argmax(h_ref[ref_win])])
    cpp_spike_t = float(t_cpp[cpp_win][np.argmax(h_cpp[cpp_win])])

    assert abs(cpp_spike_h - ref_spike_h) / ref_spike_h <= 0.02, (
        f"Collapse spike head mismatch: cpp={cpp_spike_h:.2f} ft vs ref={ref_spike_h:.2f} ft"
    )
    assert abs(cpp_spike_t - ref_spike_t) / ref_spike_t <= 0.02, (
        f"Collapse spike time mismatch: cpp={cpp_spike_t:.4f} s vs ref={ref_spike_t:.4f} s"
    )

    # DVCM and LegacyClamp traces must genuinely differ (volume-tracking collapse vs clamp)
    max_diff = float(np.max(np.abs(h_cpp - h_clamp)))
    assert max_diff > 50.0, f"Expected DVCM and LegacyClamp to differ significantly, max_diff={max_diff:.2f} ft"


def test_f4_level_pipe_interior_vapor_floor_matches_slight_slope():
    """Audit F4 (case E5): level 4,000 ft 12 in pipe at 2,500 gpm never goes below p_vapor
    at interior points, and matches a 0.01 ft sloped pipe within 0.5 psi."""
    def _run_e5(z_dn: float):
        s = rm.MOCSolver()
        s.set_cavitation_model(rm.CavitationModel.LegacyClamp)
        r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.elevation = 0.0; r1.head = 200.0
        v1 = rm.NodeInput(); v1.id = "V1"; v1.type = "Valve"; v1.elevation = z_dn; v1.head = 150.0
        v1.diameter = 12.0; v1.current_setting = 100.0
        r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.elevation = z_dn; r2.head = 148.0
        p1 = rm.PipeInput(); p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"
        p1.length = 4000.0; p1.diameter = 12.0; p1.roughness = 120.0; p1.flow_gpm = 2500.0
        p2 = rm.PipeInput(); p2.id = "P2"; p2.from_node = "V1"; p2.to_node = "R2"
        p2.length = 400.0; p2.diameter = 12.0; p2.roughness = 120.0; p2.flow_gpm = 2500.0
        s.add_node(r1); s.add_node(v1); s.add_node(r2)
        s.add_pipe(p1); s.add_pipe(p2)
        s.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])
        return s.run(total_time=6.0, dt=0.01, p_vapor_psi=-14.0, record_pipe_profiles=True)

    res_level = _run_e5(0.0)
    res_slope = _run_e5(-0.01)

    p_level = np.asarray(res_level["pipe_profile_pressure"]["P1"])
    p_slope = np.asarray(res_slope["pipe_profile_pressure"]["P1"])

    min_p_level = float(np.min(p_level))
    assert min_p_level >= -14.0 - 1e-6, f"Level pipe interior went below vapor pressure: {min_p_level:.3f} psi"

    max_diff = float(np.max(np.abs(p_level - p_slope)))
    assert max_diff <= 0.5, f"Level pipe vs 0.01 ft slope differed by {max_diff:.3f} psi (> 0.5 psi)"
