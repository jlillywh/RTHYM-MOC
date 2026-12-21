"""MOC Engine Audit F1 regression tests: default VardyBrownIIR, fixed Vitkovsky sign, deprecated BrunoneIIR."""
from __future__ import annotations

import math
import warnings

import numpy as np
import pytest

import rthym_moc as rm


def _run_e4(
    friction_model: rm.TransientFrictionModel | None,
    dt: float,
    total_time: float = 40.0,
) -> tuple[dict, float, float, float]:
    """Audit e4 case: 4,000 ft, 12 in HW C=120 pipe at 1,000 gpm with instant closure."""
    L = 4000.0
    d_in = 12.0
    d_ft = d_in / 12.0
    area = math.pi * d_ft * d_ft / 4.0
    q_gpm = 1000.0
    v0 = q_gpm * rm.GPM_TO_CFS / area
    hw_c = 120.0
    # Steady friction head loss across 4,000 ft
    hf = 10.44 * L * (q_gpm ** 1.852) / ((hw_c ** 1.852) * (d_in ** 4.871))
    h_up = 500.0
    h_v0 = h_up - hf
    h_dn = h_v0 - 0.5  # small downstream stub drop

    s = rm.MOCSolver()
    if friction_model is not None:
        s.set_friction_model(friction_model)
    s.set_cavitation_model(rm.CavitationModel.LegacyClamp)
    s.set_interpolation_mode(False)

    r1 = rm.NodeInput()
    r1.id = "R1"; r1.type = "PressureBoundary"; r1.elevation = 0.0; r1.head = h_up
    s.add_node(r1)

    v1 = rm.NodeInput()
    v1.id = "V1"; v1.type = "Valve"; v1.elevation = 0.0; v1.head = h_v0
    v1.diameter = d_in; v1.k_open = 0.01; v1.current_setting = 100.0
    s.add_node(v1)

    r2 = rm.NodeInput()
    r2.id = "R2"; r2.type = "PressureBoundary"; r2.elevation = 0.0; r2.head = h_dn
    s.add_node(r2)

    p1 = rm.PipeInput()
    p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "V1"
    p1.length = L; p1.diameter = d_in; p1.roughness = hw_c; p1.flow_gpm = q_gpm
    p1.youngs_modulus = 0.0  # rigid -> 4000 ft/s exact Courant = 1 at dt=0.01 and 0.002
    s.add_pipe(p1)

    p2 = rm.PipeInput()
    p2.id = "P2"; p2.from_node = "V1"; p2.to_node = "R2"
    p2.length = 400.0; p2.diameter = d_in; p2.roughness = hw_c; p2.flow_gpm = q_gpm
    p2.youngs_modulus = 0.0
    s.add_pipe(p2)

    s.set_valve_schedule("V1", [(0.0, 100.0), (0.01, 0.0)])
    res = s.run(total_time=total_time, dt=dt)
    joukowsky_dh = 4000.0 * v0 / rm.G_FT_S2  # ~352 ft
    return res, h_up, h_v0, joukowsky_dh


def test_f1_default_friction_model_is_vardy_brown():
    s = rm.MOCSolver()
    assert s.get_friction_model() == rm.TransientFrictionModel.VardyBrownIIR


def test_f1_brunone_iir_emits_deprecation_warning():
    s = rm.MOCSolver()
    with pytest.warns(DeprecationWarning, match="deprecated"):
        s.set_friction_model(rm.TransientFrictionModel.BrunoneIIR)

    s2 = rm.MOCSolver()
    r1 = rm.NodeInput(); r1.id = "R1"; r1.type = "PressureBoundary"; r1.head = 100.0
    r2 = rm.NodeInput(); r2.id = "R2"; r2.type = "PressureBoundary"; r2.head = 100.0
    p1 = rm.PipeInput(); p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "R2"; p1.length = 400.0; p1.diameter = 12.0
    s2.add_node(r1); s2.add_node(r2); s2.add_pipe(p1)
    with pytest.warns(DeprecationWarning, match="deprecated"):
        s2.run(0.05, 0.01, friction_model=rm.TransientFrictionModel.BrunoneIIR)
    with pytest.warns(DeprecationWarning, match="deprecated"):
        s2.run(0.05, 0.01, -14.0, 0.5, -1.0, None, False, 1, False, rm.TransientFrictionModel.BrunoneIIR)


def test_f1_e4_matrix_joukowsky_damping_and_dt_convergence():
    """Every active friction model satisfies Joukowsky+line-packing (5%), <= Steady at 36-40s, and dt convergence (2%)."""
    res_steady_01, h_up, h_v0, jouk_dh = _run_e4(rm.TransientFrictionModel.Steady, dt=0.01)
    t_s = np.asarray(res_steady_01["time"])
    h_s = np.asarray(res_steady_01["node_head"]["V1"])
    steady_late_amp = float(np.max(np.abs(h_s[(t_s >= 36.0) & (t_s <= 40.0)] - h_up)))
    expected_first_surge = jouk_dh + (h_up - h_v0)  # Joukowsky + full line packing

    models = [
        ("Default", None),
        ("Steady", rm.TransientFrictionModel.Steady),
        ("QuasiSteady", rm.TransientFrictionModel.QuasiSteady),
        ("VardyBrownIIR", rm.TransientFrictionModel.VardyBrownIIR),
        ("Vitkovsky", rm.TransientFrictionModel.Vitkovsky),
        ("VitkovskyCorrected", rm.TransientFrictionModel.VitkovskyCorrected),
    ]

    vit_traces = {}
    for name, fm in models:
        res_01, _, _, _ = _run_e4(fm, dt=0.01)
        res_002, _, _, _ = _run_e4(fm, dt=0.002)

        t1 = np.asarray(res_01["time"])
        h1 = np.asarray(res_01["node_head"]["V1"])
        t2 = np.asarray(res_002["time"])
        h2 = np.asarray(res_002["node_head"]["V1"])

        first_surge_01 = float(np.max(h1[t1 <= 2.5]) - h_v0)
        first_surge_002 = float(np.max(h2[t2 <= 2.5]) - h_v0)
        rel_err_01 = abs(first_surge_01 - expected_first_surge) / expected_first_surge
        rel_err_002 = abs(first_surge_002 - expected_first_surge) / expected_first_surge
        assert rel_err_01 <= 0.05, f"{name} dt=0.01 first surge {first_surge_01:.2f} vs {expected_first_surge:.2f} ({rel_err_01*100:.2f}%)"
        assert rel_err_002 <= 0.05, f"{name} dt=0.002 first surge {first_surge_002:.2f} vs {expected_first_surge:.2f} ({rel_err_002*100:.2f}%)"

        late_01 = float(np.max(np.abs(h1[(t1 >= 36.0) & (t1 <= 40.0)] - h_up)))
        late_002 = float(np.max(np.abs(h2[(t2 >= 36.0) & (t2 <= 40.0)] - h_up)))
        assert late_01 <= steady_late_amp * 1.005, f"{name} dt=0.01 late amp {late_01:.2f} exceeds Steady {steady_late_amp:.2f}"
        assert late_002 <= steady_late_amp * 1.005, f"{name} dt=0.002 late amp {late_002:.2f} exceeds Steady {steady_late_amp:.2f}"

        dt_rel_diff = abs(late_01 - late_002) / max(1.0, late_002)
        assert dt_rel_diff <= 0.02, f"{name} dt convergence failed: dt=0.01 ({late_01:.2f}) vs dt=0.002 ({late_002:.2f}) ({dt_rel_diff*100:.2f}%)"

        if name in ("Vitkovsky", "VitkovskyCorrected"):
            vit_traces[name] = h1

    # Vitkovsky and VitkovskyCorrected now share the exact physical sign & scaling
    np.testing.assert_allclose(vit_traces["Vitkovsky"], vit_traces["VitkovskyCorrected"], rtol=0.0, atol=1e-12)
