# Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
# SPDX-License-Identifier: MIT
"""Preliminary surge-protection device sizing assistants (roadmap item 9).

Provides textbook analytical first-cut sizing calculators (Joukowsky/Allievi valve
closure time, polytropic hydropneumatic tank energy balance, AWWA M51 air-valve
orifice sizing, and orifice-equation surge relief valve sizing) so engineers can
seed parametric ``MOCSolver`` / ``ScenarioStudy`` sweeps with realistic parameters.
"""

from __future__ import annotations

import math
from typing import Literal, TypedDict

from ._rthym_moc import G_FT_S2, GPM_TO_CFS, PSI_TO_FT_EXACT
from .forces import RHO_WATER_SLUG_FT3

_STANDARD_AIR_VALVE_IN: tuple[float, ...] = (
    1.0,
    2.0,
    3.0,
    4.0,
    6.0,
    8.0,
    10.0,
    12.0,
    16.0,
    20.0,
    24.0,
)
_STANDARD_RELIEF_VALVE_IN: tuple[float, ...] = (
    1.0,
    1.5,
    2.0,
    3.0,
    4.0,
    6.0,
    8.0,
    10.0,
    12.0,
    16.0,
    20.0,
    24.0,
)


class ValveClosureSizingResult(TypedDict):
    joukowsky_head_ft: float
    critical_period_s: float
    min_linear_closure_s: float
    recommended_closure_s: float
    surge_reduction_ratio: float
    regime: Literal["rapid_acceptable", "slow_closure_required"]


class HydropneumaticTankSizingResult(TypedDict):
    pipeline_velocity_fps: float
    pipeline_kinetic_energy_ft_lbf: float
    min_gas_volume_ft3: float
    recommended_gas_volume_ft3: float
    max_expanded_gas_volume_ft3: float
    recommended_tank_volume_ft3: float
    recommended_orifice_diameter_in: float
    recommended_loss_coeff_in: float
    recommended_loss_coeff_out: float
    polytropic_n: float


class AirValveSizingResult(TypedDict):
    drain_flow_cfs: float
    min_intake_area_in2: float
    min_intake_diameter_in: float
    nominal_intake_diameter_in: float
    recommended_release_diameter_in: float
    max_vacuum_psi: float


class ReliefValveSizingResult(TypedDict):
    relief_flow_cfs: float
    driving_head_ft: float
    overpressure_accumulation_pct: float
    min_orifice_area_in2: float
    min_orifice_diameter_in: float
    nominal_diameter_in: float


def _check_positive(name: str, value: float) -> float:
    if value <= 0.0 or not math.isfinite(value):
        raise ValueError(f"{name} must be finite and > 0 (got {value})")
    return float(value)


def _next_standard_size(diameter_in: float, table: tuple[float, ...]) -> float:
    for size in table:
        if size >= diameter_in:
            return size
    return math.ceil(diameter_in)


def size_valve_closure_time(
    pipe_length_ft: float,
    wave_speed_fps: float,
    initial_velocity_fps: float,
    allowable_surge_head_ft: float,
    *,
    design_margin: float = 1.25,
    gravity_fps2: float = G_FT_S2,
) -> ValveClosureSizingResult:
    """Estimate minimum valve closure time to limit surge head rise.

    Uses the Joukowsky instantaneous surge ``dH_J = a * V0 / g``, critical reflection
    period ``T_c = 2 * L / a``, and slow-closure rigid/elastic bound
    ``T_min = 2 * L * V0 / (g * dH_allow) = T_c * (dH_J / dH_allow)``.
    """
    length = _check_positive("pipe_length_ft", pipe_length_ft)
    a = _check_positive("wave_speed_fps", wave_speed_fps)
    v0 = _check_positive("initial_velocity_fps", initial_velocity_fps)
    dh_allow = _check_positive("allowable_surge_head_ft", allowable_surge_head_ft)
    margin = _check_positive("design_margin", design_margin)
    g = _check_positive("gravity_fps2", gravity_fps2)

    dh_j = a * v0 / g
    t_crit = 2.0 * length / a
    ratio = dh_allow / dh_j

    if dh_allow >= dh_j:
        return {
            "joukowsky_head_ft": dh_j,
            "critical_period_s": t_crit,
            "min_linear_closure_s": t_crit,
            "recommended_closure_s": t_crit * margin,
            "surge_reduction_ratio": 1.0,
            "regime": "rapid_acceptable",
        }

    t_min = t_crit * (dh_j / dh_allow)
    return {
        "joukowsky_head_ft": dh_j,
        "critical_period_s": t_crit,
        "min_linear_closure_s": t_min,
        "recommended_closure_s": t_min * margin,
        "surge_reduction_ratio": ratio,
        "regime": "slow_closure_required",
    }


def size_hydropneumatic_tank(
    pipe_length_ft: float,
    diameter_in: float,
    initial_flow_gpm: float,
    initial_head_ft: float,
    min_allowable_head_ft: float,
    *,
    elevation_ft: float = 0.0,
    polytropic_n: float = 1.2,
    atmospheric_head_ft: float = 33.9,
    safety_factor: float = 1.25,
    liquid_heel_fraction: float = 0.15,
    orifice_diameter_ratio: float = 0.5,
    gravity_fps2: float = G_FT_S2,
) -> HydropneumaticTankSizingResult:
    """First-cut surge-vessel sizing via frictionless polytropic energy balance.

    Equates pipeline liquid kinetic energy ``0.5 * rho * A * L * V0^2`` to the
    net rigid-column deceleration work against static head ``H0`` as the air
    cushion expands polytropically from ``(H0_abs, V0)`` down to
    ``(Hmin_abs, Vmax)`` (Parmakian / Wylie & Streeter conservative zero-friction
    energy integral). Returns parameters directly compatible with ``NodeInput``
    (``type="HydropneumaticTank"``).
    """
    length = _check_positive("pipe_length_ft", pipe_length_ft)
    d_in = _check_positive("diameter_in", diameter_in)
    q_gpm = _check_positive("initial_flow_gpm", initial_flow_gpm)
    n = _check_positive("polytropic_n", polytropic_n)
    h_atm = _check_positive("atmospheric_head_ft", atmospheric_head_ft)
    sf = _check_positive("safety_factor", safety_factor)
    ratio = _check_positive("orifice_diameter_ratio", orifice_diameter_ratio)
    g = _check_positive("gravity_fps2", gravity_fps2)
    if liquid_heel_fraction < 0.0 or liquid_heel_fraction >= 1.0:
        raise ValueError(
            f"liquid_heel_fraction must be in [0, 1) (got {liquid_heel_fraction})"
        )

    h0_abs = (initial_head_ft - elevation_ft) + h_atm
    hmin_abs = (min_allowable_head_ft - elevation_ft) + h_atm
    if hmin_abs <= 0.0:
        raise ValueError(
            f"Absolute minimum head must be > 0 ft (got {hmin_abs:.2f} ft)"
        )
    if h0_abs <= hmin_abs:
        raise ValueError(
            f"initial_head_ft ({initial_head_ft}) must exceed min_allowable_head_ft ({min_allowable_head_ft})"
        )

    area_ft2 = 0.25 * math.pi * (d_in / 12.0) ** 2
    q_cfs = q_gpm * GPM_TO_CFS
    v0 = q_cfs / area_ft2
    ke_ft_lbf = 0.5 * RHO_WATER_SLUG_FT3 * area_ft2 * length * v0 * v0

    # Net dimensionless deceleration work Psi = (Vmax/V0 - 1) - integral(H/H0 d(V/V0))
    r = hmin_abs / h0_abs
    vol_ratio = (1.0 / r) ** (1.0 / n)
    if abs(n - 1.0) < 1e-9:
        gas_work_dimless = math.log(1.0 / r)
    else:
        gas_work_dimless = (1.0 - r ** ((n - 1.0) / n)) / (n - 1.0)
    psi = (vol_ratio - 1.0) - gas_work_dimless

    v0_min_ft3 = (area_ft2 * length * v0 * v0) / (2.0 * g * h0_abs * psi)
    v0_rec_ft3 = v0_min_ft3 * sf
    vmax_gas_ft3 = v0_rec_ft3 * vol_ratio
    tank_vol_ft3 = vmax_gas_ft3 / (1.0 - liquid_heel_fraction)

    return {
        "pipeline_velocity_fps": v0,
        "pipeline_kinetic_energy_ft_lbf": ke_ft_lbf,
        "min_gas_volume_ft3": v0_min_ft3,
        "recommended_gas_volume_ft3": v0_rec_ft3,
        "max_expanded_gas_volume_ft3": vmax_gas_ft3,
        "recommended_tank_volume_ft3": tank_vol_ft3,
        "recommended_orifice_diameter_in": d_in * ratio,
        "recommended_loss_coeff_in": 2.5,
        "recommended_loss_coeff_out": 0.5,
        "polytropic_n": n,
    }


def size_air_valve(
    max_drain_flow_gpm: float,
    *,
    max_vacuum_psi: float = 3.0,
    discharge_coeff: float = 0.65,
    release_to_intake_ratio: float = 0.25,
    air_density_ratio: float = 0.0012,
) -> AirValveSizingResult:
    """Estimate air/vacuum intake and slow-release orifice diameters (AWWA M51 / Thorley).

    Sizes the intake orifice to admit air at volumetric rate equal to
    ``max_drain_flow_gpm`` without exceeding ``max_vacuum_psi`` differential, and
    recommends a smaller air-release orifice (``release_to_intake_ratio``) to
    mitigate secondary air-slam surge on refill.
    """
    q_gpm = _check_positive("max_drain_flow_gpm", max_drain_flow_gpm)
    dp_psi = _check_positive("max_vacuum_psi", max_vacuum_psi)
    cd = _check_positive("discharge_coeff", discharge_coeff)
    rel_ratio = _check_positive("release_to_intake_ratio", release_to_intake_ratio)
    rho_ratio = _check_positive("air_density_ratio", air_density_ratio)

    q_cfs = q_gpm * GPM_TO_CFS
    dp_psf = dp_psi * 144.0
    rho_air = RHO_WATER_SLUG_FT3 * rho_ratio
    v_air_fps = math.sqrt(2.0 * dp_psf / rho_air)
    area_ft2 = q_cfs / (cd * v_air_fps)
    area_in2 = area_ft2 * 144.0
    d_min_in = math.sqrt(4.0 * area_in2 / math.pi)
    d_nom_in = _next_standard_size(d_min_in, _STANDARD_AIR_VALVE_IN)

    return {
        "drain_flow_cfs": q_cfs,
        "min_intake_area_in2": area_in2,
        "min_intake_diameter_in": d_min_in,
        "nominal_intake_diameter_in": d_nom_in,
        "recommended_release_diameter_in": d_min_in * rel_ratio,
        "max_vacuum_psi": dp_psi,
    }


def size_relief_valve(
    relief_flow_gpm: float,
    set_pressure_psi: float,
    max_pressure_psi: float,
    *,
    backpressure_psi: float = 0.0,
    discharge_coeff: float = 0.62,
    gravity_fps2: float = G_FT_S2,
) -> ReliefValveSizingResult:
    """Estimate surge relief valve (SRV) orifice diameter from ``Q = Cd * A * sqrt(2*g*dH)``."""
    q_gpm = _check_positive("relief_flow_gpm", relief_flow_gpm)
    p_set = _check_positive("set_pressure_psi", set_pressure_psi)
    p_max = _check_positive("max_pressure_psi", max_pressure_psi)
    cd = _check_positive("discharge_coeff", discharge_coeff)
    g = _check_positive("gravity_fps2", gravity_fps2)

    if backpressure_psi < 0.0 or not math.isfinite(backpressure_psi):
        raise ValueError(f"backpressure_psi must be finite and >= 0 (got {backpressure_psi})")
    if p_max <= p_set:
        raise ValueError(
            f"max_pressure_psi ({p_max}) must exceed set_pressure_psi ({p_set})"
        )
    if p_set <= backpressure_psi:
        raise ValueError(
            f"set_pressure_psi ({p_set}) must exceed backpressure_psi ({backpressure_psi})"
        )

    q_cfs = q_gpm * GPM_TO_CFS
    dh_ft = (p_max - backpressure_psi) * PSI_TO_FT_EXACT
    area_ft2 = q_cfs / (cd * math.sqrt(2.0 * g * dh_ft))
    area_in2 = area_ft2 * 144.0
    d_min_in = math.sqrt(4.0 * area_in2 / math.pi)
    d_nom_in = _next_standard_size(d_min_in, _STANDARD_RELIEF_VALVE_IN)
    accum_pct = 100.0 * (p_max - p_set) / p_set

    return {
        "relief_flow_cfs": q_cfs,
        "driving_head_ft": dh_ft,
        "overpressure_accumulation_pct": accum_pct,
        "min_orifice_area_in2": area_in2,
        "min_orifice_diameter_in": d_min_in,
        "nominal_diameter_in": d_nom_in,
    }
