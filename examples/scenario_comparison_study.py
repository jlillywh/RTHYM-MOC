#!/usr/bin/env python3
"""Example: side-by-side surge scenario comparison (closure time & vessel sizing).

Roadmap item 6 — repeatable base-vs-protected and option A vs option B studies.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import rthym_moc as m


def _node(node_id: str, node_type: str, **kwargs: object) -> m.NodeInput:
    n = m.NodeInput()
    n.id = node_id
    n.type = node_type
    for k, v in kwargs.items():
        setattr(n, k, v)
    return n


def _pipe(pipe_id: str, frm: str, to: str, **kwargs: object) -> m.PipeInput:
    p = m.PipeInput()
    p.id = pipe_id
    p.from_node = frm
    p.to_node = to
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def run_valve_closure_alternative(closure_time_s: float) -> dict:
    """Run a reservoir-pipe-valve closure alternative from exact steady state."""
    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=200.0))
    solver.add_node(_node("J1", "Junction", elevation=0.0, head=196.654))
    solver.add_node(
        _node(
            "V1",
            "Valve",
            elevation=0.0,
            head=196.453,
            diameter=12.0,
            design_head=96.252,
            design_flow=800.0,
            current_setting=100.0,
        )
    )
    solver.add_node(_node("R2", "PressureBoundary", head=100.0))

    solver.add_pipe(
        _pipe("P1", "R1", "J1", length=2000.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )
    solver.add_pipe(
        _pipe("P2", "J1", "V1", length=120.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )
    solver.add_pipe(
        _pipe("P3", "V1", "R2", length=120.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )

    solver.set_valve_schedule(
        "V1",
        [(0.0, 100.0), (0.3, 100.0), (0.3 + closure_time_s, 0.0), (6.0, 0.0)],
    )
    return solver.run(total_time=6.0, dt=0.01)


def run_surge_vessel_alternative(gas_volume_ft3: float | None) -> dict:
    """Run base (unprotected) vs hydropneumatic vessel sizing alternatives."""
    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=200.0))
    if gas_volume_ft3 is None:
        solver.add_node(_node("Protect", "Junction", elevation=0.0, head=196.654))
    else:
        solver.add_node(
            _node(
                "Protect",
                "HydropneumaticTank",
                elevation=0.0,
                head=196.654,
                tank_volume=gas_volume_ft3 * 2.0,
                gas_volume=gas_volume_ft3,
                polytropic_n=1.2,
                loss_coeff_in=0.5,
                loss_coeff_out=0.5,
            )
        )
    solver.add_node(
        _node(
            "V1",
            "Valve",
            elevation=0.0,
            head=196.453,
            diameter=12.0,
            design_head=96.252,
            design_flow=800.0,
            current_setting=100.0,
        )
    )
    solver.add_node(_node("R2", "PressureBoundary", head=100.0))

    solver.add_pipe(
        _pipe("P1", "R1", "Protect", length=2000.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )
    solver.add_pipe(
        _pipe("P2", "Protect", "V1", length=120.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )
    solver.add_pipe(
        _pipe("P3", "V1", "R2", length=120.0, diameter=12.0, roughness=130.0, flow_gpm=800.0)
    )

    solver.set_valve_schedule("V1", [(0.0, 100.0), (0.3, 100.0), (0.5, 0.0), (5.0, 0.0)])
    return solver.run(total_time=5.0, dt=0.01)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None, help="Optional output directory for CSV/JSON.")
    args = parser.parse_args()

    closure_study = (
        m.ScenarioStudy(base="fast_0.2s")
        .add("fast_0.2s", run_valve_closure_alternative(0.2))
        .add("moderate_2.0s", run_valve_closure_alternative(2.0))
        .add("slow_4.0s", run_valve_closure_alternative(4.0))
    )
    closure_report = closure_study.compare(max_pressure=150.0, min_pressure=0.0)
    print(m.format_scenario_comparison(closure_report))
    print()

    vessel_study = (
        m.ScenarioStudy(base="unprotected")
        .add("unprotected", run_surge_vessel_alternative(None))
        .add("vessel_20ft3", run_surge_vessel_alternative(20.0))
        .add("vessel_100ft3", run_surge_vessel_alternative(100.0))
    )
    vessel_report = vessel_study.compare(max_pressure=150.0, min_pressure=0.0)
    print(m.format_scenario_comparison(vessel_report))

    if args.out is not None:
        m.export_scenario_comparison_csv(args.out / "closure_comparison.csv", closure_report)
        m.export_scenario_comparison_json(args.out / "closure_comparison.json", closure_report)
        m.export_scenario_comparison_csv(args.out / "vessel_comparison.csv", vessel_report)
        m.export_scenario_comparison_json(args.out / "vessel_comparison.json", vessel_report)


if __name__ == "__main__":
    main()
