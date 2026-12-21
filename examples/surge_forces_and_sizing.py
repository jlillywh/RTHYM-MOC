#!/usr/bin/env python3
"""Example: preliminary surge-protection sizing and transient thrust/pipe-force audit.

Roadmap item 9 — device sizing assistants and unbalanced hydraulic thrust summaries.
"""

from __future__ import annotations

import rthym_moc as m


def main() -> None:
    tank_size = m.size_hydropneumatic_tank(
        pipe_length_ft=3000.0,
        diameter_in=12.0,
        initial_flow_gpm=1000.0,
        initial_head_ft=180.0,
        min_allowable_head_ft=60.0,
    )
    valve_time = m.size_valve_closure_time(
        pipe_length_ft=3000.0,
        wave_speed_fps=4000.0,
        initial_velocity_fps=tank_size["pipeline_velocity_fps"],
        allowable_surge_head_ft=80.0,
    )
    air_val = m.size_air_valve(max_drain_flow_gpm=1000.0, max_vacuum_psi=3.0)
    srv = m.size_relief_valve(
        relief_flow_gpm=500.0, set_pressure_psi=120.0, max_pressure_psi=145.0
    )

    print(
        f"Preliminary hydropneumatic tank: gas={tank_size['recommended_gas_volume_ft3']:.1f} ft3, "
        f"total={tank_size['recommended_tank_volume_ft3']:.1f} ft3, "
        f"orifice={tank_size['recommended_orifice_diameter_in']:.1f} in"
    )
    print(
        f"Valve closure sizing: Joukowsky={valve_time['joukowsky_head_ft']:.1f} ft, "
        f"Tc={valve_time['critical_period_s']:.2f} s, "
        f"recommended T_close={valve_time['recommended_closure_s']:.2f} s"
    )
    print(
        f"Air valve sizing: intake={air_val['nominal_intake_diameter_in']:.0f} in, "
        f"release={air_val['recommended_release_diameter_in']:.2f} in"
    )
    print(
        f"Relief valve sizing: nominal={srv['nominal_diameter_in']:.1f} in "
        f"(overpressure={srv['overpressure_accumulation_pct']:.1f}%)"
    )

    def _node(node_id: str, node_type: str, **kwargs: float) -> m.NodeInput:
        n = m.NodeInput()
        n.id = node_id
        n.type = node_type
        for k, v in kwargs.items():
            setattr(n, k, v)
        return n

    def _pipe(pipe_id: str, frm: str, to: str, **kwargs: float) -> m.PipeInput:
        p = m.PipeInput()
        p.id = pipe_id
        p.from_node = frm
        p.to_node = to
        for k, v in kwargs.items():
            setattr(p, k, v)
        return p

    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=180.0))
    solver.add_node(_node("B1", "Junction", elevation=0.0, head=175.0))
    solver.add_node(_node("V1", "Valve", elevation=0.0, diameter=12.0, current_setting=100.0))
    solver.add_node(_node("R2", "PressureBoundary", head=160.0))
    solver.add_pipe(_pipe("P1", "R1", "B1", length=600.0, diameter=12.0, roughness=130.0, flow_gpm=400.0))
    solver.add_pipe(_pipe("P2", "B1", "V1", length=600.0, diameter=12.0, roughness=130.0, flow_gpm=400.0))
    solver.add_pipe(_pipe("P3", "V1", "R2", length=200.0, diameter=12.0, roughness=130.0, flow_gpm=400.0))
    solver.set_valve_schedule("V1", [(0.0, 100.0), (0.1, 100.0), (0.3, 0.0), (2.0, 0.0)])
    results = solver.run(total_time=1.5, dt=0.01)

    forces = m.summarize_pipe_forces(
        results,
        [
            {"id": "Bend_90_B1", "kind": "bend", "node_id": "B1", "pipe_id": "P1", "diameter": 12.0, "angle_deg": 90.0},
            {"id": "Valve_V1", "kind": "dead_end", "node_id": "V1", "pipe_id": "P2", "diameter": 12.0},
            {"id": "Anchor_P2", "kind": "pipe_run", "upstream_node_id": "B1", "downstream_node_id": "V1", "diameter": 12.0},
        ],
    )
    print()
    print(m.format_force_table(forces))


if __name__ == "__main__":
    main()
