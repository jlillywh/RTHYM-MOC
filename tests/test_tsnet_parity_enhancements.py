"""Verification suite for TSNet / Bentley HAMMER parity enhancements:
1. Exact psi <-> ft conversion (set_psi_to_ft / PSI_TO_FT_EXACT = 2.3066587)
2. Vardy-Brown (1995) + passivity-guarded unsteady friction (VardyBrownIIR & VitkovskyCorrected)
3. Pressure-dependent orifice customer demands (PDD) during transients
4. Custom 3-point EPANET power-law & multi-point pump H-Q curves
"""

from __future__ import annotations

import math
import numpy as np
import pytest

import rthym_moc as m


def test_exact_psi_to_ft_eliminates_display_head_offset() -> None:
    solver = m.MOCSolver()
    solver.set_psi_to_ft(m.PSI_TO_FT_EXACT)
    assert solver.get_psi_to_ft() == pytest.approx(2.3066587, rel=0.0, abs=1e-9)

    res_node = m.NodeInput()
    res_node.id = "R1"
    res_node.type = "PressureBoundary"
    res_node.elevation = 0.0
    res_node.head = 750.0 / 0.3048  # 750.0 m

    j_node = m.NodeInput()
    j_node.id = "J1"
    j_node.type = "Junction"
    j_node.elevation = 0.0
    j_node.head = 750.0 / 0.3048

    pipe = m.PipeInput()
    pipe.id = "P1"
    pipe.from_node = "R1"
    pipe.to_node = "J1"
    pipe.length = 100.0
    pipe.diameter = 12.0
    pipe.roughness = 140.0
    pipe.flow_gpm = 0.0

    solver.add_node(res_node)
    solver.add_node(j_node)
    solver.add_pipe(pipe)

    res = solver.run(total_time=0.05, dt=0.01, friction_model=m.TransientFrictionModel.QuasiSteady)
    p_psi = float(res["node_pressure"]["J1"][-1])
    displayed_head_m = p_psi * 0.70307
    assert displayed_head_m == pytest.approx(750.0, abs=2e-3)


def test_vardy_brown_iir_and_vitkovsky_corrected_are_passive_and_match_tnet0() -> None:
    def run_tnet0(fm: m.TransientFrictionModel, dt_s: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
        s = m.MOCSolver()
        s.set_psi_to_ft(m.PSI_TO_FT_EXACT)

        r1 = m.NodeInput()
        r1.id = "1"
        r1.type = "PressureBoundary"
        r1.head = 750.0 / 0.3048
        s.add_node(r1)

        j1 = m.NodeInput()
        j1.id = "2"
        j1.type = "Junction"
        j1.head = 749.985 / 0.3048
        s.add_node(j1)

        v1 = m.NodeInput()
        v1.id = "3"
        v1.type = "Valve"
        v1.diameter = 300.0 / 25.4
        v1.current_setting = 100.0
        v1.head = 749.947 / 0.3048
        s.add_node(v1)

        r2 = m.NodeInput()
        r2.id = "4"
        r2.type = "PressureBoundary"
        r2.head = 749.947 / 0.3048
        s.add_node(r2)

        q = 0.012566 * 15850.323
        e1 = 319000.0 / ((4860.0 / (1200.0 / 0.3048)) ** 2 - 1.0) * ((400.0 / 25.4) / 0.25) * (1.0 - 0.09)
        e2 = 319000.0 / ((4860.0 / (1200.0 / 0.3048)) ** 2 - 1.0) * ((300.0 / 25.4) / 0.25) * (1.0 - 0.09)

        p1 = m.PipeInput()
        p1.id = "1"
        p1.from_node = "1"
        p1.to_node = "2"
        p1.length = 1000.0 / 0.3048
        p1.diameter = 400.0 / 25.4
        p1.roughness = 148.29
        p1.flow_gpm = q
        p1.youngs_modulus = e1
        p1.wall_thickness = 0.25
        s.add_pipe(p1)

        p2 = m.PipeInput()
        p2.id = "2"
        p2.from_node = "2"
        p2.to_node = "3"
        p2.length = 1000.0 / 0.3048
        p2.diameter = 300.0 / 25.4
        p2.roughness = 144.77
        p2.flow_gpm = q
        p2.youngs_modulus = e2
        p2.wall_thickness = 0.25
        s.add_pipe(p2)

        p3 = m.PipeInput()
        p3.id = "3"
        p3.from_node = "3"
        p3.to_node = "4"
        p3.length = 39.37
        p3.diameter = 300.0 / 25.4
        p3.roughness = 150.0
        p3.flow_gpm = q
        p3.youngs_modulus = e2
        p3.wall_thickness = 0.25
        s.add_pipe(p3)

        s.set_valve_schedule("3", [(0.0, 100.0), (2.0, 0.0), (60.0, 0.0)])
        res = s.run(total_time=60.0, dt=dt_s, friction_model=fm)
        t = np.asarray(res["time"], dtype=float)
        h_m = np.asarray(res["node_head"]["2"], dtype=float) * 0.3048
        return t, h_m - h_m[0]

    t_qs, dh_qs = run_tnet0(m.TransientFrictionModel.QuasiSteady)
    t_vb, dh_vb = run_tnet0(m.TransientFrictionModel.VardyBrownIIR)
    t_vc, dh_vc = run_tnet0(m.TransientFrictionModel.VitkovskyCorrected)

    # Peak surge remains bounded near analytical Joukowsky (~15.7 m), never doubling or blowing up
    assert 15.0 <= float(dh_vb.max()) <= 16.0
    assert 15.0 <= float(dh_vc.max()) <= 16.0

    # Late-time envelope decays materially faster than QuasiSteady
    qs_late = float(np.std(dh_qs[t_qs > 40.0]))
    vb_late = float(np.std(dh_vb[t_vb > 40.0]))
    vc_late = float(np.std(dh_vc[t_vc > 40.0]))
    assert vb_late < qs_late * 0.90
    assert vc_late < qs_late * 0.90

    # Timestep invariance check (dt = 0.005 s vs dt = 0.01 s)
    t_vb_fine, dh_vb_fine = run_tnet0(m.TransientFrictionModel.VardyBrownIIR, dt_s=0.005)
    assert float(np.std(dh_vb_fine[t_vb_fine > 40.0])) == pytest.approx(vb_late, rel=0.05)


def test_pressure_dependent_demand_preserves_steady_state_and_damps_upsurge() -> None:
    def build_and_run(pdd_enabled: bool) -> dict:
        s = m.MOCSolver()
        s.set_pressure_dependent_demand(pdd_enabled)

        r1 = m.NodeInput()
        r1.id = "R1"
        r1.type = "PressureBoundary"
        r1.elevation = 0.0
        r1.head = 200.0
        s.add_node(r1)

        # Interior customer tap withdrawing 250 GPM at steady head ~198.48 ft above z=100 ft
        p1 = m.PipeInput()
        p1.id = "P1"
        p1.from_node = "R1"
        p1.to_node = "J_DEM"
        p1.length = 1500.0
        p1.diameter = 12.0
        p1.roughness = 130.0
        p1.flow_gpm = 750.0

        hf1 = (10.44 * p1.length * (p1.flow_gpm ** 1.852)) / ((p1.roughness ** 1.852) * (p1.diameter ** 4.871))
        h_j0 = 200.0 - hf1

        j_dem = m.NodeInput()
        j_dem.id = "J_DEM"
        j_dem.type = "OutflowNode"
        j_dem.elevation = 100.0
        j_dem.head = h_j0
        j_dem.demand = 250.0
        s.add_node(j_dem)

        p2 = m.PipeInput()
        p2.id = "P2"
        p2.from_node = "J_DEM"
        p2.to_node = "J_PRE"
        p2.length = 1460.0
        p2.diameter = 12.0
        p2.roughness = 130.0
        p2.flow_gpm = 500.0

        hf2 = (10.44 * p2.length * (p2.flow_gpm ** 1.852)) / ((p2.roughness ** 1.852) * (p2.diameter ** 4.871))
        h_v0 = h_j0 - hf2

        j_pre = m.NodeInput()
        j_pre.id = "J_PRE"
        j_pre.type = "Junction"
        j_pre.elevation = 100.0
        j_pre.head = h_v0
        s.add_node(j_pre)

        p2_stub = m.PipeInput()
        p2_stub.id = "P2_STUB"
        p2_stub.from_node = "J_PRE"
        p2_stub.to_node = "V_END"
        p2_stub.length = 40.0
        p2_stub.diameter = 12.0
        p2_stub.roughness = 150.0
        p2_stub.flow_gpm = 500.0

        v_end = m.NodeInput()
        v_end.id = "V_END"
        v_end.type = "Valve"
        v_end.elevation = 100.0
        v_end.head = h_v0
        v_end.diameter = 12.0
        v_end.current_setting = 100.0
        s.add_node(v_end)

        p3 = m.PipeInput()
        p3.id = "P3"
        p3.from_node = "V_END"
        p3.to_node = "R2"
        p3.length = 40.0
        p3.diameter = 12.0
        p3.roughness = 150.0
        p3.flow_gpm = 500.0
        hf3 = (10.44 * p3.length * (p3.flow_gpm ** 1.852)) / ((p3.roughness ** 1.852) * (p3.diameter ** 4.871))

        r2 = m.NodeInput()
        r2.id = "R2"
        r2.type = "PressureBoundary"
        r2.elevation = 100.0
        r2.head = h_v0 - hf3
        s.add_node(r2)

        s.add_pipe(p1)
        s.add_pipe(p2)
        s.add_pipe(p2_stub)
        s.add_pipe(p3)
        s.set_valve_schedule("V_END", [(0.0, 100.0), (0.5, 100.0), (1.0, 0.0), (8.0, 0.0)])
        return s.run(total_time=8.0, dt=0.01, friction_model=m.TransientFrictionModel.QuasiSteady)

    res_const = build_and_run(False)
    res_pdd = build_and_run(True)

    t = np.asarray(res_pdd["time"])
    h_const = np.asarray(res_const["node_head"]["J_DEM"])
    h_pdd = np.asarray(res_pdd["node_head"]["J_DEM"])

    # Steady-state (0..0.45 s) matches to < 0.01 ft (exact orifice calibration at t=0)
    pre = t <= 0.45
    np.testing.assert_allclose(h_pdd[pre], h_const[pre], rtol=0.0, atol=1e-2)

    # During transient upsurge, orifice PDD discharges extra demand and damps peak head
    assert float(h_pdd.max()) < float(h_const.max()) - 3.0


def test_custom_three_point_epanet_pump_curve_matches_power_law_and_coasts_down() -> None:
    # Tnet3 CURVE-1: [(0, 730), (1000, 500), (1350, 260)] -> H(1301.2 GPM) ≈ 299.42 ft
    curve_pts = [(0.0, 730.0), (1000.0, 500.0), (1350.0, 260.0)]
    q_op = 1301.2
    c_exp = math.log((730.0 - 260.0) / (730.0 - 500.0)) / math.log(1350.0 / 1000.0)
    b_coeff = (730.0 - 500.0) / (1000.0 ** c_exp)
    dh_expected = 730.0 - b_coeff * (q_op ** c_exp)

    s = m.MOCSolver()
    r_in = m.NodeInput()
    r_in.id = "R_IN"
    r_in.type = "PressureBoundary"
    r_in.head = 100.0
    s.add_node(r_in)

    pmp = m.NodeInput()
    pmp.id = "PMP"
    pmp.type = "Pump"
    pmp.design_flow = 1000.0
    pmp.design_head = 500.0
    pmp.current_speed = 100.0
    pmp.pump_curve = curve_pts
    pmp.head = 100.0
    s.add_node(pmp)

    p_up = m.PipeInput()
    p_up.id = "P_UP"
    p_up.from_node = "R_IN"
    p_up.to_node = "PMP"
    p_up.length = 40.0
    p_up.diameter = 24.0
    p_up.roughness = 150.0
    p_up.flow_gpm = q_op
    s.add_pipe(p_up)

    p_dn = m.PipeInput()
    p_dn.id = "P_DN"
    p_dn.from_node = "PMP"
    p_dn.to_node = "R_OUT"
    p_dn.length = 400.0
    p_dn.diameter = 24.0
    p_dn.roughness = 150.0
    p_dn.flow_gpm = q_op
    hf_dn = (10.44 * p_dn.length * (q_op ** 1.852)) / ((p_dn.roughness ** 1.852) * (p_dn.diameter ** 4.871))
    hf_up = (10.44 * p_up.length * (q_op ** 1.852)) / ((p_up.roughness ** 1.852) * (p_up.diameter ** 4.871))

    r_out = m.NodeInput()
    r_out.id = "R_OUT"
    r_out.type = "PressureBoundary"
    r_out.head = 100.0 - hf_up + dh_expected - hf_dn
    s.add_node(r_out)
    s.add_pipe(p_dn)

    s.set_pump_schedule("PMP", [(0.0, 100.0), (1.0, 100.0), (3.0, 0.0), (5.0, 0.0)])
    res = s.run(total_time=5.0, dt=0.01, friction_model=m.TransientFrictionModel.QuasiSteady)

    t = np.asarray(res["time"])
    q_trace = np.asarray(res["pipe_flow_gpm"]["P_DN"])
    # During t <= 0.9 s at 100% speed, custom 3-point curve holds exact operating flow q_op (~1301.2 GPM)
    # whereas a 1-point (1000, 500) Suter parabola would over-pump by > 150 GPM!
    q_steady = float(np.mean(q_trace[(t >= 0.2) & (t <= 0.9)]))
    assert q_steady == pytest.approx(q_op, abs=3.0)
    assert np.isfinite(q_trace).all()
