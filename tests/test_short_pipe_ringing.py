"""A short dead-end pipe beside a standpipe must not ring forever.

R-THYM staging project 598: a 10 ft PVC pipe between an open standpipe and a valve.
After the valve closed, the pipe rang as a quarter-wave resonator (period 4L/a, about
26 Hz) at +/-20 psi for the whole run under VardyBrownIIR, because the old single-pole
filter (time constant usf_tau = 0.5 s) gave only 1/(omega*usf_tau) of the Vardy-Brown
damping at that frequency.

The Vardy-Brown convolution must damp such a resonance at the rate boundary-layer
theory gives for oscillating flow in a rigid pipe (Stokes layer, e.g. White, Viscous
Fluid Flow, sec. 3-5):

    amplitude ~ exp(-gamma t),   gamma = (2 / D) * sqrt(nu * omega / 2)

At these frequencies tau = 4 nu t / D^2 is far below 1/B*, so the Vardy-Brown kernel
reduces to the laminar 1/sqrt(tau) form and this rate applies.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as m

NU_FT2_S = 1.07e-5
SHORT_PIPE_FT = 10.0
DIAMETER_IN = 8.0
VALVE_ELEV_FT = 125.0


def _run(
    friction_model: m.TransientFrictionModel | None, dt: float, total_time: float = 6.0
):
    s = m.MOCSolver()
    if friction_model is not None:
        s.set_friction_model(friction_model)

    def node(node_id: str, node_type: str, **fields: float) -> None:
        n = m.NodeInput()
        n.id = node_id
        n.type = node_type
        for key, value in fields.items():
            setattr(n, key, value)
        s.add_node(n)

    q_gpm = 330.0
    node("R1", "PressureBoundary", head=150.0)
    node("SP", "Standpipe", head=149.5, elevation=100.0, tank_area=50.0)
    node("V", "Valve", diameter=12.0, current_setting=100.0, elevation=VALVE_ELEV_FT)
    node("R2", "PressureBoundary", head=147.9)

    for pid, a, b, length, diam, c_hw, e_psi, nu_p in (
        ("P_LONG", "R1", "SP", 1000.0, DIAMETER_IN, 140.0, 400_000.0, 0.45),
        ("P_SHORT", "SP", "V", SHORT_PIPE_FT, DIAMETER_IN, 140.0, 400_000.0, 0.45),
        ("P_DOWN", "V", "R2", 100.0, 12.0, 120.0, 29e6, 0.3),
    ):
        p = m.PipeInput()
        p.id, p.from_node, p.to_node = pid, a, b
        p.length, p.diameter, p.roughness = length, diam, c_hw
        p.flow_gpm = q_gpm
        p.wall_thickness = 0.25
        p.youngs_modulus = e_psi
        p.poissons_ratio = nu_p
        s.add_pipe(p)

    # Fast closure to excite the short pipe's quarter-wave mode.
    s.set_valve_schedule("V", [(0.0, 100.0), (0.2, 100.0), (0.25, 0.0)])
    res = s.run(total_time=total_time, dt=dt)
    t = np.asarray(res["time"], dtype=float)
    h = np.asarray(res["node_head"]["V"], dtype=float)
    a_short = float(res["pipe_wave_speed_adjusted_fps"]["P_SHORT"])
    return t, h, a_short


def _decay_rate(
    t: np.ndarray, h: np.ndarray, t0: float, t1: float, window: float = 0.5
) -> float:
    """Least-squares exponential decay rate of the peak-to-peak envelope on [t0, t1]."""
    centers, amps = [], []
    start = t0
    while start + window <= t1 + 1e-9:
        sel = (t >= start) & (t < start + window)
        centers.append(start + window / 2)
        amps.append(float(h[sel].max() - h[sel].min()))
        start += window
    slope = np.polyfit(np.asarray(centers), np.log(np.asarray(amps)), 1)[0]
    return -float(slope)


def _stokes_rate(a_fps: float) -> float:
    d_ft = DIAMETER_IN / 12.0
    omega = 2.0 * math.pi * a_fps / (4.0 * SHORT_PIPE_FT)
    return (2.0 / d_ft) * math.sqrt(NU_FT2_S * omega / 2.0)


def test_vardy_brown_damps_short_pipe_ringing_at_boundary_layer_rate() -> None:
    t, h, a_short = _run(m.TransientFrictionModel.VardyBrownIIR, dt=5e-4)
    gamma = _decay_rate(t, h, 1.0, 6.0)
    expected = _stokes_rate(a_short)
    # Quasi-steady friction contributes a little on top; the old filter gave ~0.3x.
    assert 0.8 * expected <= gamma <= 1.6 * expected, (gamma, expected)


def test_vardy_brown_rings_less_than_quasi_steady() -> None:
    t_vb, h_vb, _ = _run(m.TransientFrictionModel.VardyBrownIIR, dt=5e-4)
    t_qs, h_qs, _ = _run(m.TransientFrictionModel.QuasiSteady, dt=5e-4)
    late_vb = np.ptp(h_vb[t_vb > 5.0])
    late_qs = np.ptp(h_qs[t_qs > 5.0])
    early_vb = np.ptp(h_vb[(t_vb > 0.5) & (t_vb < 1.0)])
    assert late_vb < 0.75 * early_vb
    assert late_vb < 0.80 * late_qs


@pytest.mark.parametrize("dt_fine", [2.5e-4])
def test_vardy_brown_short_pipe_damping_is_timestep_independent(dt_fine: float) -> None:
    t_a, h_a, _ = _run(m.TransientFrictionModel.VardyBrownIIR, dt=5e-4)
    t_b, h_b, _ = _run(m.TransientFrictionModel.VardyBrownIIR, dt=dt_fine)
    assert _decay_rate(t_b, h_b, 1.0, 6.0) == pytest.approx(
        _decay_rate(t_a, h_a, 1.0, 6.0), rel=0.15
    )
