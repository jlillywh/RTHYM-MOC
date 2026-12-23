"""Extended Bergant & Simpson (1999) Adelaide column-separation verification (Item 10).

Extends the scalar peak and trace checks in ``test_dvcm_bergant_adelaide_*.py`` with:
1. Grid-refinement stability and mesh-independence study across N in {16, 32, 64}
   segments on both moderate (V0 = 0.3 m/s) and severe (V0 = 1.4 m/s) Adelaide cases.
2. True mid-pipe (x = L/2) transducer pressure & interior DVCM column-separation
   check via ``record_pipe_profiles=True`` and ``enable_interior_dvcm=True``.
3. Transient friction-model comparison (Steady, QuasiSteady, VardyBrownIIR,
   Vitkovsky) verifying identical primary Joukowsky peaks and stronger late-time
   unsteady-friction attenuation (Bergant, Simpson & Vitkovsky 2001).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm
from bergant_adelaide_verification_utils import (
    ELEV_DOWNSTREAM_M,
    P_ATM_KPA,
    PIPE_LENGTH_M,
    VALVE_CLOSURE_TIME_S,
    WAVE_SPEED_M_S,
    _kpa_gauge_from_head_ft,
    _linear_valve_schedule,
    _m_to_ft,
    _p_vapor_psi_gage,
    build_bergant_solver,
    load_reference,
)

pytestmark = pytest.mark.dvcm


def _run_bergant_grid(
    case_id: str,
    n_segments: int,
    *,
    friction_model: rm.TransientFrictionModel = rm.TransientFrictionModel.VardyBrownIIR,
    enable_interior_dvcm: bool = False,
    record_pipe_profiles: bool = False,
    total_time: float | None = None,
) -> tuple[dict, float]:
    ref = load_reference(case_id)
    v0 = float(ref["steady_velocity_m_s"])
    h_up = float(ref["upstream_head_m"])
    t_end = float(total_time if total_time is not None else ref["solver"]["total_time_s"])
    dt = (PIPE_LENGTH_M / WAVE_SPEED_M_S) / n_segments

    solver = build_bergant_solver(upstream_head_m=h_up, steady_velocity_m_s=v0)
    solver.set_max_wave_speed_distortion(-1.0)
    solver.set_valve_schedule("V_DN", _linear_valve_schedule(VALVE_CLOSURE_TIME_S, dt=dt))
    res = solver.run(
        total_time=t_end,
        dt=dt,
        p_vapor_psi=_p_vapor_psi_gage(),
        cavitation_model=rm.CavitationModel.DVCM,
        record_pipe_profiles=record_pipe_profiles,
        enable_interior_dvcm=enable_interior_dvcm,
        friction_model=friction_model,
    )
    return res, dt


@pytest.mark.parametrize("case_id", ["moderate_cavitation", "severe_cavitation"])
def test_bergant_adelaide_grid_refinement_stability_and_peak_consistency(case_id: str) -> None:
    """N in {16, 32, 64} stays finite, non-negative cavity volume, and consistent primary Joukowsky peak."""
    ref = load_reference(case_id)
    v0 = float(ref["steady_velocity_m_s"])
    elev_v_ft = _m_to_ft(ELEV_DOWNSTREAM_M)
    t_travel = PIPE_LENGTH_M / WAVE_SPEED_M_S  # ~0.0282 s

    first_peaks_kpa: list[float] = []
    max_peaks_kpa: list[float] = []

    for n_seg in (16, 32, 64):
        res, _ = _run_bergant_grid(case_id, n_seg)
        t = np.asarray(res["time"])
        h_v = np.asarray(res["node_head"]["V_DN"])
        vc = np.asarray(res["node_cavity_volume"]["V_DN"])

        assert np.all(np.isfinite(h_v)), f"{case_id} N={n_seg}: non-finite valve head"
        assert np.all(np.isfinite(vc)) and float(np.min(vc)) >= -1e-12

        p_abs_kpa = np.array([_kpa_gauge_from_head_ft(h, elev_v_ft) + P_ATM_KPA for h in h_v])
        # Primary Joukowsky plateau: t in [VALVE_CLOSURE_TIME_S, 2*L/a]
        win_first = (t >= VALVE_CLOSURE_TIME_S) & (t <= 1.8 * t_travel)
        first_peaks_kpa.append(float(np.max(p_abs_kpa[win_first])))
        max_peaks_kpa.append(float(np.max(p_abs_kpa[t >= 0.02])))

        if case_id == "severe_cavitation":
            # Severe case must open and collapse a substantial vapor cavity at every grid level
            assert float(np.max(vc)) > 0.0, f"severe N={n_seg}: expected vapor cavity at V_DN"
            assert int(res["node_cavity_collapse_count"]["V_DN"][-1]) >= 1

    # Primary Joukowsky surge is mesh-independent within 3% across N=16, 32, 64
    spread_rel = (max(first_peaks_kpa) - min(first_peaks_kpa)) / first_peaks_kpa[-1]
    assert spread_rel < 0.03, (
        f"{case_id}: primary Joukowsky peak spread {spread_rel:.2%} across N=16,32,64: {first_peaks_kpa}"
    )

    # Check primary surge rise against analytical Joukowsky dP = rho * a * V0 (~998 * 1319 * V0 / 1000 kPa)
    # Using copper Korteweg wave speed computed by solver
    dp_jouk_kpa = 998.2 * WAVE_SPEED_M_S * v0 / 1000.0
    p0_abs_kpa = P_ATM_KPA + (float(ref["upstream_head_m"]) - ELEV_DOWNSTREAM_M) * 9.81
    assert abs((first_peaks_kpa[-1] - p0_abs_kpa) - dp_jouk_kpa) / dp_jouk_kpa < 0.12, (
        f"{case_id}: primary peak rise {first_peaks_kpa[-1] - p0_abs_kpa:.1f} kPa vs Joukowsky {dp_jouk_kpa:.1f} kPa"
    )


def test_bergant_adelaide_severe_midpoint_transducer_and_interior_dvcm() -> None:
    """True mid-pipe (x=L/2) profile on severe Adelaide rig captures wave arrival, interior cavitation, and rebound."""
    res, _ = _run_bergant_grid(
        "severe_cavitation",
        n_segments=32,
        enable_interior_dvcm=True,
        record_pipe_profiles=True,
        total_time=0.6,
    )
    t = np.asarray(res["time"])
    p_prof_psi = np.asarray(res["pipe_profile_pressure"]["P_MAIN"])
    vc_prof = np.asarray(res["pipe_profile_cavity_volume"]["P_MAIN"])
    mid_j = p_prof_psi.shape[1] // 2

    p_mid_kpa = p_prof_psi[:, mid_j] * 6.894757
    p_mid_init = float(p_mid_kpa[0])

    # 1. Initial closure wave reaches midpoint near t = L/(2a) ~ 0.0141 s (after closure starts at t=0)
    t_mid_wave = 0.5 * (PIPE_LENGTH_M / WAVE_SPEED_M_S)
    # Before wave arrives (t < 0.010 s), midpoint pressure stays near initial steady pressure
    pre_mask = t < 0.010
    assert float(np.max(np.abs(p_mid_kpa[pre_mask] - p_mid_init))) < 25.0
    # After wave arrives (t in [t_mid_wave, t_mid_wave + 0.025 s]), midpoint surges strongly upward
    surge_mask = (t >= t_mid_wave) & (t <= t_mid_wave + 0.025)
    assert float(np.max(p_mid_kpa[surge_mask])) > p_mid_init + 1200.0, (
        f"Expected strong midpoint Joukowsky rise (> +1200 kPa), got {np.max(p_mid_kpa[surge_mask]) - p_mid_init:.1f} kPa"
    )

    # 2. Midpoint drops to vapor floor and forms a non-negative interior vapor cavity under severe cavitation
    assert float(np.min(p_mid_kpa)) < -80.0, f"Expected midpoint vapor pressure drop, got min {np.min(p_mid_kpa):.1f} kPa"
    assert float(np.max(vc_prof[:, mid_j])) > 0.0, "Expected interior DVCM cavity at Bergant pipe midpoint"
    assert float(np.min(vc_prof)) >= -1e-12
    assert np.all(np.isfinite(p_prof_psi))

    # 3. Secondary rebound peak after midpoint cavity reaches > 800 kPa gauge
    i_min = int(np.argmin(p_mid_kpa))
    assert float(np.max(p_mid_kpa[i_min:])) > 800.0


def test_bergant_adelaide_friction_model_ordering() -> None:
    """All friction models agree on primary Joukowsky peak; unsteady models damp late oscillation more than Steady."""
    models = {
        "Steady": rm.TransientFrictionModel.Steady,
        "QuasiSteady": rm.TransientFrictionModel.QuasiSteady,
        "VardyBrownIIR": rm.TransientFrictionModel.VardyBrownIIR,
        "Vitkovsky": rm.TransientFrictionModel.Vitkovsky,
    }
    elev_v_ft = _m_to_ft(ELEV_DOWNSTREAM_M)
    t_travel = PIPE_LENGTH_M / WAVE_SPEED_M_S

    first_peaks: dict[str, float] = {}
    late_swings: dict[str, float] = {}

    for name, fm in models.items():
        res, _ = _run_bergant_grid("moderate_cavitation", n_segments=64, friction_model=fm, total_time=0.6)
        t = np.asarray(res["time"])
        h_v = np.asarray(res["node_head"]["V_DN"])
        p_kpa = np.array([_kpa_gauge_from_head_ft(h, elev_v_ft) for h in h_v])

        win_first = (t >= VALVE_CLOSURE_TIME_S) & (t <= 1.8 * t_travel)
        win_late = (t >= 0.40) & (t <= 0.60)
        first_peaks[name] = float(np.max(p_kpa[win_first]))
        late_swings[name] = float(np.max(p_kpa[win_late]) - np.min(p_kpa[win_late]))
        assert math.isfinite(first_peaks[name]) and math.isfinite(late_swings[name])

    # Primary Joukowsky peak agrees across all 4 friction models within 3%
    ref_peak = first_peaks["Steady"]
    for name, pk in first_peaks.items():
        assert abs(pk - ref_peak) / ref_peak < 0.03, (
            f"{name} primary peak {pk:.1f} kPa differs > 3% from Steady {ref_peak:.1f} kPa"
        )

    # Unsteady friction (VardyBrownIIR & Vitkovsky) damps late-time oscillation more than Steady
    assert late_swings["VardyBrownIIR"] < late_swings["Steady"], (
        f"Expected VardyBrownIIR late swing ({late_swings['VardyBrownIIR']:.1f}) < Steady ({late_swings['Steady']:.1f})"
    )
    assert late_swings["Vitkovsky"] < late_swings["Steady"], (
        f"Expected Vitkovsky late swing ({late_swings['Vitkovsky']:.1f}) < Steady ({late_swings['Steady']:.1f})"
    )
