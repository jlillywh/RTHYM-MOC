"""Deterministic seeded property-based, fuzz, and invariant test suite (Item 11).

Exercises randomized valid topologies, device combinations, friction formulas,
cavitation modes, interpolation modes, and adversarial parameter extremes using
explicit deterministic seeds (zero external dependencies), asserting core
physical and API invariants:
  - Finiteness (zero NaN/Inf across all outputs)
  - Non-negative cavity volumes and monotonic collapse counts
  - Valve positions strictly bounded in [0, 1]
  - Exact agreement between running extremes and full time-series extrema
  - Exact pressure-head conversion P = (H - z) / psi_to_ft
  - Bit-identical deterministic repeatability (fresh solver and after clear())
  - US vs SI unit-conversion invariance across randomized models
"""

from __future__ import annotations

import math
import random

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
    friction_formula: rm.FrictionFormula = rm.FrictionFormula.HazenWilliams,
    flow_gpm: float = 0.0,
    youngs_modulus: float = 0.0,
    wall_thickness: float = 0.35,
    elevation_profile: list[tuple[float, float]] | None = None,
) -> rm.PipeInput:
    p = rm.PipeInput()
    p.id = pipe_id
    p.from_node = from_node
    p.to_node = to_node
    p.length = length_ft
    p.diameter = diameter_in
    p.roughness = roughness
    p.friction_formula = friction_formula
    p.flow_gpm = flow_gpm
    p.youngs_modulus = youngs_modulus
    p.wall_thickness = wall_thickness
    if elevation_profile is not None:
        p.elevation_profile = elevation_profile
    return p


def _pick_friction_params(rng: random.Random) -> tuple[rm.FrictionFormula, float]:
    choice = rng.choice([0, 1, 2])
    if choice == 0:
        return rm.FrictionFormula.HazenWilliams, rng.uniform(80.0, 150.0)
    if choice == 1:
        return rm.FrictionFormula.DarcyWeisbach, rng.uniform(0.05, 5.0)
    return rm.FrictionFormula.ChezyManning, rng.uniform(0.009, 0.016)


def _assert_all_invariants(
    res: dict,
    elevations: dict[str, float],
    *,
    psi_to_ft: float = rm.PSI_TO_FT,
    context: str = "",
) -> None:
    t = np.asarray(res["time"])
    assert len(t) > 0, f"{context}: empty time vector"
    assert np.all(np.isfinite(t)) and np.all(np.diff(t) > 0.0), f"{context}: non-monotonic time"

    for nid, h_arr_raw in res["node_head"].items():
        h_arr = np.asarray(h_arr_raw)
        p_arr = np.asarray(res["node_pressure"][nid])
        vc_arr = np.asarray(res["node_cavity_volume"][nid])
        cc_arr = np.asarray(res["node_cavity_collapse_count"][nid])
        vp_arr = np.asarray(res["valve_position"][nid])

        assert np.all(np.isfinite(h_arr)), f"{context}: non-finite head on {nid}"
        assert np.all(np.isfinite(p_arr)), f"{context}: non-finite pressure on {nid}"
        assert np.all(np.isfinite(vc_arr)), f"{context}: non-finite cavity volume on {nid}"
        assert float(np.min(vc_arr)) >= -1e-12, f"{context}: negative cavity volume on {nid}: {np.min(vc_arr)}"
        assert np.all(np.diff(cc_arr) >= 0), f"{context}: non-monotonic collapse count on {nid}"
        assert float(np.min(vp_arr)) >= -1e-9 and float(np.max(vp_arr)) <= 1.0 + 1e-9, (
            f"{context}: valve_position out of [0,1] on {nid}: [{np.min(vp_arr)}, {np.max(vp_arr)}]"
        )

        # Exact running extremes match full trace extrema
        assert res["node_min_head_ft"][nid] == pytest.approx(float(np.min(h_arr)), abs=1e-9)
        assert res["node_max_head_ft"][nid] == pytest.approx(float(np.max(h_arr)), abs=1e-9)

        # Exact head-pressure relationship
        if nid in elevations:
            expected_p = (h_arr - elevations[nid]) / psi_to_ft
            np.testing.assert_allclose(p_arr, expected_p, rtol=0.0, atol=1e-7)

    for pid, q_arr_raw in res["pipe_flow_gpm"].items():
        q_arr = np.asarray(q_arr_raw)
        assert np.all(np.isfinite(q_arr)), f"{context}: non-finite flow on {pid}"


@pytest.mark.parametrize("seed", list(range(50)))
def test_seeded_randomized_topology_and_device_fuzz(seed: int) -> None:
    """50 deterministic randomized topologies/devices/modes satisfy all physical and API invariants."""
    rng = random.Random(202600 + seed)
    archetype = seed % 5
    dt = rng.choice([0.005, 0.01])
    total_time = 0.6 if dt == 0.005 else 1.0
    fm = rng.choice(
        [
            rm.TransientFrictionModel.Steady,
            rm.TransientFrictionModel.QuasiSteady,
            rm.TransientFrictionModel.VardyBrownIIR,
            rm.TransientFrictionModel.Vitkovsky,
        ]
    )
    cav = rng.choice([rm.CavitationModel.LegacyClamp, rm.CavitationModel.DVCM])
    interp = rng.choice([False, True])
    formula, rough = _pick_friction_params(rng)
    e_mod = rng.choice([0.0, 29_000_000.0, 400_000.0])

    solver = rm.MOCSolver()
    solver.set_max_wave_speed_distortion(-1.0)
    solver.set_interpolation_mode(interp)
    solver.set_friction_model(fm)
    solver.set_cavitation_model(cav)

    elevs: dict[str, float] = {}
    d_in = rng.uniform(6.0, 24.0)
    q0 = rng.uniform(100.0, 1500.0)
    h_up = rng.uniform(160.0, 320.0)
    h_dn = h_up - rng.uniform(5.0, 40.0)

    if archetype == 0:
        # Series pipe with randomized inline device
        dev_type = rng.choice(["Valve", "CheckValve", "PRV", "PSV", "PBV", "Pump", "Turbine"])
        elevs = {"R1": 0.0, "DEV": 0.0, "R2": 0.0}
        solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_up))
        solver.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=h_dn))
        dev_kw: dict[str, object] = {"elevation": 0.0, "head": 0.5 * (h_up + h_dn), "diameter": d_in}
        if dev_type == "Valve":
            dev_kw["valve_curve"] = rng.choice(
                [rm.ValveCurve.Linear, rm.ValveCurve.Gate, rm.ValveCurve.Butterfly, rm.ValveCurve.Globe]
            )
            dev_kw["current_setting"] = 100.0
        elif dev_type == "CheckValve":
            dev_kw["check_valve_type"] = rng.choice(
                [rm.CheckValveType.Ideal, rm.CheckValveType.Nozzle, rm.CheckValveType.DualPlate, rm.CheckValveType.Swing]
            )
        elif dev_type == "PRV":
            dev_kw["head"] = h_dn + 10.0
        elif dev_type == "PSV":
            dev_kw["head"] = h_up - 15.0
        elif dev_type == "PBV":
            dev_kw["head"] = 15.0
        elif dev_type == "Pump":
            dev_kw.update({"design_head": 80.0, "design_flow": max(200.0, q0), "inertia_wr2": rng.uniform(0.0, 30.0)})
        elif dev_type == "Turbine":
            dev_kw.update({"design_head": 50.0, "design_flow": max(200.0, q0), "inertia_wr2": rng.uniform(0.0, 20.0)})
        solver.add_node(_node("DEV", dev_type, **dev_kw))
        solver.add_pipe(_pipe("P1", "R1", "DEV", rng.uniform(200.0, 1200.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        solver.add_pipe(_pipe("P2", "DEV", "R2", rng.uniform(200.0, 1200.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        if dev_type == "Valve":
            solver.set_valve_schedule("DEV", [(0.0, 100.0), (0.05, 100.0), (0.25, rng.uniform(0.0, 30.0))])
        elif dev_type == "Pump":
            solver.set_pump_schedule("DEV", [(0.0, 100.0), (0.10, 100.0), (0.20, 0.0)])
        else:
            solver.set_head_schedule("R1", [(0.0, h_up), (0.10, h_up - 60.0), (0.40, h_up + 40.0)])

    elif archetype == 1:
        # Branched Y-network with demand step & head perturbation
        elevs = {"R1": 10.0, "J1": 15.0, "R2": 10.0, "R3": 20.0}
        solver.add_node(_node("R1", "PressureBoundary", elevation=10.0, head=h_up))
        solver.add_node(_node("J1", rng.choice(["Junction", "OutflowNode"]), elevation=15.0, head=h_up - 10.0, demand=rng.uniform(0.0, 300.0)))
        solver.add_node(_node("R2", "PressureBoundary", elevation=10.0, head=h_dn))
        solver.add_node(_node("R3", "PressureBoundary", elevation=20.0, head=h_dn - 5.0))
        solver.add_pipe(_pipe("P1", "R1", "J1", rng.uniform(300.0, 1000.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        solver.add_pipe(_pipe("P2", "J1", "R2", rng.uniform(300.0, 1000.0), rng.uniform(6.0, d_in), roughness=rough, friction_formula=formula, flow_gpm=0.5 * q0, youngs_modulus=e_mod))
        solver.add_pipe(_pipe("P3", "J1", "R3", rng.uniform(300.0, 1000.0), rng.uniform(6.0, d_in), roughness=rough, friction_formula=formula, flow_gpm=0.3 * q0, youngs_modulus=e_mod))
        solver.set_demand_schedule("J1", [(0.0, 100.0), (0.15, rng.uniform(200.0, 600.0)), (0.45, 50.0)])

    elif archetype == 2:
        # Looped 4-node network with optional viscoelastic pipe wall
        elevs = {"R1": 0.0, "J1": 5.0, "J2": 10.0, "R2": 0.0}
        solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_up))
        solver.add_node(_node("J1", "Junction", elevation=5.0, head=h_up - 8.0, demand=rng.uniform(0.0, 150.0)))
        solver.add_node(_node("J2", "Junction", elevation=10.0, head=h_dn + 8.0, demand=rng.uniform(0.0, 150.0)))
        solver.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=h_dn))
        p_a = _pipe("PA", "R1", "J1", rng.uniform(300.0, 800.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod)
        p_b = _pipe("PB", "J1", "J2", rng.uniform(300.0, 900.0), d_in * 0.8, roughness=rough, friction_formula=formula, flow_gpm=0.5 * q0, youngs_modulus=e_mod)
        p_c = _pipe("PC", "J1", "J2", rng.uniform(400.0, 1000.0), d_in * 0.7, roughness=rough, friction_formula=formula, flow_gpm=0.5 * q0, youngs_modulus=e_mod)
        p_d = _pipe("PD", "J2", "R2", rng.uniform(300.0, 800.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod)
        if rng.random() < 0.4 and e_mod > 0.0:
            p_b.add_creep_element(0.5e-10, 0.1)
        for p in (p_a, p_b, p_c, p_d):
            solver.add_pipe(p)
        solver.set_head_schedule("R1", [(0.0, h_up), (0.08, h_up + 50.0), (0.35, h_up - 40.0)])

    elif archetype == 3:
        # Surge-protected main with Standpipe / HPT / AirValve / SRV / SAV
        prot_type = rng.choice(["Standpipe", "HydropneumaticTank", "AirValve", "SurgeReliefValve", "SurgeAnticipationValve"])
        elevs = {"R1": 0.0, "PROT": 20.0, "V1": 0.0, "R2": 0.0}
        solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_up))
        prot_kw: dict[str, object] = {"elevation": 20.0, "head": h_up - 10.0}
        if prot_type == "Standpipe":
            prot_kw.update({"tank_area": rng.uniform(2.0, 20.0), "k_open": rng.uniform(0.0, 4.0)})
        elif prot_type == "HydropneumaticTank":
            vg = rng.uniform(10.0, 60.0)
            prot_kw.update({"diameter": 6.0, "gas_volume": vg, "tank_volume": vg * 3.0, "polytropic_n": rng.uniform(1.0, 1.4)})
        elif prot_type == "AirValve":
            prot_kw.update({
                "diameter": rng.uniform(2.0, 6.0),
                "air_release_diameter": rng.uniform(0.15, 0.5),
                "air_polytropic_n": rng.uniform(1.0, 1.4),
                "air_anti_slam_diameter": rng.choice([0.0, 2.0]),
            })
        elif prot_type == "SurgeReliefValve":
            prot_kw.update({"diameter": 4.0, "set_head": h_up + 30.0, "opening_time": 0.05, "closing_time": 0.3})
        else:
            prot_kw.update({"diameter": 4.0, "set_head": h_up + 30.0, "low_set_head": h_up - 30.0, "sav_hold_time": 0.5})
        solver.add_node(_node("PROT", prot_type, **prot_kw))
        solver.add_node(_node("V1", "Valve", elevation=0.0, head=h_dn, diameter=d_in, current_setting=100.0))
        solver.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=h_dn))
        solver.add_pipe(_pipe("P1", "R1", "PROT", rng.uniform(400.0, 1200.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        solver.add_pipe(_pipe("P2", "PROT", "V1", rng.uniform(200.0, 800.0), d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        solver.add_pipe(_pipe("P3", "V1", "R2", 80.0, d_in, roughness=rough, friction_formula=formula, flow_gpm=q0, youngs_modulus=e_mod))
        solver.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 100.0), (0.15, 0.0)])

    else:
        # Sloping reach with survey profile + interior DVCM + grid cap
        L = rng.uniform(2000.0, 8000.0)
        z_peak = rng.uniform(40.0, 110.0)
        elevs = {"R1": 0.0, "V1": 10.0}
        solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=h_up))
        solver.add_node(_node("V1", "Valve", elevation=10.0, head=h_up - 15.0, diameter=d_in, current_setting=100.0))
        solver.add_pipe(
            _pipe(
                "P1",
                "R1",
                "V1",
                L,
                d_in,
                roughness=rough,
                friction_formula=formula,
                flow_gpm=q0,
                youngs_modulus=e_mod,
                elevation_profile=[(0.0, 0.0), (0.5 * L, z_peak), (L, 10.0)],
            )
        )
        solver.set_max_segments_per_pipe(40)
        solver.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 100.0), (0.12, 0.0)])

    enable_int = (archetype == 4) and (cav == rm.CavitationModel.DVCM)
    res = solver.run(
        total_time=total_time,
        dt=dt,
        record_pipe_profiles=(archetype == 4),
        enable_interior_dvcm=enable_int,
    )
    _assert_all_invariants(res, elevs, context=f"seed={seed}, archetype={archetype}, cav={cav}, fm={fm}")


def test_bit_identical_determinism_and_clear_isolation() -> None:
    """Running identical network on fresh solver and after solver.clear() gives bit-identical arrays."""
    def populate(s: rm.MOCSolver) -> None:
        s.set_cavitation_model(rm.CavitationModel.DVCM)
        s.set_friction_model(rm.TransientFrictionModel.VardyBrownIIR)
        s.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=220.0))
        s.add_node(_node("HPT", "HydropneumaticTank", elevation=0.0, head=210.0, diameter=6.0, gas_volume=20.0, tank_volume=60.0))
        s.add_node(_node("V1", "Valve", elevation=0.0, head=205.0, diameter=12.0, current_setting=100.0))
        s.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=200.0))
        s.add_pipe(_pipe("P1", "R1", "HPT", 800.0, 12.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P2", "HPT", "V1", 400.0, 12.0, flow_gpm=1000.0))
        s.add_pipe(_pipe("P3", "V1", "R2", 80.0, 12.0, flow_gpm=1000.0))
        s.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])

    s1 = rm.MOCSolver()
    populate(s1)
    r1 = s1.run(total_time=1.0, dt=0.005)

    # Fresh solver
    s2 = rm.MOCSolver()
    populate(s2)
    r2 = s2.run(total_time=1.0, dt=0.005)

    # Reused solver after clear()
    s1.clear()
    populate(s1)
    r3 = s1.run(total_time=1.0, dt=0.005)

    for key in ("node_head", "node_pressure", "node_cavity_volume"):
        for nid in ("R1", "HPT", "V1", "R2"):
            np.testing.assert_array_equal(r1[key][nid], r2[key][nid])
            np.testing.assert_array_equal(r1[key][nid], r3[key][nid])
    for pid in ("P1", "P2", "P3"):
        np.testing.assert_array_equal(r1["pipe_flow_gpm"][pid], r2["pipe_flow_gpm"][pid])
        np.testing.assert_array_equal(r1["pipe_flow_gpm"][pid], r3["pipe_flow_gpm"][pid])


@pytest.mark.parametrize("seed", list(range(10)))
def test_us_vs_si_equivalence_across_randomized_models(seed: int) -> None:
    """Randomized US and SI models built via node_si/pipe_si/run_si match within 1e-5 relative error."""
    rng = random.Random(9000 + seed)
    L_m = rng.uniform(150.0, 800.0)
    D_mm = rng.uniform(150.0, 600.0)
    H_up_m = rng.uniform(40.0, 100.0)
    H_dn_m = H_up_m - rng.uniform(5.0, 20.0)
    Q_m3s = rng.uniform(0.01, 0.15)
    elev_m = rng.uniform(0.0, 25.0)
    hw_c = rng.uniform(100.0, 145.0)

    # SI model
    s_si = rm.MOCSolver()
    s_si.set_max_wave_speed_distortion(-1.0)
    s_si.add_node(rm.node_si("R1", "PressureBoundary", elevation_m=elev_m, head_m=H_up_m))
    s_si.add_node(rm.node_si("V1", "Valve", elevation_m=elev_m, head_m=H_dn_m, diameter_mm=D_mm, current_setting=100.0))
    s_si.add_node(rm.node_si("R2", "PressureBoundary", elevation_m=elev_m, head_m=H_dn_m))
    s_si.add_pipe(rm.pipe_si("P1", "R1", "V1", length_m=L_m, diameter_mm=D_mm, roughness=hw_c, flow_m3s=Q_m3s))
    s_si.add_pipe(rm.pipe_si("P2", "V1", "R2", length_m=40.0, diameter_mm=D_mm, roughness=hw_c, flow_m3s=Q_m3s))
    s_si.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 100.0), (0.20, 0.0)])
    r_si = rm.run_si(s_si, total_time=0.8, dt=0.01)

    # Equivalent US model
    s_us = rm.MOCSolver()
    s_us.set_max_wave_speed_distortion(-1.0)
    s_us.add_node(_node("R1", "PressureBoundary", elevation=elev_m * rm.M_TO_FT, head=H_up_m * rm.M_TO_FT))
    s_us.add_node(_node("V1", "Valve", elevation=elev_m * rm.M_TO_FT, head=H_dn_m * rm.M_TO_FT, diameter=D_mm * rm.MM_TO_IN, current_setting=100.0))
    s_us.add_node(_node("R2", "PressureBoundary", elevation=elev_m * rm.M_TO_FT, head=H_dn_m * rm.M_TO_FT))
    s_us.add_pipe(_pipe("P1", "R1", "V1", L_m * rm.M_TO_FT, D_mm * rm.MM_TO_IN, roughness=hw_c, flow_gpm=Q_m3s * rm.M3S_TO_GPM))
    s_us.add_pipe(_pipe("P2", "V1", "R2", 40.0 * rm.M_TO_FT, D_mm * rm.MM_TO_IN, roughness=hw_c, flow_gpm=Q_m3s * rm.M3S_TO_GPM))
    s_us.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 100.0), (0.20, 0.0)])
    r_us = s_us.run(total_time=0.8, dt=0.01)

    np.testing.assert_allclose(r_si["node_head_m"]["V1"], np.asarray(r_us["node_head"]["V1"]) * rm.FT_TO_M, rtol=1e-5, atol=1e-6)
    np.testing.assert_allclose(r_si["node_pressure_kpa"]["V1"], np.asarray(r_us["node_pressure"]["V1"]) * rm.PSI_TO_KPA, rtol=1e-5, atol=1e-5)
    np.testing.assert_allclose(r_si["pipe_flow_m3s"]["P1"], np.asarray(r_us["pipe_flow_gpm"]["P1"]) * rm.GPM_TO_M3S, rtol=1e-5, atol=1e-7)


def test_adversarial_extreme_diameter_ratio_and_rapid_valve_chatter() -> None:
    """Extreme 12:1 diameter step (48 in -> 4 in), high altitude (8000 ft), and rapid multi-cycle valve cycling stay finite."""
    solver = rm.MOCSolver()
    solver.set_site_elevation(8000.0)
    solver.set_max_wave_speed_distortion(-1.0)
    solver.set_cavitation_model(rm.CavitationModel.DVCM)

    solver.add_node(_node("R1", "PressureBoundary", elevation=8000.0, head=8200.0))
    solver.add_node(_node("J1", "Junction", elevation=8000.0, head=8190.0, demand=0.0))
    solver.add_node(_node("V1", "Valve", elevation=8000.0, head=8180.0, diameter=4.0, current_setting=100.0))
    solver.add_node(_node("R2", "PressureBoundary", elevation=8000.0, head=8175.0))

    solver.add_pipe(_pipe("P_BIG", "R1", "J1", 400.0, 48.0, flow_gpm=200.0))
    solver.add_pipe(_pipe("P_SMALL", "J1", "V1", 400.0, 4.0, flow_gpm=200.0))
    solver.add_pipe(_pipe("P_OUT", "V1", "R2", 40.0, 4.0, flow_gpm=200.0))

    # Rapid multi-cycle valve slam -> reopen -> slam -> reopen
    solver.set_valve_schedule(
        "V1",
        [(0.0, 100.0), (0.05, 0.0), (0.15, 100.0), (0.20, 0.0), (0.35, 80.0), (0.40, 0.0), (1.0, 0.0)],
    )
    p_vap = rm.vapor_pressure_psig_at_elevation(8000.0, 68.0)
    res = solver.run(total_time=1.0, dt=0.002, p_vapor_psi=p_vap)
    _assert_all_invariants(res, {"R1": 8000.0, "J1": 8000.0, "V1": 8000.0, "R2": 8000.0}, context="adversarial")
    assert math.isfinite(float(np.max(res["node_head"]["V1"])))
