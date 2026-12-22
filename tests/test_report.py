"""Tests for engineering post-processing helpers (roadmap item 5)."""

from __future__ import annotations

import builtins
import json
from pathlib import Path

import matplotlib
import numpy as np
import pytest

matplotlib.use("Agg")

import rthym_moc as m
from rthym_moc.report import (
    _detect_summary_unit_system,
    cavitation_summary,
    envelope_vs_chainage,
    export_study_csv,
    export_study_csv_si,
    export_study_json,
    export_study_package,
    format_study_report,
    format_study_table,
    format_study_table_si,
    head_to_pressure_kpa,
    plot_node_time_histories,
    plot_pressure_envelope,
    profile_point_extrema,
    segment_transient_events,
    series_extrema,
    study_summary_to_si,
    summarize_study,
    summarize_study_si,
)


def test_series_extrema_finds_times():
    t = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([10.0, 5.0, 20.0, 12.0])
    ext = series_extrema(t, y)
    assert ext["min"] == pytest.approx(5.0)
    assert ext["min_time_s"] == pytest.approx(1.0)
    assert ext["max"] == pytest.approx(20.0)
    assert ext["max_time_s"] == pytest.approx(2.0)


def test_series_extrema_empty_series():
    ext = series_extrema(np.array([]), np.array([]))
    assert np.isnan(ext["min"])
    assert np.isnan(ext["max"])


def test_summarize_study_infers_dt_edge_cases():
    single_step = summarize_study(
        {
            "time": np.array([0.0]),
            "node_head": {"J1": np.array([100.0])},
            "pipe_flow_gpm": {"P1": np.array([50.0])},
        }
    )
    assert single_step["meta"]["dt_s"] == pytest.approx(0.0)

    flat_time = summarize_study(
        {
            "time": np.array([0.0, 0.0, 0.0]),
            "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
            "pipe_flow_gpm": {"P1": np.array([50.0, 40.0, 45.0])},
        }
    )
    assert flat_time["meta"]["dt_s"] == pytest.approx(0.0)


def test_cavitation_summary_duration():
    t = np.linspace(0.0, 0.09, 10)
    flags = np.array([0, 0, 1, 1, 1, 0, 0, 0, 0, 0])
    summary = cavitation_summary(t, flags, dt_s=0.01)
    assert summary["occurred"] is True
    assert summary["first_time_s"] == pytest.approx(0.02)
    assert summary["steps"] == 3
    assert summary["duration_s"] == pytest.approx(0.03)


def _node(node_id: str, node_type: str, **kwargs) -> m.NodeInput:
    node = m.NodeInput()
    node.id = node_id
    node.type = node_type
    for key, value in kwargs.items():
        setattr(node, key, value)
    return node


def _pipe(pipe_id: str, frm: str, to: str, **kwargs) -> m.PipeInput:
    pipe = m.PipeInput()
    pipe.id = pipe_id
    pipe.from_node = frm
    pipe.to_node = to
    for key, value in kwargs.items():
        setattr(pipe, key, value)
    return pipe


def test_summarize_study_on_solver_results():
    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=120.0))
    solver.add_node(_node("J1", "Junction", elevation=0.0, head=100.0))
    solver.add_node(_node("R2", "PressureBoundary", head=80.0))
    solver.add_pipe(
        _pipe("P1", "R1", "J1", length=200.0, diameter=12.0, roughness=130.0, flow_gpm=200.0)
    )
    solver.add_pipe(
        _pipe("P2", "J1", "R2", length=200.0, diameter=12.0, roughness=130.0, flow_gpm=200.0)
    )
    results = solver.run(total_time=0.2, dt=0.01, p_vapor_psi=-14.0)
    summary = summarize_study(results)

    assert summary["meta"]["num_steps"] == 20
    assert "J1" in summary["nodes"]
    assert "P1" in summary["pipes"]
    assert "head_ft" in summary["nodes"]["J1"]
    assert "pressure_psi" in summary["nodes"]["J1"]
    assert summary["nodes"]["J1"]["head_ft"]["max"] >= summary["nodes"]["J1"]["head_ft"]["min"]

    table = format_study_table(summary)
    assert "Node envelopes" in table
    assert "J1" in table


def test_export_study_json_and_csv(tmp_path: Path):
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 1, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    summary = summarize_study(results, dt_s=0.01)

    json_path = export_study_json(tmp_path / "study.json", summary)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["nodes"]["J1"]["head_ft"]["min"] == pytest.approx(90.0)

    written = export_study_csv(tmp_path / "csv", summary)
    assert written["nodes"].exists()
    assert written["pipes"].exists()
    assert "node_id" in written["nodes"].read_text(encoding="utf-8")


def test_summarize_study_si_matches_us_summary():
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 1, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    us = summarize_study(results, dt_s=0.01)
    si = summarize_study_si(results, dt_s=0.01)
    converted = study_summary_to_si(us)

    assert si == converted
    assert si["nodes"]["J1"]["head_m"]["min"] == pytest.approx(90.0 * m.FT_TO_M)
    assert si["nodes"]["J1"]["pressure_kpa"]["max"] == pytest.approx(43.0 * m.PSI_TO_KPA)
    assert si["pipes"]["P1"]["flow_m3s"]["min"] == pytest.approx(-20.0 * m.GPM_TO_M3S)


def test_format_and_export_study_si(tmp_path: Path):
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    summary = summarize_study_si(results, dt_s=0.01)

    table = format_study_table_si(summary)
    assert "Transient study summary (SI)" in table
    assert "m^3/s" in table

    written = export_study_csv_si(tmp_path / "csv_si", summary)
    assert written["nodes"].name == "node_envelopes_si.csv"
    assert "head_min_m" in written["nodes"].read_text(encoding="utf-8")
    assert written["pipes"].name == "pipe_flow_envelopes_si.csv"
    assert "flow_min_m3s" in written["pipes"].read_text(encoding="utf-8")


def test_head_to_pressure_kpa():
    head_m = 30.48
    assert head_to_pressure_kpa(head_m, 0.0) == pytest.approx(
        m.pressure_psi_to_kpa(m.length_m_to_ft(head_m) / m.PSI_TO_FT)
    )


def test_envelope_vs_chainage_empty_array():
    assert envelope_vs_chainage(np.array([])) == ([], [])


def test_profile_point_extrema_empty_arrays():
    empty = profile_point_extrema(np.array([]), np.array([]), np.array([]), find_min=True)
    assert np.isnan(empty["value"])
    assert np.isnan(empty["time_s"])
    assert np.isnan(empty["chainage_ft"])


def test_envelope_vs_chainage_and_profile_point_extrema():
    time_s = np.array([0.0, 1.0, 2.0])
    chainage_ft = np.array([0.0, 100.0])
    head_2d = np.array(
        [
            [10.0, 20.0],
            [5.0, 25.0],
            [15.0, 10.0],
        ]
    )

    head_min, head_max = envelope_vs_chainage(head_2d)
    assert head_min == pytest.approx([5.0, 10.0])
    assert head_max == pytest.approx([15.0, 25.0])

    head_min_point = profile_point_extrema(time_s, chainage_ft, head_2d, find_min=True)
    assert head_min_point["value"] == pytest.approx(5.0)
    assert head_min_point["time_s"] == pytest.approx(1.0)
    assert head_min_point["chainage_ft"] == pytest.approx(0.0)

    head_max_point = profile_point_extrema(time_s, chainage_ft, head_2d, find_min=False)
    assert head_max_point["value"] == pytest.approx(25.0)
    assert head_max_point["time_s"] == pytest.approx(1.0)
    assert head_max_point["chainage_ft"] == pytest.approx(100.0)


def test_summarize_study_chainage_envelope_from_profiles():
    time_s = np.array([0.0, 1.0, 2.0])
    chainage_ft = np.array([0.0, 100.0])
    head_2d = np.array([[10.0, 20.0], [5.0, 25.0], [15.0, 10.0]])
    pressure_2d = np.array([[40.0, 30.0], [35.0, 45.0], [42.0, 28.0]])
    velocity_2d = np.array([[1.0, 2.0], [0.5, 3.0], [1.5, 1.0]])

    summary = summarize_study(
        {
            "time": time_s,
            "node_head": {},
            "pipe_flow_gpm": {"P1": np.array([100.0, 80.0, 90.0])},
            "pipe_profile_chainage_ft": {"P1": chainage_ft},
            "pipe_profile_head": {"P1": head_2d},
            "pipe_profile_pressure": {"P1": pressure_2d},
            "pipe_profile_velocity_fps": {"P1": velocity_2d},
        },
        dt_s=1.0,
    )

    envelope = summary["pipes"]["P1"]["chainage_envelope"]
    assert envelope["chainage_ft"] == pytest.approx([0.0, 100.0])
    assert envelope["head_min_ft"] == pytest.approx([5.0, 10.0])
    assert envelope["head_max_ft"] == pytest.approx([15.0, 25.0])
    assert envelope["pressure_min_psi"] == pytest.approx([35.0, 28.0])
    assert envelope["pressure_max_psi"] == pytest.approx([42.0, 45.0])
    assert envelope["velocity_min_fps"] == pytest.approx([0.5, 1.0])
    assert envelope["velocity_max_fps"] == pytest.approx([1.5, 3.0])

    peaks = summary["pipes"]["P1"]["profile_peak"]
    assert peaks["head_min"]["value"] == pytest.approx(5.0)
    assert peaks["pressure_max"]["chainage_ft"] == pytest.approx(100.0)

    si = summarize_study_si(
        {
            "time": time_s,
            "node_head": {},
            "pipe_flow_gpm": {"P1": np.array([100.0, 80.0, 90.0])},
            "pipe_profile_chainage_ft": {"P1": chainage_ft},
            "pipe_profile_head": {"P1": head_2d},
            "pipe_profile_pressure": {"P1": pressure_2d},
            "pipe_profile_velocity_fps": {"P1": velocity_2d},
        },
        dt_s=1.0,
    )
    si_envelope = si["pipes"]["P1"]["chainage_envelope"]
    assert si_envelope["chainage_m"] == pytest.approx([0.0, 100.0 * m.FT_TO_M])
    assert si_envelope["head_min_m"] == pytest.approx([5.0 * m.FT_TO_M, 10.0 * m.FT_TO_M])
    assert si_envelope["pressure_max_kpa"] == pytest.approx([42.0 * m.PSI_TO_KPA, 45.0 * m.PSI_TO_KPA])
    assert si["pipes"]["P1"]["profile_peak"]["head_min"]["chainage_m"] == pytest.approx(0.0)


def test_summarize_study_chainage_envelope_on_solver_profiles():
    solver = m.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", head=150.0))
    solver.add_node(_node("R2", "PressureBoundary", head=0.0))
    solver.add_pipe(
        _pipe("P1", "R1", "R2", length=3000.0, diameter=12.0, roughness=130.0, flow_gpm=500.0)
    )
    results = solver.run(total_time=0.2, dt=0.01, record_pipe_profiles=True)
    summary = summarize_study(results)

    assert "chainage_envelope" in summary["pipes"]["P1"]
    envelope = summary["pipes"]["P1"]["chainage_envelope"]
    chainage = np.asarray(envelope["chainage_ft"])
    head_min = np.asarray(envelope["head_min_ft"])
    head_max = np.asarray(envelope["head_max_ft"])

    assert chainage.size > 2
    assert head_min.shape == chainage.shape
    assert head_max.shape == chainage.shape
    assert np.all(head_min <= head_max)

    head_profile = np.asarray(results["pipe_profile_head"]["P1"])
    np.testing.assert_allclose(head_min, np.min(head_profile, axis=0))
    np.testing.assert_allclose(head_max, np.max(head_profile, axis=0))

    peaks = summary["pipes"]["P1"]["profile_peak"]
    assert peaks["head_min"]["value"] == pytest.approx(np.min(head_profile))
    assert peaks["head_max"]["value"] == pytest.approx(np.max(head_profile))


def test_summarize_study_chainage_only_without_head_or_flow():
    summary = summarize_study(
        {
            "time": np.array([0.0, 1.0]),
            "node_head": {},
            "pipe_profile_chainage_ft": {"P1": np.array([0.0, 100.0])},
        },
        dt_s=1.0,
    )
    assert "P1" in summary["pipes"]
    assert summary["pipes"]["P1"]["chainage_envelope"]["chainage_ft"] == pytest.approx([0.0, 100.0])
    assert "head_min_ft" not in summary["pipes"]["P1"]["chainage_envelope"]
    assert "profile_peak" not in summary["pipes"]["P1"]


def test_study_summary_to_si_converts_profile_peaks_and_partial_envelope():
    us = summarize_study(
        {
            "time": np.array([0.0, 1.0]),
            "node_head": {},
            "pipe_flow_gpm": {"P1": np.array([100.0, 80.0])},
            "pipe_profile_chainage_ft": {"P1": np.array([0.0, 100.0])},
            "pipe_profile_head": {"P1": np.array([[10.0, 20.0], [5.0, 25.0]])},
            "pipe_profile_pressure": {"P1": np.array([[40.0, 30.0], [35.0, 45.0]])},
        },
        dt_s=1.0,
    )
    si = study_summary_to_si(us)
    assert si["pipes"]["P1"]["chainage_envelope"]["head_min_m"] == pytest.approx(
        [5.0 * m.FT_TO_M, 20.0 * m.FT_TO_M]
    )
    assert si["pipes"]["P1"]["profile_peak"]["pressure_max"]["chainage_m"] == pytest.approx(100.0 * m.FT_TO_M)
    assert "velocity_min_m_s" not in si["pipes"]["P1"]["chainage_envelope"]


def test_summarize_study_without_profiles_omits_chainage_envelope():
    summary = summarize_study(
        {
            "time": np.array([0.0, 0.01]),
            "node_head": {"J1": np.array([100.0, 90.0])},
            "pipe_flow_gpm": {"P1": np.array([100.0, 80.0])},
        },
        dt_s=0.01,
    )
    assert "chainage_envelope" not in summary["pipes"]["P1"]
    assert "profile_peak" not in summary["pipes"]["P1"]


def test_summarize_study_grid_scaling_without_pipe_flow() -> None:
    """Grid-scaling metadata attaches even when pipe_flow_gpm is absent."""
    summary = summarize_study(
        {
            "time": np.array([0.0, 0.01]),
            "node_head": {"R1": np.array([100.0, 100.0])},
            "pipe_wave_speed_design_fps": {"P1": 4000.0},
            "pipe_wave_speed_adjusted_fps": {"P1": 4000.0},
            "pipe_distortion_pct": {"P1": 0.0},
            "pipe_num_segments": {"P1": 100},
        },
        dt_s=0.01,
    )
    pipe = summary["pipes"]["P1"]
    assert pipe["wave_speed_design_fps"] == pytest.approx(4000.0)
    assert pipe["wave_speed_adjusted_fps"] == pytest.approx(4000.0)
    assert pipe["distortion_pct"] == pytest.approx(0.0)
    assert pipe["num_segments"] == 100
    assert "flow_gpm" not in pipe


def test_summarize_study_grid_scaling_includes_dx_and_courant() -> None:
    summary = summarize_study(
        {
            "time": np.array([0.0, 0.01]),
            "node_head": {"R1": np.array([100.0, 100.0])},
            "pipe_wave_speed_design_fps": {"P1": 4000.0},
            "pipe_wave_speed_adjusted_fps": {"P1": 4000.0},
            "pipe_distortion_pct": {"P1": 0.0},
            "pipe_num_segments": {"P1": 100},
            "pipe_dx_ft": {"P1": 40.0},
            "pipe_courant_number": {"P1": 1.0},
        },
        dt_s=0.01,
    )
    pipe = summary["pipes"]["P1"]
    assert pipe["dx_ft"] == pytest.approx(40.0)
    assert pipe["courant_number"] == pytest.approx(1.0)


def test_summarize_study_with_acceptance_limits():
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 1, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    # Test passed max_pressure, min_pressure, allow_cavitation, max_cavitation_duration_s
    summary = summarize_study(
        results,
        dt_s=0.01,
        max_pressure=50.0,
        min_pressure=30.0,
        allow_cavitation=True,
        max_cavitation_duration_s=0.05,
    )
    assert "acceptance" in summary
    assert summary["acceptance"]["passed"] is True

    # Test failed min_pressure
    summary_failed_min = summarize_study(results, dt_s=0.01, min_pressure=40.0)
    assert summary_failed_min["acceptance"]["passed"] is False

    # Test failed cavitation duration
    summary_failed_cav = summarize_study(
        results,
        dt_s=0.01,
        allow_cavitation=True,
        max_cavitation_duration_s=0.005,
    )
    assert summary_failed_cav["acceptance"]["passed"] is False

    # Test failed max_pressure
    summary_failed = summarize_study(
        results,
        dt_s=0.01,
        max_pressure=40.0,
        allow_cavitation=True,
        max_cavitation_duration_s=0.05,
    )
    assert "acceptance" in summary_failed
    assert summary_failed["acceptance"]["passed"] is False
    assert len(summary_failed["acceptance"]["violations"]) == 1
    assert summary_failed["acceptance"]["violations"][0]["check"] == "max_pressure"


def test_summarize_study_si_with_acceptance_limits():
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 1, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    # Test passed max_pressure, min_pressure, allow_cavitation, max_cavitation_duration_s in SI
    summary = summarize_study_si(
        results,
        dt_s=0.01,
        max_pressure=350.0,
        min_pressure=200.0,
        allow_cavitation=True,
        max_cavitation_duration_s=0.05,
    )
    assert "acceptance" in summary
    assert summary["acceptance"]["passed"] is True
    assert summary["acceptance"]["is_si"] is True

    # Test failed min_pressure in SI
    summary_failed_min = summarize_study_si(results, dt_s=0.01, min_pressure=280.0)
    assert summary_failed_min["acceptance"]["passed"] is False

    # Test failed cavitation duration in SI
    summary_failed_cav = summarize_study_si(
        results,
        dt_s=0.01,
        allow_cavitation=True,
        max_cavitation_duration_s=0.005,
    )
    assert summary_failed_cav["acceptance"]["passed"] is False

    # Test failed max_pressure in kPa
    summary_failed = summarize_study_si(
        results,
        dt_s=0.01,
        max_pressure=250.0,
        allow_cavitation=True,
        max_cavitation_duration_s=0.05,
    )
    assert "acceptance" in summary_failed
    assert summary_failed["acceptance"]["passed"] is False
    assert summary_failed["acceptance"]["violations"][0]["check"] == "max_pressure"


def test_study_summary_to_si_converts_acceptance():
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 0, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    # Run US checks that will fail (actual max 43.0 psi, limit 40.0 psi)
    summary_us = summarize_study(results, dt_s=0.01, max_pressure=40.0, min_pressure=10.0)
    # Convert to SI
    summary_si = study_summary_to_si(summary_us)

    assert "acceptance" in summary_si
    acc_si = summary_si["acceptance"]
    assert acc_si["is_si"] is True
    assert acc_si["passed"] is False
    assert len(acc_si["violations"]) == 1

    v = acc_si["violations"][0]
    assert v["check"] == "max_pressure"
    assert v["limit"] == pytest.approx(40.0 * m.PSI_TO_KPA)
    assert v["actual"] == pytest.approx(43.0 * m.PSI_TO_KPA)
    assert "kPa" in v["message"]

    # Also test subatmospheric/min pressure conversion
    summary_us_min = summarize_study(results, dt_s=0.01, min_pressure=45.0)
    summary_si_min = study_summary_to_si(summary_us_min)
    v_min = summary_si_min["acceptance"]["violations"][0]
    assert v_min["check"] == "min_pressure"
    assert v_min["limit"] == pytest.approx(45.0 * m.PSI_TO_KPA)
    assert v_min["actual"] == pytest.approx(39.0 * m.PSI_TO_KPA)
    assert "subatmospheric minimum pressure violation" in v_min["message"]
    assert "kPa" in v_min["message"]


def test_format_study_table_with_acceptance():
    time_s = np.array([0.0, 0.01, 0.02])
    results = {
        "time": time_s,
        "node_head": {"J1": np.array([100.0, 90.0, 95.0])},
        "node_pressure": {"J1": np.array([43.0, 39.0, 41.0])},
        "node_cavitation": {"J1": np.array([0, 0, 0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, -20.0, 50.0])},
    }
    # US
    summary_us = summarize_study(results, dt_s=0.01, max_pressure=40.0)
    table_us = format_study_table(summary_us)
    assert "ENGINEERING SURGE ANALYSIS ACCEPTANCE REPORT" in table_us
    assert "FAILED" in table_us

    # SI
    summary_si = summarize_study_si(results, dt_s=0.01, max_pressure=250.0)
    table_si = format_study_table_si(summary_si)
    assert "ENGINEERING SURGE ANALYSIS ACCEPTANCE REPORT" in table_si
    assert "FAILED" in table_si


def test_segment_transient_events_us_si_gap_merge_and_edge_cases():
    with pytest.raises(ValueError, match="merge_gap_s"):
        segment_transient_events({"time": np.array([0.0])}, merge_gap_s=-0.1)

    assert segment_transient_events({"time": np.array([])}) == []

    t = np.array([0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6])
    results = {
        "time": t,
        "node_pressure": {
            "J1": np.array([50.0, 120.0, 80.0, 130.0, -5.0, -15.0, 40.0]),
            "J_BAD_LEN": np.array([1.0, 2.0]),
        },
        "node_cavitation": {
            "J_CAV_ONLY": np.array([0, 0, 1, 1, 0, 0, 0]),
            "J_CAV_BAD": np.array([1]),
        },
        "pipe_flow_gpm": {
            "P1": np.array([100.0, 50.0, -30.0, -60.0, 20.0, 40.0, 80.0]),
            "P_ZERO": np.array([0.0, 0.0, -10.0, 5.0, 0.0, 0.0, 0.0]),
            "P_NEG": np.array([-50.0, -10.0, 25.0, -15.0, -30.0, -40.0, -50.0]),
            "P_BAD": np.array([1.0]),
        },
    }
    unmerged = segment_transient_events(
        results,
        max_pressure=100.0,
        min_pressure=0.0,
        vapor_pressure=-14.0,
    )
    over_unmerged = [e for e in unmerged if e["event_type"] == "overpressure"]
    assert len(over_unmerged) == 2
    assert over_unmerged[0]["peak_value"] == pytest.approx(120.0)
    assert over_unmerged[1]["peak_value"] == pytest.approx(130.0)

    cav_events = [e for e in unmerged if e["event_type"] == "cavitation"]
    assert {e["element_id"] for e in cav_events} == {"J1", "J_CAV_ONLY"}

    rev_by_pipe = {
        e["element_id"]: e for e in unmerged if e["event_type"] == "flow_reversal"
    }
    assert set(rev_by_pipe.keys()) == {"P1", "P_ZERO", "P_NEG"}
    assert rev_by_pipe["P1"]["peak_value"] == pytest.approx(-60.0)
    assert rev_by_pipe["P_NEG"]["peak_value"] == pytest.approx(25.0)

    merged = segment_transient_events(
        results,
        max_pressure=100.0,
        min_pressure=0.0,
        merge_gap_s=0.25,
    )
    over_merged = [e for e in merged if e["event_type"] == "overpressure"]
    assert len(over_merged) == 1
    assert over_merged[0]["start_time_s"] == pytest.approx(0.1)
    assert over_merged[0]["end_time_s"] == pytest.approx(0.3)
    assert over_merged[0]["peak_value"] == pytest.approx(130.0)
    assert over_merged[0]["step_count"] == 2

    # SI auto-detection
    si_results = {
        "time": np.array([0.0, 0.5, 1.0]),
        "node_pressure_kpa": {"J1": np.array([300.0, 900.0, -20.0])},
        "pipe_flow_m3s": {"P1": np.array([0.2, -0.05, 0.1])},
    }
    si_events = segment_transient_events(
        si_results, max_pressure=800.0, min_pressure=0.0, unit_system="auto"
    )
    assert {e["event_type"] for e in si_events} == {
        "overpressure",
        "subatmospheric",
        "flow_reversal",
    }
    assert all(
        e["units"] == ("m3/s" if e["element_kind"] == "pipe" else "kPa")
        for e in si_events
    )


def test_format_study_report_and_export_package_us_and_si(tmp_path: Path):
    assert _detect_summary_unit_system({"nodes": {}, "pipes": {"P1": {"flow_m3s": {}}}}) == "si"
    assert _detect_summary_unit_system({"nodes": {}, "pipes": {}}) == "us"

    t = np.array([0.0, 0.05, 0.10, 0.15])
    us_results = {
        "time": t,
        "node_head": {"J1": np.array([120.0, 260.0, 80.0, 110.0])},
        "node_pressure": {"J1": np.array([52.0, 112.0, -5.0, 48.0])},
        "node_cavitation": {"J1": np.array([0, 0, 1, 0])},
        "pipe_flow_gpm": {"P1": np.array([250.0, 100.0, -40.0, 120.0])},
    }
    us_summary = summarize_study(us_results, max_pressure=100.0)
    us_events = segment_transient_events(us_results, max_pressure=100.0, min_pressure=0.0)
    md = format_study_report(us_summary, events=us_events, title="Test US Study")
    assert "# Test US Study" in md
    assert "Acceptance Screening" in md
    assert "FAIL" in md
    assert "overpressure" in md

    md_empty_events = format_study_report(us_summary, events=[])
    assert "No transient excursion events detected." in md_empty_events

    pkg_us = export_study_package(
        tmp_path / "pkg_us",
        us_results,
        max_pressure=100.0,
        min_pressure=0.0,
        include_plots=True,
    )
    assert set(pkg_us.keys()) >= {
        "nodes",
        "pipes",
        "meta",
        "events",
        "report",
        "manifest",
        "pressure_envelope_plot",
        "node_time_histories_plot",
    }
    for p in pkg_us.values():
        assert p.exists() and p.stat().st_size > 0
    manifest = json.loads(pkg_us["manifest"].read_text(encoding="utf-8"))
    assert manifest["unit_system"] == "us"
    assert manifest["event_count"] == len(us_events)

    # SI results directly (already converted to SI keys)
    si_results = {
        "time": t,
        "node_head_m": {"J1": np.array([35.0, 75.0, 25.0, 33.0])},
        "node_pressure_kpa": {"J1": np.array([340.0, 720.0, -15.0, 320.0])},
        "node_cavitation": {"J1": np.array([0, 0, 1, 0])},
        "pipe_flow_m3s": {"P1": np.array([0.05, 0.02, -0.01, 0.03])},
    }
    pkg_si = export_study_package(
        tmp_path / "pkg_si",
        si_results,
        max_pressure=650.0,
        min_pressure=0.0,
        include_plots=False,
    )
    assert pkg_si["nodes"].name == "node_envelopes_si.csv"
    assert "SI" in pkg_si["report"].read_text(encoding="utf-8")

    # SI export requested from US solver results, plus explicit precomputed summary/events + no-excursion case
    pkg_si_from_us = export_study_package(
        tmp_path / "pkg_si_from_us",
        us_results,
        unit_system="si",
    )
    assert pkg_si_from_us["nodes"].name == "node_envelopes_si.csv"

    pkg_precomputed = export_study_package(
        tmp_path / "pkg_pre",
        us_results,
        summary=us_summary,
        events=us_events,
    )
    assert pkg_precomputed["report"].exists()

    steady = {
        "time": t,
        "node_pressure": {"J1": np.array([50.0, 50.0, 50.0, 50.0])},
        "pipe_flow_gpm": {"P1": np.array([100.0, 100.0, 100.0, 100.0])},
    }
    assert segment_transient_events(steady, max_pressure=100.0, min_pressure=0.0) == []


def test_plotting_helpers_chainage_nodes_and_missing_matplotlib(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import matplotlib.pyplot as plt

    t = np.array([0.0, 0.1, 0.2])
    us_results = {
        "time": t,
        "node_head": {"J1": np.array([100.0, 140.0, 90.0])},
        "node_pressure": {"J1": np.array([43.0, 60.0, 39.0])},
        "pipe_flow_gpm": {"P1": np.array([200.0, 150.0, 180.0])},
        "pipe_profile_chainage_ft": {"P1": np.array([0.0, 100.0, 200.0])},
        "pipe_profile_head": {
            "P1": np.array([[100.0, 95.0, 90.0], [140.0, 130.0, 120.0], [90.0, 85.0, 80.0]])
        },
        "pipe_profile_pressure": {
            "P1": np.array([[43.0, 41.0, 39.0], [60.0, 56.0, 52.0], [39.0, 37.0, 35.0]])
        },
    }
    summary = summarize_study(us_results)

    # Pipe chainage envelope (pressure) + existing ax + save_path
    fig_ext, ax_ext = plt.subplots()
    out_pipe = tmp_path / "pipe_env.png"
    fig_ret, ax_ret = plot_pressure_envelope(
        summary, pipe_id="P1", max_limit=65.0, min_limit=10.0, ax=ax_ext, save_path=out_pipe
    )
    assert fig_ret is fig_ext and ax_ret is ax_ext
    assert out_pipe.exists() and out_pipe.stat().st_size > 0
    plt.close(fig_ext)

    # Pipe chainage head-only fallback
    summary_head_only = summarize_study(
        {
            "time": t,
            "node_head": {"J1": np.array([100.0, 140.0, 90.0])},
            "pipe_flow_gpm": {"P1": np.array([200.0, 150.0, 180.0])},
            "pipe_profile_chainage_ft": {"P1": np.array([0.0, 100.0])},
            "pipe_profile_head": {
                "P1": np.array([[100.0, 95.0], [140.0, 130.0], [90.0, 85.0]])
            },
        }
    )
    fig_h, ax_h = plot_pressure_envelope(summary_head_only, pipe_id="P1")
    assert "Head" in ax_h.get_ylabel()
    plt.close(fig_h)

    with pytest.raises(KeyError, match="NO_PIPE"):
        plot_pressure_envelope(summary, pipe_id="NO_PIPE")

    # Node time histories (head + custom ax + unknown node)
    fig_t, ax_t = plt.subplots()
    fig_t2, _ = plot_node_time_histories(
        us_results, node_ids=["J1"], quantity="head", max_limit=150.0, min_limit=80.0, ax=ax_t
    )
    assert fig_t2 is fig_t
    plt.close(fig_t)

    with pytest.raises(KeyError, match="MISSING"):
        plot_node_time_histories(us_results, node_ids=["MISSING"])

    # Missing matplotlib raises clear ImportError
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("matplotlib"):
            raise ImportError("no matplotlib")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match="matplotlib is required"):
        plot_pressure_envelope(summary)
