"""Tests for scenario comparison workflow (roadmap item 6)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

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


def _run_closure_case(closure_time_s: float, *, with_vessel: bool = False) -> dict:
    # Textbook Allievi gravity penstock (Q=800 GPM, D=12 in, C=130, a=4000 ft/s, dt=0.01 s):
    # P1=2000 ft (50 segs, hf=3.346 ft), P2=120 ft (3 segs, hf=0.201 ft),
    # V1 design_head=96.252 ft @ 800 GPM, P3=120 ft (3 segs, hf=0.201 ft), R2=100 ft.
    # Exact wave-speed grid (0% distortion) and exact steady-state HGL (0 ft drift).
    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=200.0))
    if with_vessel:
        solver.add_node(
            _node(
                "J1",
                "HydropneumaticTank",
                elevation=0.0,
                head=196.654,
                tank_volume=200.0,
                gas_volume=100.0,
                polytropic_n=1.2,
                loss_coeff_in=0.5,
                loss_coeff_out=0.5,
            )
        )
    else:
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
        [(0.0, 100.0), (0.3, 100.0), (0.3 + closure_time_s, 0.0), (5.0, 0.0)],
    )
    return solver.run(total_time=5.0, dt=0.01)


def test_scenario_study_closure_time_and_vessel_comparison_physics() -> None:
    """Slower closure and hydropneumatic protection both reduce peak surge pressure."""
    res_fast = _run_closure_case(0.2, with_vessel=False)
    res_slow = _run_closure_case(3.5, with_vessel=False)
    res_tank = _run_closure_case(0.2, with_vessel=True)

    study = (
        m.ScenarioStudy(base="fast_unprotected")
        .add("fast_unprotected", res_fast)
        .add("slow_closure", res_slow)
        .add("hydropneumatic", res_tank)
    )
    assert study.names == ["fast_unprotected", "slow_closure", "hydropneumatic"]

    # Pick a pressure limit between the mitigated peaks and the fast unprotected peak
    fast_max = max(
        ns["pressure_psi"]["max"] for ns in m.summarize_study(res_fast)["nodes"].values()
    )
    slow_max = max(
        ns["pressure_psi"]["max"] for ns in m.summarize_study(res_slow)["nodes"].values()
    )
    assert slow_max < fast_max - 15.0
    limit_psi = 0.5 * (fast_max + slow_max)

    report = study.compare(max_pressure=limit_psi, min_pressure=-20.0, allow_cavitation=True)
    assert report["base"] == "fast_unprotected"
    assert report["units"] == "us"
    assert report["pressure_unit"] == "psi"
    assert report["head_unit"] == "ft"

    by_name = {entry["name"]: entry for entry in report["scenarios"]}
    assert by_name["fast_unprotected"]["is_base"] is True
    assert by_name["fast_unprotected"]["delta_max_pressure"] == pytest.approx(0.0)
    assert by_name["slow_closure"]["delta_max_pressure"] < -15.0
    assert by_name["hydropneumatic"]["delta_max_pressure"] < -10.0
    assert by_name["fast_unprotected"]["acceptance"]["passed"] is False
    assert by_name["slow_closure"]["acceptance"]["passed"] is True
    assert "slow_closure" in report["passing_scenarios"]
    assert "fast_unprotected" not in report["passing_scenarios"]

    # Per-node comparison includes V1 with negative delta_max_pressure for slow_closure
    assert report["nodes"]["V1"]["slow_closure"]["delta_max_pressure"] < -15.0

    md = study.to_markdown(max_pressure=limit_psi, min_pressure=-20.0, allow_cavitation=True)
    assert "fast_unprotected (base)" in md
    assert "PASS" in md
    assert "FAIL (" in md


def test_compare_scenarios_si_and_exports(tmp_path: Path) -> None:
    """Raw MOCSolver results summarized in SI plus CSV and JSON round-trip exports."""
    res_a = _run_closure_case(0.2)
    res_b = _run_closure_case(2.0)

    report = m.compare_scenarios(
        {"opt_a": res_a, "opt_b": res_b},
        units="si",
        check_acceptance=False,
    )
    assert report["units"] == "si"
    assert report["pressure_unit"] == "kPa"
    assert report["head_unit"] == "m"
    assert report["scenarios"][0]["acceptance"] is None

    md = m.format_scenario_comparison(report)
    assert "Peak Max P (kPa)" in md
    assert "| - |" in md

    json_path = m.export_scenario_comparison_json(tmp_path / "sub" / "cmp.json", report)
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["base"] == "opt_a"
    assert len(loaded["scenarios"]) == 2

    csv_path = m.export_scenario_comparison_csv(tmp_path / "sub" / "cmp.csv", report)
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert rows[0]["scenario"] == "opt_a"
    assert rows[0]["is_base"] == "True"
    assert "peak_max_pressure_kPa" in rows[0]


def test_compare_scenarios_precomputed_summaries_edge_cases() -> None:
    """Pre-computed StudySummary(SI), disjoint nodes, cavitation, and empty nodes."""
    base_summary = {
        "nodes": {
            "N1": {
                "head_ft": {"min": 80.0, "min_time_s": 0.2, "max": 220.0, "max_time_s": 0.5},
                "pressure_psi": {"min": -14.0, "min_time_s": 0.2, "max": 95.0, "max_time_s": 0.5},
                "cavitation": {"occurred": True, "first_time_s": 0.2, "steps": 5, "duration_s": 0.05},
            }
        }
    }
    alt_summary = {
        "nodes": {
            "N1": {
                "head_ft": {"min": 110.0, "min_time_s": 0.2, "max": 180.0, "max_time_s": 0.5},
                "pressure_psi": {"min": 12.0, "min_time_s": 0.2, "max": 78.0, "max_time_s": 0.5},
                "cavitation": {"occurred": False, "first_time_s": None, "steps": 0, "duration_s": 0.0},
            },
            "N_EXTRA": {
                "head_ft": {"min": 100.0, "min_time_s": 0.0, "max": 120.0, "max_time_s": 0.1},
                "pressure_psi": {"min": 40.0, "min_time_s": 0.0, "max": 50.0, "max_time_s": 0.1},
                "cavitation": {"occurred": False, "first_time_s": None, "steps": 0, "duration_s": 0.0},
            },
        }
    }

    report = m.compare_scenarios(
        {"base": base_summary, "protected": alt_summary},
        base="base",
        check_acceptance=True,
        allow_cavitation=False,
    )
    assert report["scenarios"][0]["cavitating_nodes"] == ["N1"]
    assert report["scenarios"][1]["delta_cavitation_duration_s"] == pytest.approx(-0.05)
    assert report["passing_scenarios"] == ["protected"]
    assert "base" not in report["nodes"]["N_EXTRA"]
    assert report["nodes"]["N_EXTRA"]["protected"]["delta_max_pressure"] is None

    # Empty nodes summary triggers fallback units and "n/a" formatting
    empty_rep = m.compare_scenarios({"a": {"nodes": {}}, "b": {"nodes": {}}}, units="si")
    assert empty_rep["units"] == "si"
    assert empty_rep["scenarios"][0]["peak_max_pressure"] is None
    assert "n/a" in m.format_scenario_comparison(empty_rep)


def test_scenario_comparison_validation_errors() -> None:
    with pytest.raises(ValueError, match="at least one scenario"):
        m.compare_scenarios({})
    with pytest.raises(ValueError, match="units must be"):
        m.compare_scenarios({"a": {"nodes": {}}}, units="metric")
    with pytest.raises(KeyError, match="Base scenario"):
        m.compare_scenarios({"a": {"nodes": {}}}, base="missing")
    with pytest.raises(ValueError, match="StudySummary"):
        m.compare_scenarios({"a": {"invalid": 1}})

    with pytest.raises(ValueError, match="units must be"):
        m.ScenarioStudy(units="bad")
    study = m.ScenarioStudy()
    with pytest.raises(ValueError, match="non-empty"):
        study.add("   ", {"nodes": {}})
    study.add("s1", {"nodes": {}})
    with pytest.raises(ValueError, match="already exists"):
        study.add("s1", {"nodes": {}})
