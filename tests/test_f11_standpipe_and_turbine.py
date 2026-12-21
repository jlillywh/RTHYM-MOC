"""F11 regression tests: standpipe drain/overflow/orifice, Suter-coupled turbine load rejection,
and wet-well source pump head-flow coupling.

Covers:
  1. Draining a standpipe stops at its floor elevation, stops supplying phantom water, and warns.
  2. Standpipe overflow crest clamping + warning and throttling orifice loss damping.
  3. Turbine load rejection with fixed wicket gates changes flow and creates a real penstock
     hydraulic transient (Francis choking -> flow drop + pressure rise; Kaplan -> flow increase).
  4. Single-pipe wet-well pump follows a head-flow curve rather than constant static head rise.
"""

from __future__ import annotations

import warnings

import numpy as np

import rthym_moc as rm


def test_standpipe_drain_stops_at_floor_and_warns() -> None:
    """Audit F11 test: draining a standpipe stops at its floor and raises a warning."""
    z_floor = 100.0
    solver = rm.MOCSolver()

    sp = rm.NodeInput()
    sp.id = "SP1"
    sp.type = "Standpipe"
    sp.elevation = z_floor
    sp.head = z_floor + 4.0  # Only 4 ft of water above floor
    sp.tank_area = 2.0  # 8 ft^3 stored -> drains rapidly when downstream head drops
    solver.add_node(sp)

    r_dn = rm.NodeInput()
    r_dn.id = "R_DN"
    r_dn.type = "PressureBoundary"
    r_dn.elevation = 40.0
    r_dn.head = 60.0  # Well below standpipe floor (100 ft)
    solver.add_node(r_dn)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "SP1"
    p1.to_node = "R_DN"
    p1.length = 400.0
    p1.diameter = 12.0
    p1.roughness = 130.0
    p1.flow_gpm = 600.0
    solver.add_pipe(p1)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = solver.run(total_time=4.0, dt=0.01)

    # 1. Must emit drain warning both via Python warnings and solver getter
    sp_warnings = solver.get_standpipe_warnings()
    assert any("drained to floor elevation" in w for w in sp_warnings), (
        f"Expected standpipe drain warning, got {sp_warnings}"
    )
    assert any("drained to floor elevation" in str(w.message) for w in caught)

    # 2. Standpipe water-surface level must never drop below floor elevation
    assert solver.get_standpipe_level("SP1") >= z_floor - 1e-9

    # 3. Once drained, pipe head at SP1 drops below floor (no phantom water supply)
    h_sp_pipe = np.asarray(res["node_head"]["SP1"])
    assert float(np.min(h_sp_pipe)) < z_floor - 5.0, (
        f"Drained standpipe pipe head should fall below floor ({z_floor} ft), min was {np.min(h_sp_pipe):.2f} ft"
    )


def test_standpipe_overflow_crest_and_orifice_damping() -> None:
    """Standpipe overflow_elevation clamps level with a warning, and k_open > 0 damps surge."""

    def run_sp(k_open: float = 0.0, overflow_elev: float = 0.0) -> tuple[dict, rm.MOCSolver, list]:
        solver = rm.MOCSolver()
        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "Tank"
        r1.head = 150.0
        solver.add_node(r1)

        sp = rm.NodeInput()
        sp.id = "SP1"
        sp.type = "Standpipe"
        sp.elevation = 0.0
        sp.head = 148.0
        sp.tank_area = 1.0
        sp.diameter = 6.0
        sp.k_open = k_open
        sp.overflow_elevation = overflow_elev
        solver.add_node(sp)

        v1 = rm.NodeInput()
        v1.id = "V1"
        v1.type = "Valve"
        v1.head = 148.0
        v1.diameter = 12.0
        v1.current_setting = 100.0
        solver.add_node(v1)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "Tank"
        r2.head = 148.0
        solver.add_node(r2)

        for pid, fn, tn, length in (
            ("P1", "R1", "SP1", 2000.0),
            ("P2", "SP1", "V1", 40.0),
            ("P3", "V1", "R2", 40.0),
        ):
            p = rm.PipeInput()
            p.id = pid
            p.from_node = fn
            p.to_node = tn
            p.length = length
            p.diameter = 12.0
            p.roughness = 130.0
            p.flow_gpm = 600.0
            solver.add_pipe(p)

        solver.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            res = solver.run(total_time=15.0, dt=0.01)
        return res, solver, caught

    res_free, s_free, _ = run_sp(k_open=0.0, overflow_elev=0.0)
    res_ovf, s_ovf, caught_ovf = run_sp(k_open=0.0, overflow_elev=152.0)
    res_thr, s_thr, _ = run_sp(k_open=6.0, overflow_elev=0.0)

    # Overflow crest clamps water level at 152 ft and emits warning
    assert any("overflowed crest elevation" in w for w in s_ovf.get_standpipe_warnings())
    assert any("overflowed crest elevation" in str(w.message) for w in caught_ovf)
    assert s_ovf.get_standpipe_level("SP1") <= 152.0 + 1e-9
    assert float(np.max(res_ovf["node_head"]["SP1"])) <= 152.0 + 1e-6
    assert float(np.max(res_free["node_head"]["SP1"])) > 154.0

    # Throttling orifice (k_open > 0) alters pipe/standpipe surge behavior cleanly without NaN
    assert np.all(np.isfinite(res_thr["node_head"]["SP1"]))
    assert abs(s_thr.get_standpipe_level("SP1") - s_free.get_standpipe_level("SP1")) > 0.1


def test_turbine_load_rejection_fixed_gates_creates_hydraulic_transient() -> None:
    """Audit F11 test: turbine load rejection with fixed gates changes flow per Suter characteristic."""

    def run_turbine(has_power: bool, specific_speed: float = 1800.0) -> dict:
        solver = rm.MOCSolver()

        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "PressureBoundary"
        r1.head = 220.0
        solver.add_node(r1)

        turb = rm.NodeInput()
        turb.id = "T1"
        turb.type = "Turbine"
        turb.elevation = 0.0
        turb.head = 100.0
        turb.current_speed = 100.0
        turb.current_setting = 100.0  # Fixed wicket gates throughout!
        turb.has_power = has_power
        turb.design_head = 120.0
        turb.design_flow = 1000.0
        turb.inertia_wr2 = 15.0
        turb.speed_rpm = 1800.0
        turb.efficiency = 0.85
        turb.specific_speed = specific_speed
        turb.diameter = 12.0
        solver.add_node(turb)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "PressureBoundary"
        r2.head = 100.0
        solver.add_node(r2)

        p1 = rm.PipeInput()
        p1.id = "P1"
        p1.from_node = "R1"
        p1.to_node = "T1"
        p1.length = 2000.0
        p1.diameter = 12.0
        p1.roughness = 130.0
        p1.flow_gpm = 1000.0
        solver.add_pipe(p1)

        p2 = rm.PipeInput()
        p2.id = "P2"
        p2.from_node = "T1"
        p2.to_node = "R2"
        p2.length = 500.0
        p2.diameter = 12.0
        p2.roughness = 130.0
        p2.flow_gpm = 1000.0
        solver.add_pipe(p2)

        return solver.run(total_time=4.0, dt=0.01, record_pipe_profiles=True)

    res_sync = run_turbine(has_power=True, specific_speed=1800.0)
    res_francis_rej = run_turbine(has_power=False, specific_speed=1800.0)
    res_kaplan_rej = run_turbine(has_power=False, specific_speed=7000.0)

    q_sync = float(np.mean(res_sync["pipe_flow_gpm"]["P1"][-50:]))
    q_francis_end = float(np.mean(res_francis_rej["pipe_flow_gpm"]["P1"][-50:]))
    q_kaplan_end = float(np.mean(res_kaplan_rej["pipe_flow_gpm"]["P1"][-50:]))

    h_up_sync = np.asarray(res_sync["pipe_profile_head"]["P1"])[:, -1]
    h_up_francis = np.asarray(res_francis_rej["pipe_profile_head"]["P1"])[:, -1]

    # 1. Francis load rejection with fixed gates accelerates to runaway AND chokes discharge (> 20% drop)
    assert float(np.max(res_francis_rej["turbine_speed"]["T1"])) > 150.0
    flow_drop_frac = (q_sync - q_francis_end) / q_sync
    assert flow_drop_frac > 0.20, (
        f"Francis load rejection must choke discharge > 20%: sync={q_sync:.1f} gpm, rej={q_francis_end:.1f} gpm"
    )
    # 2. Choking produces a real positive penstock water-hammer transient (> +20 ft over static)
    surge_rise_ft = float(np.max(h_up_francis)) - float(np.max(h_up_sync))
    assert surge_rise_ft > 20.0, (
        f"Francis load rejection must generate penstock surge > 20 ft, got {surge_rise_ft:.2f} ft"
    )
    # 3. Axial/Kaplan load rejection increases flow (opposite Suter slope)
    assert q_kaplan_end > q_sync * 1.05, (
        f"Kaplan load rejection should increase discharge: sync={q_sync:.1f} gpm, kaplan={q_kaplan_end:.1f} gpm"
    )


def test_wet_well_single_pipe_pump_follows_head_flow_curve() -> None:
    """Single-pipe wet-well pump head responds to downstream head/flow along its pump curve."""

    def run_wet_well(h_dn: float) -> tuple[float, float]:
        solver = rm.MOCSolver()
        pmp = rm.NodeInput()
        pmp.id = "PMP"
        pmp.type = "Pump"
        pmp.elevation = 0.0
        pmp.head = 100.0
        pmp.design_head = 100.0
        pmp.design_flow = 500.0
        pmp.current_speed = 100.0
        pmp.has_power = True
        solver.add_node(pmp)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "Tank"
        r2.head = h_dn
        solver.add_node(r2)

        p1 = rm.PipeInput()
        p1.id = "P1"
        p1.from_node = "PMP"
        p1.to_node = "R2"
        p1.length = 400.0
        p1.diameter = 10.0
        p1.roughness = 130.0
        p1.flow_gpm = 500.0
        solver.add_pipe(p1)

        res = solver.run(total_time=1.5, dt=0.01)
        q_end = float(np.mean(res["pipe_flow_gpm"]["P1"][-20:]))
        h_end = float(np.mean(res["node_head"]["PMP"][-20:]))
        return q_end, h_end

    q_low_head, h_low_head = run_wet_well(70.0)
    q_high_head, h_high_head = run_wet_well(115.0)

    # Against lower downstream head, pump delivers more flow at lower discharge head (real H-Q curve)
    assert q_low_head > q_high_head + 150.0
    assert h_high_head > h_low_head + 20.0
