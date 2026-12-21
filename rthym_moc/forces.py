# Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
# SPDX-License-Identifier: MIT
"""Transient hydraulic thrust and unbalanced pipe-force summaries (roadmap item 9)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal, TypedDict

import numpy as np

from ._rthym_moc import GPM_TO_CFS

# 20 deg C water density (998.2 kg/m^3) and exact lbf <-> kN conversion
RHO_WATER_KG_M3: float = 998.2
LBF_TO_KN: float = 0.0044482216152605
KN_TO_LBF: float = 1.0 / LBF_TO_KN
RHO_WATER_SLUG_FT3: float = RHO_WATER_KG_M3 / 515.3788183931961


class FittingSpec(TypedDict, total=False):
    id: str
    kind: Literal["bend", "dead_end", "reducer", "pipe_run"]
    node_id: str
    upstream_node_id: str
    downstream_node_id: str
    pipe_id: str
    diameter: float
    downstream_diameter: float
    angle_deg: float


class ForceExtremaSummary(TypedDict):
    id: str
    kind: Literal["bend", "dead_end", "reducer", "pipe_run"]
    min: float
    min_time_s: float
    max: float
    max_time_s: float
    peak_abs: float
    peak_abs_time_s: float
    units: Literal["lbf", "kN"]


class ForceStudySummary(TypedDict):
    unit_system: Literal["us", "si"]
    force_units: Literal["lbf", "kN"]
    elements: dict[str, ForceExtremaSummary]


def _validate_positive(name: str, value: float) -> float:
    if value <= 0.0 or not math.isfinite(value):
        raise ValueError(f"{name} must be finite and > 0 (got {value})")
    return float(value)


def _cross_section_area_and_momentum(
    diameter: float,
    flow: np.ndarray | Sequence[float] | float | None,
    *,
    unit_system: Literal["us", "si"],
    specific_gravity: float,
) -> tuple[float, np.ndarray]:
    """Return ``(pressure_area, momentum_force_array)`` in native force units (lbf or kN)."""
    d = _validate_positive("diameter", diameter)
    sg = _validate_positive("specific_gravity", specific_gravity)

    if unit_system == "us":
        # p [psi] * A [in^2] -> lbf
        area_for_pressure = 0.25 * math.pi * d * d
        area_ft2 = 0.25 * math.pi * (d / 12.0) ** 2
        if flow is None:
            return area_for_pressure, np.asarray(0.0, dtype=float)
        q_cfs = np.asarray(flow, dtype=float) * GPM_TO_CFS
        mom_lbf = (RHO_WATER_SLUG_FT3 * sg) * (q_cfs * q_cfs) / area_ft2
        return area_for_pressure, mom_lbf

    # SI: diameter in mm, pressure in kPa, flow in m^3/s -> force in kN (1 kPa * m^2 = 1 kN)
    d_m = d / 1000.0
    area_m2 = 0.25 * math.pi * d_m * d_m
    if flow is None:
        return area_m2, np.asarray(0.0, dtype=float)
    q_m3s = np.asarray(flow, dtype=float)
    mom_kn = ((RHO_WATER_KG_M3 * sg) * (q_m3s * q_m3s) / area_m2) / 1000.0
    return area_m2, mom_kn


def dead_end_thrust_series(
    pressure: np.ndarray | Sequence[float],
    diameter: float,
    flow: np.ndarray | Sequence[float] | None = None,
    *,
    unit_system: Literal["us", "si"] = "us",
    specific_gravity: float = 1.0,
) -> np.ndarray:
    """Axial thrust ``F(t) = p(t)*A + rho*Q(t)^2/A`` on a dead-end, cap, or closed valve.

    Parameters
    ----------
    pressure : array-like
        Gauge pressure time series (psi for US, kPa for SI).
    diameter : float
        Internal pipe diameter (in for US, mm for SI).
    flow : array-like, optional
        Flow time series (GPM for US, m^3/s for SI) contributing dynamic momentum thrust.
    unit_system : {"us", "si"}, default "us"
        Input/output unit system (returns lbf for US, kN for SI).
    specific_gravity : float, default 1.0
        Fluid specific gravity relative to 20 C water.
    """
    p_arr = np.asarray(pressure, dtype=float)
    area_p, mom = _cross_section_area_and_momentum(
        diameter, flow, unit_system=unit_system, specific_gravity=specific_gravity
    )
    return p_arr * area_p + mom


def bend_thrust_series(
    pressure: np.ndarray | Sequence[float],
    diameter: float,
    angle_deg: float,
    flow: np.ndarray | Sequence[float] | None = None,
    *,
    unit_system: Literal["us", "si"] = "us",
    specific_gravity: float = 1.0,
) -> np.ndarray:
    """Resultant thrust ``F_R(t) = 2*(p*A + rho*Q^2/A)*sin(angle/2)`` at a pipe bend.

    Parameters
    ----------
    pressure : array-like
        Gauge pressure time series at the bend (psi for US, kPa for SI).
    diameter : float
        Internal pipe diameter (in for US, mm for SI).
    angle_deg : float
        Bend deflection angle in degrees in ``(0, 180]`` (e.g. 90 for a 90-deg elbow).
    flow : array-like, optional
        Flow time series through the bend (GPM for US, m^3/s for SI).
    unit_system : {"us", "si"}, default "us"
        Input/output unit system (returns lbf for US, kN for SI).
    specific_gravity : float, default 1.0
        Fluid specific gravity relative to 20 C water.
    """
    if angle_deg <= 0.0 or angle_deg > 180.0 or not math.isfinite(angle_deg):
        raise ValueError(f"angle_deg must be in (0, 180] (got {angle_deg})")
    axial = dead_end_thrust_series(
        pressure,
        diameter,
        flow,
        unit_system=unit_system,
        specific_gravity=specific_gravity,
    )
    return 2.0 * axial * math.sin(math.radians(angle_deg) / 2.0)


def reducer_thrust_series(
    pressure_up: np.ndarray | Sequence[float],
    diameter_up: float,
    diameter_dn: float,
    *,
    pressure_dn: np.ndarray | Sequence[float] | None = None,
    flow: np.ndarray | Sequence[float] | None = None,
    unit_system: Literal["us", "si"] = "us",
    specific_gravity: float = 1.0,
) -> np.ndarray:
    """Axial thrust ``F(t) = p1*A1 - p2*A2 + rho*Q^2*(1/A1 - 1/A2)`` across a reducer.

    Positive values act in the upstream-to-downstream flow direction (pushing the
    reducer toward the smaller pipe when ``diameter_up > diameter_dn``).
    """
    p1 = np.asarray(pressure_up, dtype=float)
    p2 = p1 if pressure_dn is None else np.asarray(pressure_dn, dtype=float)
    a1, mom1 = _cross_section_area_and_momentum(
        diameter_up, flow, unit_system=unit_system, specific_gravity=specific_gravity
    )
    a2, mom2 = _cross_section_area_and_momentum(
        diameter_dn, flow, unit_system=unit_system, specific_gravity=specific_gravity
    )
    return (p1 * a1 - p2 * a2) + (mom1 - mom2)


def unbalanced_pipe_force_series(
    pressure_up: np.ndarray | Sequence[float],
    pressure_dn: np.ndarray | Sequence[float],
    diameter: float,
    *,
    unit_system: Literal["us", "si"] = "us",
) -> np.ndarray:
    """Unbalanced axial pressure-wave force ``F(t) = (p_up(t) - p_dn(t)) * A`` on a straight run.

    Useful for pipe-rack anchor and restraint loads during pressure wave passage.
    """
    p_up = np.asarray(pressure_up, dtype=float)
    p_dn = np.asarray(pressure_dn, dtype=float)
    area_p, _ = _cross_section_area_and_momentum(
        diameter, None, unit_system=unit_system, specific_gravity=1.0
    )
    return (p_up - p_dn) * area_p


def _summarize_force_trace(
    elem_id: str,
    kind: Literal["bend", "dead_end", "reducer", "pipe_run"],
    time_s: np.ndarray,
    forces: np.ndarray,
    units: Literal["lbf", "kN"],
) -> ForceExtremaSummary:
    idx_min = int(np.argmin(forces))
    idx_max = int(np.argmax(forces))
    abs_f = np.abs(forces)
    idx_abs = int(np.argmax(abs_f))
    return {
        "id": elem_id,
        "kind": kind,
        "min": float(forces[idx_min]),
        "min_time_s": float(time_s[idx_min]),
        "max": float(forces[idx_max]),
        "max_time_s": float(time_s[idx_max]),
        "peak_abs": float(abs_f[idx_abs]),
        "peak_abs_time_s": float(time_s[idx_abs]),
        "units": units,
    }


def summarize_pipe_forces(
    results: Mapping[str, Any],
    fittings: Sequence[FittingSpec],
    *,
    unit_system: Literal["auto", "us", "si"] = "auto",
    specific_gravity: float = 1.0,
) -> ForceStudySummary:
    """Evaluate transient thrust / unbalanced-force envelopes for a list of fittings or pipe runs.

    Auto-detects US (``node_pressure`` psi, ``pipe_flow_gpm`` GPM -> ``lbf``) vs SI
    (``node_pressure_kpa`` kPa, ``pipe_flow_m3s`` m^3/s -> ``kN``) from ``results``.
    """
    time_s = np.asarray(results["time"], dtype=float)
    if unit_system == "auto":
        resolved: Literal["us", "si"] = (
            "si" if ("node_pressure_kpa" in results or "pipe_flow_m3s" in results) else "us"
        )
    else:
        resolved = unit_system

    p_key = "node_pressure_kpa" if resolved == "si" else "node_pressure"
    q_key = "pipe_flow_m3s" if resolved == "si" else "pipe_flow_gpm"
    force_units: Literal["lbf", "kN"] = "kN" if resolved == "si" else "lbf"

    pressures: Mapping[str, Any] = results.get(p_key, {})
    flows: Mapping[str, Any] = results.get(q_key, {})
    elements: dict[str, ForceExtremaSummary] = {}

    for idx, spec in enumerate(fittings):
        kind = spec["kind"]
        elem_id = spec.get("id", f"{kind}_{idx}")
        pipe_id = spec.get("pipe_id")
        flow_arr = flows[pipe_id] if pipe_id is not None else None

        if kind == "bend":
            nid = spec["node_id"]
            trace = bend_thrust_series(
                pressures[nid],
                spec["diameter"],
                spec["angle_deg"],
                flow_arr,
                unit_system=resolved,
                specific_gravity=specific_gravity,
            )
        elif kind == "dead_end":
            nid = spec["node_id"]
            trace = dead_end_thrust_series(
                pressures[nid],
                spec["diameter"],
                flow_arr,
                unit_system=resolved,
                specific_gravity=specific_gravity,
            )
        elif kind == "reducer":
            up_nid = spec.get("upstream_node_id", spec.get("node_id", ""))
            dn_nid = spec.get("downstream_node_id")
            trace = reducer_thrust_series(
                pressures[up_nid],
                spec["diameter"],
                spec["downstream_diameter"],
                pressure_dn=pressures[dn_nid] if dn_nid is not None else None,
                flow=flow_arr,
                unit_system=resolved,
                specific_gravity=specific_gravity,
            )
        elif kind == "pipe_run":
            trace = unbalanced_pipe_force_series(
                pressures[spec["upstream_node_id"]],
                pressures[spec["downstream_node_id"]],
                spec["diameter"],
                unit_system=resolved,
            )
        else:
            raise ValueError(f"Unsupported fitting kind: {kind!r}")

        elements[elem_id] = _summarize_force_trace(
            elem_id, kind, time_s, trace, force_units
        )

    return {
        "unit_system": resolved,
        "force_units": force_units,
        "elements": elements,
    }


def format_force_table(summary: ForceStudySummary) -> str:
    """Format a compact plain-text table of transient pipe-force / thrust envelopes."""
    u = summary["force_units"]
    lines = [
        f"Transient Pipe Forces & Thrust Envelopes ({u})",
        f"{'Element':<20} {'Kind':<10} {'Min':>11} {'Max':>11} {'Peak |F|':>11} {'t_peak (s)':>11}",
        "-" * 78,
    ]
    for elem_id, row in sorted(summary["elements"].items()):
        lines.append(
            f"{elem_id:<20} {row['kind']:<10} {row['min']:>11.1f} "
            f"{row['max']:>11.1f} {row['peak_abs']:>11.1f} {row['peak_abs_time_s']:>11.3f}"
        )
    return "\n".join(lines)
