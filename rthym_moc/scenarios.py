# Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
# SPDX-License-Identifier: MIT
"""Scenario comparison workflow for comparative surge studies.

Roadmap item 6 — lightweight scenario container, side-by-side peak comparisons,
deltas against a baseline case, integrated acceptance screening, and CSV/JSON/
Markdown reporting in both US customary and SI units.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypedDict

from .acceptance import CheckResults, run_acceptance_checks
from .report import summarize_study, summarize_study_si


class NodeComparisonMetrics(TypedDict):
    max_pressure: float | None
    min_pressure: float | None
    delta_max_pressure: float | None
    delta_min_pressure: float | None
    cavitation_duration_s: float


class ScenarioComparisonEntry(TypedDict):
    name: str
    is_base: bool
    peak_max_pressure: float | None
    peak_max_pressure_node: str | None
    peak_min_pressure: float | None
    peak_min_pressure_node: str | None
    peak_max_head: float | None
    peak_min_head: float | None
    delta_max_pressure: float | None
    delta_min_pressure: float | None
    total_cavitation_duration_s: float
    delta_cavitation_duration_s: float
    cavitating_nodes: list[str]
    acceptance: CheckResults | None


class ScenarioComparisonReport(TypedDict):
    base: str
    units: str
    pressure_unit: str
    head_unit: str
    scenarios: list[ScenarioComparisonEntry]
    nodes: dict[str, dict[str, NodeComparisonMetrics]]
    passing_scenarios: list[str]


def _coerce_summary(
    data: Mapping[str, Any],
    *,
    units: str,
) -> Mapping[str, Any]:
    """Accept either a pre-computed StudySummary(SI) or raw MOCSolver results."""
    if "nodes" in data and isinstance(data["nodes"], Mapping):
        return data
    if "time" in data and ("node_head" in data or "node_pressure" in data):
        if units == "si":
            return summarize_study_si(data)
        return summarize_study(data)
    raise ValueError(
        "Scenario input must be a StudySummary/StudySummarySI dict or raw MOCSolver results dict."
    )


def _detect_is_si(summary: Mapping[str, Any], fallback_units: str) -> bool:
    nodes = summary.get("nodes", {})
    for node_sum in nodes.values():
        if "pressure_kpa" in node_sum or "head_m" in node_sum:
            return True
        if "pressure_psi" in node_sum or "head_ft" in node_sum:
            return False
    return fallback_units == "si"


def _extract_system_extrema(
    summary: Mapping[str, Any],
    *,
    pressure_key: str,
    head_key: str,
) -> tuple[
    float | None,
    str | None,
    float | None,
    str | None,
    float | None,
    float | None,
    float,
    list[str],
]:
    max_p: float | None = None
    max_p_node: str | None = None
    min_p: float | None = None
    min_p_node: str | None = None
    max_h: float | None = None
    min_h: float | None = None
    total_cav_s = 0.0
    cav_nodes: list[str] = []

    for nid, nsum in summary.get("nodes", {}).items():
        p_ext = nsum.get(pressure_key)
        if p_ext is not None:
            p_hi = float(p_ext["max"])
            p_lo = float(p_ext["min"])
            if max_p is None or p_hi > max_p:
                max_p = p_hi
                max_p_node = nid
            if min_p is None or p_lo < min_p:
                min_p = p_lo
                min_p_node = nid
        h_ext = nsum.get(head_key)
        if h_ext is not None:
            h_hi = float(h_ext["max"])
            h_lo = float(h_ext["min"])
            if max_h is None or h_hi > max_h:
                max_h = h_hi
            if min_h is None or h_lo < min_h:
                min_h = h_lo
        cav = nsum.get("cavitation")
        if cav is not None:
            dur = float(cav.get("duration_s", 0.0))
            total_cav_s += dur
            if cav.get("occurred"):
                cav_nodes.append(nid)

    return max_p, max_p_node, min_p, min_p_node, max_h, min_h, total_cav_s, cav_nodes


def compare_scenarios(
    scenarios: Mapping[str, Mapping[str, Any]],
    *,
    base: str | None = None,
    units: str = "us",
    max_pressure: float | dict[str, float] | None = None,
    min_pressure: float | dict[str, float] | None = None,
    allow_cavitation: bool = False,
    max_cavitation_duration_s: float = 0.0,
    check_acceptance: bool = False,
) -> ScenarioComparisonReport:
    """Compare two or more surge scenarios side by side against a baseline.

    Parameters
    ----------
    scenarios : Mapping[str, Mapping[str, Any]]
        Ordered mapping of scenario name to either a raw ``MOCSolver.run()``
        results dict or a ``summarize_study()`` / ``summarize_study_si()`` dict.
    base : str, optional
        Name of the baseline scenario used for delta calculations. Defaults to
        the first scenario in ``scenarios``.
    units : {"us", "si"}, default "us"
        Unit system used when summarizing raw ``MOCSolver`` results (pre-computed
        summaries auto-detect US vs SI from their keys).
    max_pressure, min_pressure, allow_cavitation, max_cavitation_duration_s
        Optional acceptance limits forwarded to :func:`run_acceptance_checks`.
    check_acceptance : bool, default False
        If True (or if ``max_pressure`` / ``min_pressure`` is supplied), run
        automated acceptance checks on every scenario.
    """
    if not scenarios:
        raise ValueError("scenarios must contain at least one scenario.")
    norm_units = units.lower()
    if norm_units not in ("us", "si"):
        raise ValueError(f"units must be 'us' or 'si', got {units!r}.")

    names = list(scenarios.keys())
    base_name = names[0] if base is None else base
    if base_name not in scenarios:
        raise KeyError(f"Base scenario {base_name!r} not found in scenarios {names!r}.")

    summaries: dict[str, Mapping[str, Any]] = {
        name: _coerce_summary(payload, units=norm_units)
        for name, payload in scenarios.items()
    }

    is_si = _detect_is_si(summaries[base_name], norm_units)
    pressure_key = "pressure_kpa" if is_si else "pressure_psi"
    head_key = "head_m" if is_si else "head_ft"
    pressure_unit = "kPa" if is_si else "psi"
    head_unit = "m" if is_si else "ft"

    run_checks = check_acceptance or max_pressure is not None or min_pressure is not None

    base_ext = _extract_system_extrema(
        summaries[base_name], pressure_key=pressure_key, head_key=head_key
    )
    base_max_p, base_min_p, base_cav_s = base_ext[0], base_ext[2], base_ext[6]

    entries: list[ScenarioComparisonEntry] = []
    passing: list[str] = []

    for name in names:
        summ = summaries[name]
        max_p, max_p_node, min_p, min_p_node, max_h, min_h, cav_s, cav_nodes = (
            _extract_system_extrema(summ, pressure_key=pressure_key, head_key=head_key)
        )
        d_max_p = (
            None if (max_p is None or base_max_p is None) else (max_p - base_max_p)
        )
        d_min_p = (
            None if (min_p is None or base_min_p is None) else (min_p - base_min_p)
        )
        acceptance: CheckResults | None = None
        if run_checks:
            acceptance = run_acceptance_checks(
                summ,
                max_pressure=max_pressure,
                min_pressure=min_pressure,
                allow_cavitation=allow_cavitation,
                max_cavitation_duration_s=max_cavitation_duration_s,
            )
            if acceptance["passed"]:
                passing.append(name)

        entries.append(
            ScenarioComparisonEntry(
                name=name,
                is_base=(name == base_name),
                peak_max_pressure=max_p,
                peak_max_pressure_node=max_p_node,
                peak_min_pressure=min_p,
                peak_min_pressure_node=min_p_node,
                peak_max_head=max_h,
                peak_min_head=min_h,
                delta_max_pressure=d_max_p,
                delta_min_pressure=d_min_p,
                total_cavitation_duration_s=cav_s,
                delta_cavitation_duration_s=cav_s - base_cav_s,
                cavitating_nodes=cav_nodes,
                acceptance=acceptance,
            )
        )

    # Per-node comparison across union of all scenario nodes
    all_node_ids: list[str] = []
    for name in names:
        for nid in summaries[name].get("nodes", {}):
            if nid not in all_node_ids:
                all_node_ids.append(nid)

    base_nodes = summaries[base_name].get("nodes", {})
    node_table: dict[str, dict[str, NodeComparisonMetrics]] = {}
    for nid in all_node_ids:
        b_p = base_nodes.get(nid, {}).get(pressure_key)
        b_hi = float(b_p["max"]) if b_p is not None else None
        b_lo = float(b_p["min"]) if b_p is not None else None
        row: dict[str, NodeComparisonMetrics] = {}
        for name in names:
            nsum = summaries[name].get("nodes", {}).get(nid)
            if nsum is None:
                continue
            p_ext = nsum.get(pressure_key)
            n_hi = float(p_ext["max"]) if p_ext is not None else None
            n_lo = float(p_ext["min"]) if p_ext is not None else None
            cav_dur = float(nsum.get("cavitation", {}).get("duration_s", 0.0))
            row[name] = NodeComparisonMetrics(
                max_pressure=n_hi,
                min_pressure=n_lo,
                delta_max_pressure=(
                    None if (n_hi is None or b_hi is None) else (n_hi - b_hi)
                ),
                delta_min_pressure=(
                    None if (n_lo is None or b_lo is None) else (n_lo - b_lo)
                ),
                cavitation_duration_s=cav_dur,
            )
        node_table[nid] = row

    return ScenarioComparisonReport(
        base=base_name,
        units="si" if is_si else "us",
        pressure_unit=pressure_unit,
        head_unit=head_unit,
        scenarios=entries,
        nodes=node_table,
        passing_scenarios=passing,
    )


def format_scenario_comparison(report: ScenarioComparisonReport) -> str:
    """Format a :class:`ScenarioComparisonReport` as a clean Markdown table."""
    pu = report["pressure_unit"]
    lines = [
        f"Scenario Comparison (base: {report['base']})",
        "",
        f"| Scenario | Peak Max P ({pu}) | Delta Max ({pu}) | Peak Min P ({pu}) | Delta Min ({pu}) | Cavitation (s) | Status |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for entry in report["scenarios"]:
        label = f"{entry['name']} (base)" if entry["is_base"] else entry["name"]
        max_s = (
            f"{entry['peak_max_pressure']:.2f}"
            if entry["peak_max_pressure"] is not None
            else "n/a"
        )
        dmax_s = (
            "0.00"
            if entry["is_base"]
            else (
                f"{entry['delta_max_pressure']:+.2f}"
                if entry["delta_max_pressure"] is not None
                else "n/a"
            )
        )
        min_s = (
            f"{entry['peak_min_pressure']:.2f}"
            if entry["peak_min_pressure"] is not None
            else "n/a"
        )
        dmin_s = (
            "0.00"
            if entry["is_base"]
            else (
                f"{entry['delta_min_pressure']:+.2f}"
                if entry["delta_min_pressure"] is not None
                else "n/a"
            )
        )
        cav_s = f"{entry['total_cavitation_duration_s']:.3f}"
        acc = entry["acceptance"]
        if acc is None:
            status = "-"
        elif acc["passed"]:
            status = "PASS"
        else:
            status = f"FAIL ({len(acc['violations'])})"
        lines.append(
            f"| {label} | {max_s} | {dmax_s} | {min_s} | {dmin_s} | {cav_s} | {status} |"
        )
    return "\n".join(lines)


def export_scenario_comparison_json(
    path: str | Path,
    report: ScenarioComparisonReport,
) -> Path:
    """Write a :class:`ScenarioComparisonReport` to a UTF-8 JSON file."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return out


def export_scenario_comparison_csv(
    path: str | Path,
    report: ScenarioComparisonReport,
) -> Path:
    """Write scenario-level peak comparisons to a CSV file."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    pu = report["pressure_unit"]
    hu = report["head_unit"]
    fieldnames = [
        "scenario",
        "is_base",
        f"peak_max_pressure_{pu}",
        "peak_max_pressure_node",
        f"delta_max_pressure_{pu}",
        f"peak_min_pressure_{pu}",
        "peak_min_pressure_node",
        f"delta_min_pressure_{pu}",
        f"peak_max_head_{hu}",
        f"peak_min_head_{hu}",
        "total_cavitation_duration_s",
        "delta_cavitation_duration_s",
        "acceptance_passed",
        "violation_count",
    ]
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for entry in report["scenarios"]:
            acc = entry["acceptance"]
            writer.writerow(
                {
                    "scenario": entry["name"],
                    "is_base": entry["is_base"],
                    f"peak_max_pressure_{pu}": entry["peak_max_pressure"],
                    "peak_max_pressure_node": entry["peak_max_pressure_node"],
                    f"delta_max_pressure_{pu}": entry["delta_max_pressure"],
                    f"peak_min_pressure_{pu}": entry["peak_min_pressure"],
                    "peak_min_pressure_node": entry["peak_min_pressure_node"],
                    f"delta_min_pressure_{pu}": entry["delta_min_pressure"],
                    f"peak_max_head_{hu}": entry["peak_max_head"],
                    f"peak_min_head_{hu}": entry["peak_min_head"],
                    "total_cavitation_duration_s": entry["total_cavitation_duration_s"],
                    "delta_cavitation_duration_s": entry["delta_cavitation_duration_s"],
                    "acceptance_passed": None if acc is None else acc["passed"],
                    "violation_count": None if acc is None else len(acc["violations"]),
                }
            )
    return out


class ScenarioStudy:
    """Lightweight container for assembling and comparing surge alternatives."""

    def __init__(self, *, base: str | None = None, units: str = "us") -> None:
        norm_units = units.lower()
        if norm_units not in ("us", "si"):
            raise ValueError(f"units must be 'us' or 'si', got {units!r}.")
        self._base = base
        self._units = norm_units
        self._scenarios: dict[str, Mapping[str, Any]] = {}

    @property
    def names(self) -> list[str]:
        return list(self._scenarios.keys())

    def add(self, name: str, results_or_summary: Mapping[str, Any]) -> ScenarioStudy:
        """Add a scenario (raw MOCSolver results or StudySummary/StudySummarySI)."""
        clean = name.strip()
        if not clean:
            raise ValueError("Scenario name must be non-empty.")
        if clean in self._scenarios:
            raise ValueError(f"Scenario {clean!r} already exists in study.")
        self._scenarios[clean] = _coerce_summary(results_or_summary, units=self._units)
        return self

    def compare(
        self,
        *,
        base: str | None = None,
        max_pressure: float | dict[str, float] | None = None,
        min_pressure: float | dict[str, float] | None = None,
        allow_cavitation: bool = False,
        max_cavitation_duration_s: float = 0.0,
        check_acceptance: bool = False,
    ) -> ScenarioComparisonReport:
        """Compare all added scenarios against ``base`` (default: first added)."""
        return compare_scenarios(
            self._scenarios,
            base=self._base if base is None else base,
            units=self._units,
            max_pressure=max_pressure,
            min_pressure=min_pressure,
            allow_cavitation=allow_cavitation,
            max_cavitation_duration_s=max_cavitation_duration_s,
            check_acceptance=check_acceptance,
        )

    def to_markdown(
        self,
        *,
        base: str | None = None,
        max_pressure: float | dict[str, float] | None = None,
        min_pressure: float | dict[str, float] | None = None,
        allow_cavitation: bool = False,
        max_cavitation_duration_s: float = 0.0,
        check_acceptance: bool = False,
    ) -> str:
        report = self.compare(
            base=base,
            max_pressure=max_pressure,
            min_pressure=min_pressure,
            allow_cavitation=allow_cavitation,
            max_cavitation_duration_s=max_cavitation_duration_s,
            check_acceptance=check_acceptance,
        )
        return format_scenario_comparison(report)
