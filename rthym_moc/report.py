# Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
# SPDX-License-Identifier: MIT
"""Engineering summaries and export helpers for MOCSolver results."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, TypedDict

import numpy as np

from . import PSI_TO_FT
from .acceptance import (
    CheckResults,
    ViolationDetail,
    format_acceptance_report,
    run_acceptance_checks,
)
from .units import (
    FT_TO_M,
    FTS_TO_MS,
    GPM_TO_M3S,
    PSI_TO_KPA,
    length_m_to_ft,
    pressure_psi_to_kpa,
)


class Extrema(TypedDict):
    min: float
    min_time_s: float
    max: float
    max_time_s: float


class CavitationSummary(TypedDict):
    occurred: bool
    first_time_s: float | None
    steps: int
    duration_s: float


class NodeStudySummary(TypedDict, total=False):
    head_ft: Extrema
    pressure_psi: Extrema
    cavitation: CavitationSummary


class ProfilePointExtrema(TypedDict):
    value: float
    time_s: float
    chainage_ft: float


class ChainageEnvelope(TypedDict, total=False):
    chainage_ft: list[float]
    head_min_ft: list[float]
    head_max_ft: list[float]
    pressure_min_psi: list[float]
    pressure_max_psi: list[float]
    velocity_min_fps: list[float]
    velocity_max_fps: list[float]


class ProfilePeakSummary(TypedDict, total=False):
    head_min: ProfilePointExtrema
    head_max: ProfilePointExtrema
    pressure_min: ProfilePointExtrema
    pressure_max: ProfilePointExtrema
    velocity_min: ProfilePointExtrema
    velocity_max: ProfilePointExtrema


class PipeStudySummary(TypedDict, total=False):
    flow_gpm: Extrema
    chainage_envelope: ChainageEnvelope
    profile_peak: ProfilePeakSummary
    wave_speed_design_fps: float
    wave_speed_adjusted_fps: float
    distortion_pct: float
    num_segments: int
    dx_ft: float
    courant_number: float


class StudySummary(TypedDict, total=False):
    meta: dict[str, float | int]
    nodes: dict[str, NodeStudySummary]
    pipes: dict[str, PipeStudySummary]
    acceptance: CheckResults


class NodeStudySummarySI(TypedDict, total=False):
    head_m: Extrema
    pressure_kpa: Extrema
    cavitation: CavitationSummary


class ProfilePointExtremaSI(TypedDict):
    value: float
    time_s: float
    chainage_m: float


class ChainageEnvelopeSI(TypedDict, total=False):
    chainage_m: list[float]
    head_min_m: list[float]
    head_max_m: list[float]
    pressure_min_kpa: list[float]
    pressure_max_kpa: list[float]
    velocity_min_m_s: list[float]
    velocity_max_m_s: list[float]


class ProfilePeakSummarySI(TypedDict, total=False):
    head_min: ProfilePointExtremaSI
    head_max: ProfilePointExtremaSI
    pressure_min: ProfilePointExtremaSI
    pressure_max: ProfilePointExtremaSI
    velocity_min: ProfilePointExtremaSI
    velocity_max: ProfilePointExtremaSI


class PipeStudySummarySI(TypedDict, total=False):
    flow_m3s: Extrema
    chainage_envelope: ChainageEnvelopeSI
    profile_peak: ProfilePeakSummarySI
    wave_speed_design_m_s: float
    wave_speed_adjusted_m_s: float
    distortion_pct: float
    num_segments: int


class StudySummarySI(TypedDict, total=False):
    meta: dict[str, float | int]
    nodes: dict[str, NodeStudySummarySI]
    pipes: dict[str, PipeStudySummarySI]
    acceptance: CheckResults


class TransientEvent(TypedDict):
    event_type: Literal["overpressure", "subatmospheric", "cavitation", "flow_reversal"]
    element_id: str
    element_kind: Literal["node", "pipe"]
    start_time_s: float
    end_time_s: float
    duration_s: float
    peak_value: float
    peak_time_s: float
    threshold: float
    units: str
    step_count: int


def _as_time(results: Mapping[str, Any]) -> np.ndarray:
    return np.asarray(results["time"], dtype=float)


def _infer_dt(time_s: np.ndarray) -> float:
    if time_s.size < 2:
        return 0.0
    diffs = np.diff(time_s)
    positive = diffs[diffs > 0.0]
    if positive.size == 0:
        return 0.0
    return float(np.median(positive))


def series_extrema(time_s: np.ndarray, values: np.ndarray) -> Extrema:
    """Return min/max values and the times at which they occur."""
    y = np.asarray(values, dtype=float)
    t = np.asarray(time_s, dtype=float)
    if y.size == 0:
        return Extrema(min=float("nan"), min_time_s=float("nan"), max=float("nan"), max_time_s=float("nan"))
    i_min = int(np.argmin(y))
    i_max = int(np.argmax(y))
    return Extrema(
        min=float(y[i_min]),
        min_time_s=float(t[i_min]),
        max=float(y[i_max]),
        max_time_s=float(t[i_max]),
    )


def profile_point_extrema(
    time_s: np.ndarray,
    chainage_ft: np.ndarray,
    values_2d: np.ndarray,
    *,
    find_min: bool,
) -> ProfilePointExtrema:
    """Return the global min or max over a (time, chainage) profile grid."""
    arr = np.asarray(values_2d, dtype=float)
    x = np.asarray(chainage_ft, dtype=float)
    t = np.asarray(time_s, dtype=float)
    if arr.size == 0 or x.size == 0 or t.size == 0:
        return ProfilePointExtrema(value=float("nan"), time_s=float("nan"), chainage_ft=float("nan"))
    flat_idx = int(np.argmin(arr) if find_min else np.argmax(arr))
    i_t, i_x = np.unravel_index(flat_idx, arr.shape)
    return ProfilePointExtrema(
        value=float(arr[i_t, i_x]),
        time_s=float(t[i_t]),
        chainage_ft=float(x[i_x]),
    )


def envelope_vs_chainage(values_2d: np.ndarray) -> tuple[list[float], list[float]]:
    """Return min/max over time at each chainage station."""
    arr = np.asarray(values_2d, dtype=float)
    if arr.size == 0:
        return [], []
    return np.min(arr, axis=0).tolist(), np.max(arr, axis=0).tolist()


def _summarize_pipe_profile(
    time_s: np.ndarray,
    chainage_ft: np.ndarray,
    head_2d: np.ndarray | None,
    pressure_2d: np.ndarray | None,
    velocity_2d: np.ndarray | None,
) -> tuple[ChainageEnvelope, ProfilePeakSummary]:
    envelope: ChainageEnvelope = {"chainage_ft": np.asarray(chainage_ft, dtype=float).tolist()}
    peaks: ProfilePeakSummary = {}

    if head_2d is not None:
        head_min, head_max = envelope_vs_chainage(head_2d)
        envelope["head_min_ft"] = head_min
        envelope["head_max_ft"] = head_max
        peaks["head_min"] = profile_point_extrema(time_s, chainage_ft, head_2d, find_min=True)
        peaks["head_max"] = profile_point_extrema(time_s, chainage_ft, head_2d, find_min=False)

    if pressure_2d is not None:
        pressure_min, pressure_max = envelope_vs_chainage(pressure_2d)
        envelope["pressure_min_psi"] = pressure_min
        envelope["pressure_max_psi"] = pressure_max
        peaks["pressure_min"] = profile_point_extrema(time_s, chainage_ft, pressure_2d, find_min=True)
        peaks["pressure_max"] = profile_point_extrema(time_s, chainage_ft, pressure_2d, find_min=False)

    if velocity_2d is not None:
        velocity_min, velocity_max = envelope_vs_chainage(velocity_2d)
        envelope["velocity_min_fps"] = velocity_min
        envelope["velocity_max_fps"] = velocity_max
        peaks["velocity_min"] = profile_point_extrema(time_s, chainage_ft, velocity_2d, find_min=True)
        peaks["velocity_max"] = profile_point_extrema(time_s, chainage_ft, velocity_2d, find_min=False)

    return envelope, peaks


def cavitation_summary(
    time_s: np.ndarray,
    flags: np.ndarray,
    *,
    dt_s: float | None = None,
) -> CavitationSummary:
    """Summarize cavitation flags (1 = at or below vapor pressure)."""
    t = np.asarray(time_s, dtype=float)
    f = np.asarray(flags, dtype=int)
    active = f > 0
    steps = int(active.sum())
    if steps == 0:
        return CavitationSummary(occurred=False, first_time_s=None, steps=0, duration_s=0.0)
    dt = _infer_dt(t) if dt_s is None else float(dt_s)
    first_idx = int(np.argmax(active))
    return CavitationSummary(
        occurred=True,
        first_time_s=float(t[first_idx]),
        steps=steps,
        duration_s=float(steps * dt),
    )


def _attach_pipe_grid_scaling(
    pipes_out: dict[str, PipeStudySummary],
    results: Mapping[str, Any],
) -> None:
    """Copy per-pipe Courant grid-scaling metadata into pipe summaries."""
    design = results.get("pipe_wave_speed_design_fps", {})
    adjusted = results.get("pipe_wave_speed_adjusted_fps", {})
    distortion = results.get("pipe_distortion_pct", {})
    num_segments = results.get("pipe_num_segments", {})
    dx_ft = results.get("pipe_dx_ft", {})
    courant = results.get("pipe_courant_number", {})
    for pipe_id in design:
        pid = str(pipe_id)
        if pid not in pipes_out:
            pipes_out[pid] = {}
        pipes_out[pid]["wave_speed_design_fps"] = float(design[pipe_id])
        pipes_out[pid]["wave_speed_adjusted_fps"] = float(adjusted[pipe_id])
        pipes_out[pid]["distortion_pct"] = float(distortion[pipe_id])
        if pipe_id in num_segments:
            pipes_out[pid]["num_segments"] = int(num_segments[pipe_id])
        if pipe_id in dx_ft:
            pipes_out[pid]["dx_ft"] = float(dx_ft[pipe_id])
        if pipe_id in courant:
            pipes_out[pid]["courant_number"] = float(courant[pipe_id])


def summarize_grid_report(report: Mapping[str, Any]) -> dict[str, dict[str, float | int]]:
    """Return a per-pipe table from ``get_grid_report()`` or compatible ``run()`` metadata."""
    design = report.get("pipe_wave_speed_design_fps", {})
    pipes: dict[str, dict[str, float | int]] = {}
    for pipe_id in design:
        pid = str(pipe_id)
        pipes[pid] = {
            "length_ft": float(report.get("pipe_length_ft", {}).get(pipe_id, 0.0)),
            "num_segments": int(report.get("pipe_num_segments", {}).get(pipe_id, 0)),
            "dx_ft": float(report.get("pipe_dx_ft", {}).get(pipe_id, 0.0)),
            "wave_speed_design_fps": float(design[pipe_id]),
            "wave_speed_adjusted_fps": float(
                report.get("pipe_wave_speed_adjusted_fps", {}).get(pipe_id, 0.0)
            ),
            "distortion_pct": float(report.get("pipe_distortion_pct", {}).get(pipe_id, 0.0)),
            "courant_number": float(report.get("pipe_courant_number", {}).get(pipe_id, 0.0)),
        }
    return pipes


def format_grid_report(report: Mapping[str, Any]) -> str:
    """Human-readable multi-line summary of ``get_grid_report()`` output."""
    dt = float(report.get("dt", 0.0))
    lines = [f"MOC grid report (dt = {dt:g} s)"]
    for pipe_id, row in summarize_grid_report(report).items():
        lines.append(
            f"  {pipe_id}: N={row['num_segments']}  dx={row['dx_ft']:.4f} ft  "
            f"a0={row['wave_speed_design_fps']:.2f} ft/s  "
            f"a_adj={row['wave_speed_adjusted_fps']:.2f} ft/s  "
            f"distortion={row['distortion_pct']:.4f}%  Cr={row['courant_number']:.6f}"
        )
    warning = str(report.get("distortion_warning", ""))
    if warning:
        lines.append(f"  WARNING: {warning}")
    return "\n".join(lines)


def summarize_study(
    results: Mapping[str, Any],
    *,
    dt_s: float | None = None,
    max_pressure: float | dict[str, float] | None = None,
    min_pressure: float | dict[str, float] | None = None,
    allow_cavitation: bool | None = None,
    max_cavitation_duration_s: float | None = None,
) -> StudySummary:
    """Build node/pipe envelopes and cavitation summaries from a ``run()`` result dict."""
    time_s = _as_time(results)
    dt = _infer_dt(time_s) if dt_s is None else float(dt_s)

    nodes_out: dict[str, NodeStudySummary] = {}
    for node_id, head_series in results.get("node_head", {}).items():
        entry: NodeStudySummary = {
            "head_ft": series_extrema(time_s, head_series),
        }
        if node_id in results.get("node_pressure", {}):
            entry["pressure_psi"] = series_extrema(time_s, results["node_pressure"][node_id])
        if node_id in results.get("node_cavitation", {}):
            entry["cavitation"] = cavitation_summary(
                time_s,
                results["node_cavitation"][node_id],
                dt_s=dt,
            )
        nodes_out[str(node_id)] = entry

    pipes_out: dict[str, PipeStudySummary] = {}
    for pipe_id, flow_series in results.get("pipe_flow_gpm", {}).items():
        pipes_out[str(pipe_id)] = {
            "flow_gpm": series_extrema(time_s, flow_series),
        }

    chainage_by_pipe = results.get("pipe_profile_chainage_ft", {})
    head_by_pipe = results.get("pipe_profile_head", {})
    pressure_by_pipe = results.get("pipe_profile_pressure", {})
    velocity_by_pipe = results.get("pipe_profile_velocity_fps", {})
    for pipe_id, chainage_series in chainage_by_pipe.items():
        pid = str(pipe_id)
        if pid not in pipes_out:
            pipes_out[pid] = {}
        pipe_entry: PipeStudySummary = pipes_out[pid]
        envelope, peaks = _summarize_pipe_profile(
            time_s,
            np.asarray(chainage_series, dtype=float),
            np.asarray(head_by_pipe[pipe_id], dtype=float) if pipe_id in head_by_pipe else None,
            np.asarray(pressure_by_pipe[pipe_id], dtype=float) if pipe_id in pressure_by_pipe else None,
            np.asarray(velocity_by_pipe[pipe_id], dtype=float) if pipe_id in velocity_by_pipe else None,
        )
        pipe_entry["chainage_envelope"] = envelope
        if peaks:
            pipe_entry["profile_peak"] = peaks

    _attach_pipe_grid_scaling(pipes_out, results)

    summary = StudySummary(
        meta={
            "duration_s": float(time_s[-1]) if time_s.size else 0.0,
            "num_steps": int(time_s.size),
            "dt_s": dt,
        },
        nodes=nodes_out,
        pipes=pipes_out,
    )

    if (
        max_pressure is not None
        or min_pressure is not None
        or allow_cavitation is not None
        or max_cavitation_duration_s is not None
    ):
        kwargs: dict[str, Any] = {}
        if max_pressure is not None:
            kwargs["max_pressure"] = max_pressure
        if min_pressure is not None:
            kwargs["min_pressure"] = min_pressure
        if allow_cavitation is not None:
            kwargs["allow_cavitation"] = allow_cavitation
        if max_cavitation_duration_s is not None:
            kwargs["max_cavitation_duration_s"] = max_cavitation_duration_s
        summary["acceptance"] = run_acceptance_checks(summary, **kwargs)

    return summary


def _scale_profile_point(point: ProfilePointExtrema, value_factor: float, chainage_factor: float) -> ProfilePointExtremaSI:
    return ProfilePointExtremaSI(
        value=point["value"] * value_factor,
        time_s=point["time_s"],
        chainage_m=point["chainage_ft"] * chainage_factor,
    )


def _chainage_envelope_to_si(envelope: ChainageEnvelope) -> ChainageEnvelopeSI:
    out: ChainageEnvelopeSI = {
        "chainage_m": [x * FT_TO_M for x in envelope["chainage_ft"]],
    }
    if "head_min_ft" in envelope:
        out["head_min_m"] = [v * FT_TO_M for v in envelope["head_min_ft"]]
    if "head_max_ft" in envelope:
        out["head_max_m"] = [v * FT_TO_M for v in envelope["head_max_ft"]]
    if "pressure_min_psi" in envelope:
        out["pressure_min_kpa"] = [v * PSI_TO_KPA for v in envelope["pressure_min_psi"]]
    if "pressure_max_psi" in envelope:
        out["pressure_max_kpa"] = [v * PSI_TO_KPA for v in envelope["pressure_max_psi"]]
    if "velocity_min_fps" in envelope:
        out["velocity_min_m_s"] = [v * FTS_TO_MS for v in envelope["velocity_min_fps"]]
    if "velocity_max_fps" in envelope:
        out["velocity_max_m_s"] = [v * FTS_TO_MS for v in envelope["velocity_max_fps"]]
    return out


def _profile_peak_to_si(peaks: ProfilePeakSummary) -> ProfilePeakSummarySI:
    out: ProfilePeakSummarySI = {}
    if "head_min" in peaks:
        out["head_min"] = _scale_profile_point(peaks["head_min"], FT_TO_M, FT_TO_M)
    if "head_max" in peaks:
        out["head_max"] = _scale_profile_point(peaks["head_max"], FT_TO_M, FT_TO_M)
    if "pressure_min" in peaks:
        out["pressure_min"] = _scale_profile_point(peaks["pressure_min"], PSI_TO_KPA, FT_TO_M)
    if "pressure_max" in peaks:
        out["pressure_max"] = _scale_profile_point(peaks["pressure_max"], PSI_TO_KPA, FT_TO_M)
    if "velocity_min" in peaks:
        out["velocity_min"] = _scale_profile_point(peaks["velocity_min"], FTS_TO_MS, FT_TO_M)
    if "velocity_max" in peaks:
        out["velocity_max"] = _scale_profile_point(peaks["velocity_max"], FTS_TO_MS, FT_TO_M)
    return out


def _scale_extrema(ext: Extrema, factor: float) -> Extrema:
    return Extrema(
        min=ext["min"] * factor,
        min_time_s=ext["min_time_s"],
        max=ext["max"] * factor,
        max_time_s=ext["max_time_s"],
    )


def study_summary_to_si(summary: StudySummary) -> StudySummarySI:
    """Convert a US-customary :class:`StudySummary` to SI keys and values."""

    nodes_out: dict[str, NodeStudySummarySI] = {}
    for node_id, node_row in summary["nodes"].items():
        entry: NodeStudySummarySI = {
            "head_m": _scale_extrema(node_row["head_ft"], FT_TO_M),
        }
        if "pressure_psi" in node_row:
            entry["pressure_kpa"] = _scale_extrema(node_row["pressure_psi"], PSI_TO_KPA)
        if "cavitation" in node_row:
            entry["cavitation"] = node_row["cavitation"]
        nodes_out[str(node_id)] = entry

    pipes_out: dict[str, PipeStudySummarySI] = {}
    for pipe_id, pipe_row in summary["pipes"].items():
        pipe_entry: PipeStudySummarySI = {}
        if "flow_gpm" in pipe_row:
            pipe_entry["flow_m3s"] = _scale_extrema(pipe_row["flow_gpm"], GPM_TO_M3S)
        if "chainage_envelope" in pipe_row:
            pipe_entry["chainage_envelope"] = _chainage_envelope_to_si(pipe_row["chainage_envelope"])
        if "profile_peak" in pipe_row:
            pipe_entry["profile_peak"] = _profile_peak_to_si(pipe_row["profile_peak"])
        if "wave_speed_design_fps" in pipe_row:
            pipe_entry["wave_speed_design_m_s"] = pipe_row["wave_speed_design_fps"] * FTS_TO_MS
            pipe_entry["wave_speed_adjusted_m_s"] = pipe_row["wave_speed_adjusted_fps"] * FTS_TO_MS
            pipe_entry["distortion_pct"] = pipe_row["distortion_pct"]
        if "num_segments" in pipe_row:
            pipe_entry["num_segments"] = pipe_row["num_segments"]
        pipes_out[str(pipe_id)] = pipe_entry

    si_summary = StudySummarySI(meta=dict(summary["meta"]), nodes=nodes_out, pipes=pipes_out)

    if "acceptance" in summary:
        acceptance = summary["acceptance"]
        violations_si: list[ViolationDetail] = []
        for v in acceptance["violations"]:
            v_si = dict(v)
            if v["check"] in ("max_pressure", "min_pressure"):
                limit_si = v["limit"] * PSI_TO_KPA if isinstance(v["limit"], (int, float)) else v["limit"]
                actual_si = v["actual"] * PSI_TO_KPA if isinstance(v["actual"], (int, float)) else v["actual"]
                v_si["limit"] = limit_si
                v_si["actual"] = actual_si
                unit = "kPa"
                time_str = f" at {v['time_s']:.2f} s" if v["time_s"] is not None else ""
                if v["check"] == "max_pressure":
                    v_si["message"] = (
                        f"Node '{v['node_id']}' maximum pressure violation. "
                        f"Limit: {limit_si:.2f} {unit}, "
                        f"Actual: {actual_si:.2f} {unit}{time_str}"
                    )
                else:
                    v_si["message"] = (
                        f"Node '{v['node_id']}' subatmospheric minimum pressure violation. "
                        f"Limit: {limit_si:.2f} {unit}, "
                        f"Actual: {actual_si:.2f} {unit}{time_str}"
                    )
            violations_si.append(v_si)  # type: ignore

        si_summary["acceptance"] = CheckResults(
            passed=acceptance["passed"],
            is_si=True,
            violations=violations_si,
        )

    return si_summary


def summarize_study_si(
    results: Mapping[str, Any],
    *,
    dt_s: float | None = None,
    max_pressure: float | dict[str, float] | None = None,
    min_pressure: float | dict[str, float] | None = None,
    allow_cavitation: bool | None = None,
    max_cavitation_duration_s: float | None = None,
) -> StudySummarySI:
    """Build node/pipe envelopes and cavitation summaries in SI units."""
    us_summary = summarize_study(results, dt_s=dt_s)
    si_summary = study_summary_to_si(us_summary)

    if (
        max_pressure is not None
        or min_pressure is not None
        or allow_cavitation is not None
        or max_cavitation_duration_s is not None
    ):
        kwargs: dict[str, Any] = {}
        if max_pressure is not None:
            kwargs["max_pressure"] = max_pressure
        if min_pressure is not None:
            kwargs["min_pressure"] = min_pressure
        if allow_cavitation is not None:
            kwargs["allow_cavitation"] = allow_cavitation
        if max_cavitation_duration_s is not None:
            kwargs["max_cavitation_duration_s"] = max_cavitation_duration_s
        si_summary["acceptance"] = run_acceptance_checks(si_summary, **kwargs)

    return si_summary


def format_study_table(summary: StudySummary) -> str:
    """Return a plain-text table suitable for logs or reports."""
    lines = [
        "Transient study summary",
        (f"  steps={summary['meta']['num_steps']}  "
        f"dt={summary['meta']['dt_s']:.4g} s  "
        f"duration={summary['meta']['duration_s']:.4g} s"),
        "",
        "Node envelopes:",
        (f"  {'ID':<20} {'H_min':>8} {'@t':>7} {'H_max':>8} {'@t':>7} "
        f"{'P_min':>8} {'P_max':>8} {'Cav_s':>7}"),
    ]
    for node_id, node_row in sorted(summary["nodes"].items()):
        h = node_row["head_ft"]
        p = node_row.get("pressure_psi")
        cav = node_row.get("cavitation")
        p_min = p["min"] if p else float("nan")
        p_max = p["max"] if p else float("nan")
        cav_d = cav["duration_s"] if cav and cav["occurred"] else 0.0
        lines.append(
            f"  {node_id:<20} {h['min']:8.2f} {h['min_time_s']:7.2f} "
            f"{h['max']:8.2f} {h['max_time_s']:7.2f} "
            f"{p_min:8.2f} {p_max:8.2f} {cav_d:7.2f}"
        )

    lines.extend(["", "Pipe flow peaks:", f"  {'ID':<20} {'Q_min':>10} {'@t':>7} {'Q_max':>10} {'@t':>7}"])
    for pipe_id, pipe_row in sorted(summary["pipes"].items()):
        q = pipe_row["flow_gpm"]
        lines.append(
            f"  {pipe_id:<20} {q['min']:10.1f} {q['min_time_s']:7.2f} "
            f"{q['max']:10.1f} {q['max_time_s']:7.2f}"
        )

    if "acceptance" in summary:
        lines.append("")
        lines.append(format_acceptance_report(summary["acceptance"]))

    return "\n".join(lines)


def format_study_table_si(summary: StudySummarySI) -> str:
    """Return a plain-text SI-unit table suitable for logs or reports."""
    lines = [
        "Transient study summary (SI)",
        (f"  steps={summary['meta']['num_steps']}  "
        f"dt={summary['meta']['dt_s']:.4g} s  "
        f"duration={summary['meta']['duration_s']:.4g} s"),
        "",
        "Node envelopes:",
        (f"  {'ID':<20} {'H_min':>8} {'@t':>7} {'H_max':>8} {'@t':>7} "
        f"{'P_min':>8} {'P_max':>8} {'Cav_s':>7}"),
        "  (head m, pressure kPa)",
    ]
    for node_id, node_row in sorted(summary["nodes"].items()):
        h = node_row["head_m"]
        p = node_row.get("pressure_kpa")
        cav = node_row.get("cavitation")
        p_min = p["min"] if p else float("nan")
        p_max = p["max"] if p else float("nan")
        cav_d = cav["duration_s"] if cav and cav["occurred"] else 0.0
        lines.append(
            f"  {node_id:<20} {h['min']:8.3f} {h['min_time_s']:7.2f} "
            f"{h['max']:8.3f} {h['max_time_s']:7.2f} "
            f"{p_min:8.2f} {p_max:8.2f} {cav_d:7.2f}"
        )

    lines.extend(
        ["", "Pipe flow peaks:", f"  {'ID':<20} {'Q_min':>12} {'@t':>7} {'Q_max':>12} {'@t':>7}", "  (m^3/s)"]
    )
    for pipe_id, pipe_row in sorted(summary["pipes"].items()):
        q = pipe_row["flow_m3s"]
        lines.append(
            f"  {pipe_id:<20} {q['min']:12.6f} {q['min_time_s']:7.2f} "
            f"{q['max']:12.6f} {q['max_time_s']:7.2f}"
        )

    if "acceptance" in summary:
        lines.append("")
        lines.append(format_acceptance_report(summary["acceptance"]))

    return "\n".join(lines)


def export_study_json(path: str | Path, summary: StudySummary | StudySummarySI) -> Path:
    """Write a study summary dict to JSON."""
    out = Path(path)
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


def export_study_csv_si(directory: str | Path, summary: StudySummarySI) -> dict[str, Path]:
    """Write SI node, pipe, and cavitation summary CSV files."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    nodes_path = out_dir / "node_envelopes_si.csv"
    with nodes_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "node_id",
                "head_min_m",
                "head_min_time_s",
                "head_max_m",
                "head_max_time_s",
                "pressure_min_kpa",
                "pressure_max_kpa",
                "cavitation_duration_s",
                "cavitation_first_time_s",
            ]
        )
        for node_id, node_row in sorted(summary["nodes"].items()):
            h = node_row["head_m"]
            p = node_row.get("pressure_kpa")
            cav = node_row.get("cavitation")
            writer.writerow(
                [
                    node_id,
                    h["min"],
                    h["min_time_s"],
                    h["max"],
                    h["max_time_s"],
                    p["min"] if p else "",
                    p["max"] if p else "",
                    cav["duration_s"] if cav else 0.0,
                    cav["first_time_s"] if cav and cav["first_time_s"] is not None else "",
                ]
            )
    written["nodes"] = nodes_path

    pipes_path = out_dir / "pipe_flow_envelopes_si.csv"
    with pipes_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "pipe_id",
                "flow_min_m3s",
                "flow_min_time_s",
                "flow_max_m3s",
                "flow_max_time_s",
            ]
        )
        for pipe_id, pipe_row in sorted(summary["pipes"].items()):
            q = pipe_row["flow_m3s"]
            writer.writerow(
                [pipe_id, q["min"], q["min_time_s"], q["max"], q["max_time_s"]]
            )
    written["pipes"] = pipes_path

    meta_path = out_dir / "study_meta_si.json"
    export_study_json(meta_path, summary)
    written["meta"] = meta_path
    return written


def export_study_csv(directory: str | Path, summary: StudySummary) -> dict[str, Path]:
    """Write node, pipe, and cavitation summary CSV files."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    nodes_path = out_dir / "node_envelopes.csv"
    with nodes_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "node_id",
                "head_min_ft",
                "head_min_time_s",
                "head_max_ft",
                "head_max_time_s",
                "pressure_min_psi",
                "pressure_max_psi",
                "cavitation_duration_s",
                "cavitation_first_time_s",
            ]
        )
        for node_id, node_row in sorted(summary["nodes"].items()):
            h = node_row["head_ft"]
            p = node_row.get("pressure_psi")
            cav = node_row.get("cavitation")
            writer.writerow(
                [
                    node_id,
                    h["min"],
                    h["min_time_s"],
                    h["max"],
                    h["max_time_s"],
                    p["min"] if p else "",
                    p["max"] if p else "",
                    cav["duration_s"] if cav else 0.0,
                    cav["first_time_s"] if cav and cav["first_time_s"] is not None else "",
                ]
            )
    written["nodes"] = nodes_path

    pipes_path = out_dir / "pipe_flow_envelopes.csv"
    with pipes_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "pipe_id",
                "flow_min_gpm",
                "flow_min_time_s",
                "flow_max_gpm",
                "flow_max_time_s",
            ]
        )
        for pipe_id, pipe_row in sorted(summary["pipes"].items()):
            q = pipe_row["flow_gpm"]
            writer.writerow(
                [pipe_id, q["min"], q["min_time_s"], q["max"], q["max_time_s"]]
            )
    written["pipes"] = pipes_path

    meta_path = out_dir / "study_meta.json"
    export_study_json(meta_path, summary)
    written["meta"] = meta_path
    return written


def head_to_pressure_psi(head_ft: float, elevation_ft: float) -> float:
    """Convert piezometric head (ft) to gauge pressure (psi) at *elevation_ft*."""
    return (head_ft - elevation_ft) / PSI_TO_FT


def head_to_pressure_kpa(head_m: float, elevation_m: float) -> float:
    """Convert piezometric head (m) to gauge pressure (kPa) at *elevation_m*."""
    return pressure_psi_to_kpa(
        head_to_pressure_psi(length_m_to_ft(head_m), length_m_to_ft(elevation_m))
    )


# ── Multi-event segmentation ──────────────────────────────────────────────────


def _detect_results_unit_system(
    results: Mapping[str, Any],
    unit_system: Literal["auto", "us", "si"],
) -> Literal["us", "si"]:
    if unit_system in ("us", "si"):
        return unit_system
    if (
        "node_pressure_kpa" in results
        or "node_head_m" in results
        or "pipe_flow_m3s" in results
    ):
        return "si"
    return "us"


def _detect_summary_unit_system(summary: Mapping[str, Any]) -> Literal["us", "si"]:
    nodes = summary.get("nodes", {})
    for row in nodes.values():
        if "head_m" in row or "pressure_kpa" in row:
            return "si"
        if "head_ft" in row or "pressure_psi" in row:
            return "us"
    pipes = summary.get("pipes", {})
    for row in pipes.values():
        if "flow_m3s" in row:
            return "si"
    return "us"


def _segment_mask(
    time_s: np.ndarray,
    values: np.ndarray,
    mask: np.ndarray,
    *,
    dt_s: float,
    merge_gap_s: float,
    pick_max: bool,
    event_type: Literal["overpressure", "subatmospheric", "cavitation", "flow_reversal"],
    element_id: str,
    element_kind: Literal["node", "pipe"],
    threshold: float,
    units: str,
) -> list[TransientEvent]:
    active_idx = np.flatnonzero(mask)
    if active_idx.size == 0:
        return []

    spans: list[tuple[int, int]] = []
    start = int(active_idx[0])
    prev = start
    for raw_i in active_idx[1:]:
        idx = int(raw_i)
        if idx == prev + 1 or (
            merge_gap_s > 0.0 and float(time_s[idx] - time_s[prev]) <= merge_gap_s
        ):
            prev = idx
        else:
            spans.append((start, prev))
            start = idx
            prev = idx
    spans.append((start, prev))

    events: list[TransientEvent] = []
    for s_idx, e_idx in spans:
        seg_mask = mask[s_idx : e_idx + 1]
        seg_vals = values[s_idx : e_idx + 1]
        seg_t = time_s[s_idx : e_idx + 1]
        active_rel = np.flatnonzero(seg_mask)
        sub_vals = seg_vals[active_rel]
        sub_t = seg_t[active_rel]
        best_pos = int(np.argmax(sub_vals)) if pick_max else int(np.argmin(sub_vals))
        step_count = int(active_rel.size)
        t_start = float(time_s[s_idx])
        t_end = float(time_s[e_idx])
        duration = max(t_end - t_start, step_count * dt_s) if dt_s > 0.0 else (t_end - t_start)
        events.append(
            {
                "event_type": event_type,
                "element_id": element_id,
                "element_kind": element_kind,
                "start_time_s": t_start,
                "end_time_s": t_end,
                "duration_s": float(duration),
                "peak_value": float(sub_vals[best_pos]),
                "peak_time_s": float(sub_t[best_pos]),
                "threshold": float(threshold),
                "units": units,
                "step_count": step_count,
            }
        )
    return events


def segment_transient_events(
    results: Mapping[str, Any],
    *,
    max_pressure: float | None = None,
    min_pressure: float | None = 0.0,
    vapor_pressure: float | None = None,
    detect_flow_reversal: bool = True,
    reversal_tol: float = 1e-6,
    merge_gap_s: float = 0.0,
    unit_system: Literal["auto", "us", "si"] = "auto",
) -> list[TransientEvent]:
    """Segment contiguous transient excursion events across nodes and pipes.

    Detects chronological events for:
    - ``"overpressure"``: node pressure exceeds ``max_pressure`` (when provided)
    - ``"subatmospheric"``: node pressure drops below ``min_pressure`` (default ``0.0``)
    - ``"cavitation"``: ``node_cavitation`` flag > 0 or pressure <= ``vapor_pressure``
    - ``"flow_reversal"``: pipe flow reverses sign relative to initial flow

    Supports both US (``psi`` / ``GPM``) and SI (``kPa`` / ``m3/s``) solver results.
    """
    if merge_gap_s < 0.0:
        raise ValueError("merge_gap_s must be >= 0")

    time_s = _as_time(results)
    if time_s.size == 0:
        return []
    dt_s = _infer_dt(time_s)
    sys_kind = _detect_results_unit_system(results, unit_system)
    p_key = "node_pressure_kpa" if sys_kind == "si" else "node_pressure"
    q_key = "pipe_flow_m3s" if sys_kind == "si" else "pipe_flow_gpm"
    p_units = "kPa" if sys_kind == "si" else "psi"
    q_units = "m3/s" if sys_kind == "si" else "GPM"

    events: list[TransientEvent] = []
    node_pressures: Mapping[str, Any] = results.get(p_key, {})
    node_cavs: Mapping[str, Any] = results.get("node_cavitation", {})

    for nid in sorted(node_pressures.keys()):
        p_arr = np.asarray(node_pressures[nid], dtype=float)
        if p_arr.size != time_s.size:
            continue
        if max_pressure is not None:
            events.extend(
                _segment_mask(
                    time_s,
                    p_arr,
                    p_arr > max_pressure,
                    dt_s=dt_s,
                    merge_gap_s=merge_gap_s,
                    pick_max=True,
                    event_type="overpressure",
                    element_id=nid,
                    element_kind="node",
                    threshold=max_pressure,
                    units=p_units,
                )
            )
        if min_pressure is not None:
            events.extend(
                _segment_mask(
                    time_s,
                    p_arr,
                    p_arr < min_pressure,
                    dt_s=dt_s,
                    merge_gap_s=merge_gap_s,
                    pick_max=False,
                    event_type="subatmospheric",
                    element_id=nid,
                    element_kind="node",
                    threshold=min_pressure,
                    units=p_units,
                )
            )
        if vapor_pressure is not None and nid not in node_cavs:
            events.extend(
                _segment_mask(
                    time_s,
                    p_arr,
                    p_arr <= vapor_pressure,
                    dt_s=dt_s,
                    merge_gap_s=merge_gap_s,
                    pick_max=False,
                    event_type="cavitation",
                    element_id=nid,
                    element_kind="node",
                    threshold=vapor_pressure,
                    units=p_units,
                )
            )

    for nid in sorted(node_cavs.keys()):
        cav_arr = np.asarray(node_cavs[nid], dtype=float)
        if cav_arr.size != time_s.size:
            continue
        p_arr = (
            np.asarray(node_pressures[nid], dtype=float)
            if nid in node_pressures
            else np.zeros_like(time_s)
        )
        thr = vapor_pressure if vapor_pressure is not None else 0.0
        events.extend(
            _segment_mask(
                time_s,
                p_arr,
                cav_arr > 0.0,
                dt_s=dt_s,
                merge_gap_s=merge_gap_s,
                pick_max=False,
                event_type="cavitation",
                element_id=nid,
                element_kind="node",
                threshold=thr,
                units=p_units,
            )
        )

    if detect_flow_reversal:
        pipe_flows: Mapping[str, Any] = results.get(q_key, {})
        for pid in sorted(pipe_flows.keys()):
            q_arr = np.asarray(pipe_flows[pid], dtype=float)
            if q_arr.size != time_s.size:
                continue
            q0 = float(q_arr[0])
            if abs(q0) > reversal_tol:
                rev_mask = (q_arr * q0) < -reversal_tol * abs(q0)
                pick_max = q0 < 0.0
            else:
                rev_mask = q_arr < -reversal_tol
                pick_max = False
            events.extend(
                _segment_mask(
                    time_s,
                    q_arr,
                    rev_mask,
                    dt_s=dt_s,
                    merge_gap_s=merge_gap_s,
                    pick_max=pick_max,
                    event_type="flow_reversal",
                    element_id=pid,
                    element_kind="pipe",
                    threshold=0.0,
                    units=q_units,
                )
            )

    events.sort(key=lambda e: (e["start_time_s"], e["event_type"], e["element_id"]))
    return events


# ── Markdown report & self-contained study package export ─────────────────────


def format_study_report(
    summary: StudySummary | StudySummarySI,
    *,
    events: Sequence[TransientEvent] | None = None,
    title: str = "R-THYM Transient Study Report",
) -> str:
    """Format a client-ready Markdown engineering report for a US or SI study summary."""
    sys_kind = _detect_summary_unit_system(summary)
    is_si = sys_kind == "si"
    h_key = "head_m" if is_si else "head_ft"
    p_key = "pressure_kpa" if is_si else "pressure_psi"
    q_key = "flow_m3s" if is_si else "flow_gpm"
    h_u = "m" if is_si else "ft"
    p_u = "kPa" if is_si else "psi"
    q_u = "m3/s" if is_si else "GPM"

    meta = summary.get("meta", {})
    duration_s = float(meta.get("duration_s", meta.get("t_end_s", 0.0)))
    lines = [
        f"# {title}",
        "",
        "## Simulation Overview",
        "",
        f"- **Unit system:** {'SI' if is_si else 'US customary'}",
        f"- **Duration:** {duration_s:.3f} s (dt = {float(meta.get('dt_s', 0.0)):.4f} s, steps = {int(meta.get('num_steps', 0))})",
        f"- **Nodes / Pipes:** {len(summary.get('nodes', {}))} / {len(summary.get('pipes', {}))}",
    ]

    acc = summary.get("acceptance")
    if acc is not None:
        violations = acc["violations"]
        status = "PASS" if acc["passed"] else f"FAIL ({len(violations)} violation(s))"
        lines.extend(["", "## Acceptance Screening", "", f"- **Status:** {status}"])
        for v in violations:
            lines.append(f"  - `{v['node_id']}` [{v['check']}]: {v['message']}")

    lines.extend(
        [
            "",
            "## Node Envelopes",
            "",
            f"| Node | Min Head ({h_u}) | Max Head ({h_u}) | Min Pressure ({p_u}) | Max Pressure ({p_u}) | Cavitation (s) |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for nid, row in sorted(summary.get("nodes", {}).items()):
        h_ext: Any = row[h_key]  # type: ignore[literal-required]
        p_ext: Any = row.get(p_key)
        cav: Any = row.get("cavitation")
        p_min = f"{p_ext['min']:.2f}" if p_ext else "n/a"
        p_max = f"{p_ext['max']:.2f}" if p_ext else "n/a"
        cav_s = f"{cav['duration_s']:.3f}" if cav else "0.000"
        lines.append(
            f"| `{nid}` | {h_ext['min']:.2f} | {h_ext['max']:.2f} | {p_min} | {p_max} | {cav_s} |"
        )

    lines.extend(
        [
            "",
            "## Pipe Flow Envelopes",
            "",
            f"| Pipe | Min Flow ({q_u}) | Max Flow ({q_u}) | Grid Distortion (%) |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for pid, pipe_row in sorted(summary.get("pipes", {}).items()):
        q_ext: Any = pipe_row[q_key]  # type: ignore[literal-required]
        dist: Any = pipe_row.get("distortion_pct")
        dist_s = f"{float(dist):.2f}" if dist is not None else "n/a"
        lines.append(f"| `{pid}` | {q_ext['min']:.3f} | {q_ext['max']:.3f} | {dist_s} |")

    if events is not None:
        lines.extend(["", "## Segmented Transient Events", ""])
        if not events:
            lines.append("No transient excursion events detected.")
        else:
            lines.extend(
                [
                    "| Start (s) | End (s) | Duration (s) | Type | Element | Peak | Peak Time (s) |",
                    "| ---: | ---: | ---: | --- | --- | ---: | ---: |",
                ]
            )
            for ev in events:
                lines.append(
                    f"| {ev['start_time_s']:.3f} | {ev['end_time_s']:.3f} | {ev['duration_s']:.3f} "
                    f"| {ev['event_type']} | `{ev['element_id']}` "
                    f"| {ev['peak_value']:.2f} {ev['units']} | {ev['peak_time_s']:.3f} |"
                )

    return "\n".join(lines) + "\n"


def _import_pyplot() -> Any:
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise ImportError(
            "matplotlib is required for plotting helpers; install with `pip install matplotlib`."
        ) from exc
    return plt


def plot_pressure_envelope(
    summary: StudySummary | StudySummarySI,
    *,
    pipe_id: str | None = None,
    max_limit: float | None = None,
    min_limit: float | None = None,
    title: str | None = None,
    ax: Any = None,
    save_path: str | Path | None = None,
) -> tuple[Any, Any]:
    """Plot a chainage pressure envelope for *pipe_id* or a node min/max pressure summary.

    Requires ``matplotlib`` (optional dependency). Returns ``(fig, ax)``.
    """
    plt = _import_pyplot()
    is_si = _detect_summary_unit_system(summary) == "si"
    p_u = "kPa" if is_si else "psi"
    x_u = "m" if is_si else "ft"

    if ax is None:
        fig, ax = plt.subplots(figsize=(8.0, 4.5))
    else:
        fig = ax.figure

    if pipe_id is not None:
        pipes = summary.get("pipes", {})
        if pipe_id not in pipes or "chainage_envelope" not in pipes[pipe_id]:
            raise KeyError(f"Pipe '{pipe_id}' has no chainage_envelope in summary")
        env: Any = pipes[pipe_id]["chainage_envelope"]
        x_vals = env["chainage_m"] if is_si else env["chainage_ft"]
        p_min_key = "pressure_min_kpa" if is_si else "pressure_min_psi"
        p_max_key = "pressure_max_kpa" if is_si else "pressure_max_psi"
        if p_min_key in env and p_max_key in env:
            y_min, y_max, y_label = env[p_min_key], env[p_max_key], f"Pressure ({p_u})"
        else:
            h_min_key = "head_min_m" if is_si else "head_min_ft"
            h_max_key = "head_max_m" if is_si else "head_max_ft"
            h_u = "m" if is_si else "ft"
            y_min, y_max, y_label = env[h_min_key], env[h_max_key], f"Head ({h_u})"
        ax.plot(x_vals, y_max, label="Max", color="#c62828", linewidth=1.8)
        ax.plot(x_vals, y_min, label="Min", color="#1565c0", linewidth=1.8)
        ax.fill_between(x_vals, y_min, y_max, color="#90caf9", alpha=0.25)
        ax.set_xlabel(f"Chainage ({x_u})")
        ax.set_ylabel(y_label)
        ax.set_title(title or f"Pipe {pipe_id} Envelope")
    else:
        p_key = "pressure_kpa" if is_si else "pressure_psi"
        h_key = "head_m" if is_si else "head_ft"
        node_ids = sorted(summary.get("nodes", {}).keys())
        use_pressure = all(p_key in summary["nodes"][n] for n in node_ids) and bool(node_ids)
        metric_key = p_key if use_pressure else h_key
        y_label = f"Pressure ({p_u})" if use_pressure else f"Head ({x_u})"
        mins = [float(summary["nodes"][n][metric_key]["min"]) for n in node_ids]  # type: ignore[literal-required]
        maxs = [float(summary["nodes"][n][metric_key]["max"]) for n in node_ids]  # type: ignore[literal-required]
        xs = np.arange(len(node_ids))
        heights = [hi - lo for lo, hi in zip(mins, maxs)]
        ax.bar(xs, heights, bottom=mins, width=0.55, color="#42a5f5", alpha=0.75, label="Min-Max Range")
        ax.scatter(xs, maxs, color="#c62828", zorder=3, label="Max")
        ax.scatter(xs, mins, color="#0d47a1", zorder=3, label="Min")
        ax.set_xticks(xs)
        ax.set_xticklabels(node_ids, rotation=30, ha="right")
        ax.set_ylabel(y_label)
        ax.set_title(title or "Node Pressure Envelope")

    if max_limit is not None:
        ax.axhline(max_limit, color="#b71c1c", linestyle="--", linewidth=1.2, label=f"Max limit ({max_limit})")
    if min_limit is not None:
        ax.axhline(min_limit, color="#1a237e", linestyle="--", linewidth=1.2, label=f"Min limit ({min_limit})")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    if save_path is not None:
        out = Path(save_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, dpi=150)
    return fig, ax


def plot_node_time_histories(
    results: Mapping[str, Any],
    *,
    node_ids: Sequence[str] | None = None,
    quantity: Literal["pressure", "head"] = "pressure",
    max_limit: float | None = None,
    min_limit: float | None = None,
    title: str | None = None,
    ax: Any = None,
    save_path: str | Path | None = None,
) -> tuple[Any, Any]:
    """Plot node pressure or head time histories from US or SI solver results.

    Requires ``matplotlib`` (optional dependency). Returns ``(fig, ax)``.
    """
    plt = _import_pyplot()
    sys_kind = _detect_results_unit_system(results, "auto")
    is_si = sys_kind == "si"
    if quantity == "pressure":
        key = "node_pressure_kpa" if is_si else "node_pressure"
        y_label = "Pressure (kPa)" if is_si else "Pressure (psi)"
    else:
        key = "node_head_m" if is_si else "node_head"
        y_label = "Head (m)" if is_si else "Head (ft)"

    series_map: Mapping[str, Any] = results.get(key, {})
    target_ids = list(node_ids) if node_ids is not None else sorted(series_map.keys())
    time_s = _as_time(results)

    if ax is None:
        fig, ax = plt.subplots(figsize=(8.0, 4.5))
    else:
        fig = ax.figure

    for nid in target_ids:
        if nid not in series_map:
            raise KeyError(f"Node '{nid}' not found in results['{key}']")
        ax.plot(time_s, np.asarray(series_map[nid], dtype=float), label=nid, linewidth=1.5)

    if max_limit is not None:
        ax.axhline(max_limit, color="#b71c1c", linestyle="--", linewidth=1.2, label=f"Max limit ({max_limit})")
    if min_limit is not None:
        ax.axhline(min_limit, color="#1a237e", linestyle="--", linewidth=1.2, label=f"Min limit ({min_limit})")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel(y_label)
    ax.set_title(title or f"Node {quantity.capitalize()} Time Histories")
    ax.grid(True, alpha=0.3)
    if target_ids or max_limit is not None or min_limit is not None:
        ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    if save_path is not None:
        out = Path(save_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(out, dpi=150)
    return fig, ax


def export_study_package(
    directory: str | Path,
    results: Mapping[str, Any],
    *,
    summary: StudySummary | StudySummarySI | None = None,
    events: Sequence[TransientEvent] | None = None,
    title: str = "R-THYM Transient Study Report",
    max_pressure: float | None = None,
    min_pressure: float | None = 0.0,
    vapor_pressure: float | None = None,
    merge_gap_s: float = 0.0,
    include_plots: bool = False,
    unit_system: Literal["auto", "us", "si"] = "auto",
) -> dict[str, Path]:
    """Export a self-contained study package (Markdown report, CSVs, JSON, events, manifest, optional plots)."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    sys_kind = _detect_results_unit_system(results, unit_system)
    is_si = sys_kind == "si"

    if summary is None:
        if is_si:
            # summarize_study_si expects US solver results; build SI summary directly if already SI
            if "node_head" in results:
                resolved_summary: StudySummary | StudySummarySI = summarize_study_si(results)
            else:
                time_s = _as_time(results)
                dt_s = _infer_dt(time_s)
                nodes_si: dict[str, NodeStudySummarySI] = {}
                for nid, arr in results.get("node_head_m", {}).items():
                    row_si: NodeStudySummarySI = {"head_m": series_extrema(time_s, arr)}
                    if nid in results.get("node_pressure_kpa", {}):
                        row_si["pressure_kpa"] = series_extrema(time_s, results["node_pressure_kpa"][nid])
                    if nid in results.get("node_cavitation", {}):
                        row_si["cavitation"] = cavitation_summary(time_s, results["node_cavitation"][nid], dt_s=dt_s)
                    nodes_si[nid] = row_si
                pipes_si: dict[str, PipeStudySummarySI] = {
                    pid: {"flow_m3s": series_extrema(time_s, arr)}
                    for pid, arr in results.get("pipe_flow_m3s", {}).items()
                }
                resolved_summary = {
                    "meta": {
                        "dt_s": dt_s,
                        "num_steps": int(time_s.size),
                        "t_start_s": float(time_s[0]) if time_s.size else 0.0,
                        "t_end_s": float(time_s[-1]) if time_s.size else 0.0,
                    },
                    "nodes": nodes_si,
                    "pipes": pipes_si,
                }
        else:
            resolved_summary = summarize_study(results)
    else:
        resolved_summary = summary

    resolved_events = (
        list(events)
        if events is not None
        else segment_transient_events(
            results,
            max_pressure=max_pressure,
            min_pressure=min_pressure,
            vapor_pressure=vapor_pressure,
            merge_gap_s=merge_gap_s,
            unit_system=sys_kind,
        )
    )

    written: dict[str, Path] = {}
    if _detect_summary_unit_system(resolved_summary) == "si":
        csv_files = export_study_csv_si(out_dir, resolved_summary)  # type: ignore[arg-type]
    else:
        csv_files = export_study_csv(out_dir, resolved_summary)  # type: ignore[arg-type]
    written.update(csv_files)

    events_path = out_dir / "events.csv"
    with events_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "start_time_s",
                "end_time_s",
                "duration_s",
                "event_type",
                "element_kind",
                "element_id",
                "peak_value",
                "peak_time_s",
                "threshold",
                "units",
                "step_count",
            ]
        )
        for ev in resolved_events:
            writer.writerow(
                [
                    ev["start_time_s"],
                    ev["end_time_s"],
                    ev["duration_s"],
                    ev["event_type"],
                    ev["element_kind"],
                    ev["element_id"],
                    ev["peak_value"],
                    ev["peak_time_s"],
                    ev["threshold"],
                    ev["units"],
                    ev["step_count"],
                ]
            )
    written["events"] = events_path

    report_path = out_dir / "report.md"
    report_path.write_text(
        format_study_report(resolved_summary, events=resolved_events, title=title),
        encoding="utf-8",
    )
    written["report"] = report_path

    if include_plots:
        plt = _import_pyplot()
        env_path = out_dir / "pressure_envelope.png"
        fig1, _ = plot_pressure_envelope(
            resolved_summary,
            max_limit=max_pressure,
            min_limit=min_pressure,
            save_path=env_path,
        )
        plt.close(fig1)
        written["pressure_envelope_plot"] = env_path

        p_key = "node_pressure_kpa" if is_si else "node_pressure"
        qty: Literal["pressure", "head"] = "pressure" if results.get(p_key) else "head"
        hist_path = out_dir / "node_time_histories.png"
        fig2, _ = plot_node_time_histories(
            results,
            quantity=qty,
            max_limit=max_pressure if qty == "pressure" else None,
            min_limit=min_pressure if qty == "pressure" else None,
            save_path=hist_path,
        )
        plt.close(fig2)
        written["node_time_histories_plot"] = hist_path

    manifest_path = out_dir / "manifest.json"
    manifest = {
        "schema_version": 1,
        "title": title,
        "unit_system": _detect_summary_unit_system(resolved_summary),
        "node_count": len(resolved_summary.get("nodes", {})),
        "pipe_count": len(resolved_summary.get("pipes", {})),
        "event_count": len(resolved_events),
        "files": {k: v.name for k, v in sorted(written.items())},
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    written["manifest"] = manifest_path
    return written
