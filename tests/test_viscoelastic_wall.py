"""Viscoelastic pipe wall (Kelvin-Voigt creep) for plastic pipes.

Reference case: the Imperial College HDPE rig of Covas et al. (2005), with the creep
coefficients tabulated in Keramat et al. (2012), Table 7. PVC coefficients: Bergant,
Hou, Keramat & Tijsseling (2011), CASA-report 11-51, TU Eindhoven.
"""

from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as m

M_TO_FT = 3.28084
PA_PER_PSI = 6894.757

# Covas et al. (2005): 277 m, 50.6 mm ID, 6.3 mm wall, E0 = 1.43 GPa, nu = 0.46,
# Q0 = 1.01 l/s, reservoir 45 m.
HDPE_CREEP = [(1.057e-10, 0.05), (1.054e-10, 0.5), (0.9051e-10, 1.5), (0.2617e-10, 5.0), (0.7456e-10, 10.0)]
PVC_CREEP = [(0.0848e-10, 0.05), (0.1136e-10, 0.5)]
HDPE_E_PSI = 1.43e9 / PA_PER_PSI
Q_GPM = 1.01e-3 * 15850.32
CLOSE_AT_S = 0.5


def _build(creep, youngs_psi=HDPE_E_PSI, total_close_s=0.09):
    """Reservoir - 277 m HDPE pipe - valve - short pipe - outlet, at steady flow."""
    d_in, e_in, length_ft, head_ft = 50.6 / 25.4, 6.3 / 25.4, 277.0 * M_TO_FT, 45.0 * M_TO_FT
    hf = lambda length: 10.44 * length * Q_GPM ** 1.852 / (140.0 ** 1.852 * d_in ** 4.871)

    solver = m.MOCSolver()
    solver.set_friction_model(m.TransientFrictionModel.QuasiSteady)
    res = m.NodeInput(); res.id = "R"; res.type = "PressureBoundary"; res.head = head_ft
    valve = m.NodeInput(); valve.id = "V"; valve.type = "Valve"; valve.diameter = d_in; valve.current_setting = 100.0
    out = m.NodeInput(); out.id = "O"; out.type = "PressureBoundary"; out.head = head_ft - hf(length_ft + 10.0)

    pipe = m.PipeInput()
    pipe.id, pipe.from_node, pipe.to_node = "P", "R", "V"
    pipe.length, pipe.diameter, pipe.roughness, pipe.flow_gpm = length_ft, d_in, 140.0, Q_GPM
    pipe.wall_thickness, pipe.youngs_modulus, pipe.poissons_ratio = e_in, youngs_psi, 0.46
    for compliance, tau in creep:
        pipe.add_creep_element(compliance, tau)
    tail = m.PipeInput()
    tail.id, tail.from_node, tail.to_node = "T", "V", "O"
    tail.length, tail.diameter, tail.roughness, tail.flow_gpm = 10.0, d_in, 140.0, Q_GPM

    for node in (res, valve, out):
        solver.add_node(node)
    solver.add_pipe(pipe)
    solver.add_pipe(tail)
    solver.set_valve_schedule("V", [(0.0, 100.0), (CLOSE_AT_S, 100.0), (CLOSE_AT_S + total_close_s, 0.0)])
    return solver


def _valve_head(solver, total_time=20.0, dt=0.002):
    res = solver.run(total_time=total_time, dt=dt)
    return np.array(res["time"]), np.array(res["node_head"]["V"])


def _half_range(t, h, t0, t1):
    w = h[(t >= t0) & (t < t1)]
    return (w.max() - w.min()) / 2.0


def _period_and_amplitude(t, h):
    keep = t > CLOSE_AT_S + 0.1
    t, h = t[keep], h[keep] - h[keep].mean()
    upward = t[1:][(h[:-1] < 0.0) & (h[1:] >= 0.0)]
    return float(np.diff(upward).mean()), float((h.max() - h.min()) / 2.0)


def _downward_period(t, h):
    d = h - h[t < CLOSE_AT_S].mean()
    keep = (t > CLOSE_AT_S) & (t < CLOSE_AT_S + 8.0)
    tt, dd = t[keep], d[keep]
    down = tt[1:][(dd[:-1] >= 0.0) & (dd[1:] < 0.0)]
    return float(np.diff(down).mean())


def test_no_creep_is_unchanged() -> None:
    _, h0 = _valve_head(_build([]), total_time=4.0)
    zero = _build([(0.0, 0.5)])  # zero compliance switches the wall model off
    _, h1 = _valve_head(zero, total_time=4.0)
    np.testing.assert_array_equal(h0, h1)


def test_steady_state_holds_with_creep() -> None:
    _, h = _valve_head(_build(HDPE_CREEP), total_time=CLOSE_AT_S)
    assert np.ptp(h) < 1e-6  # strain is measured from the steady heads


def test_instant_creep_matches_softer_elastic_pipe() -> None:
    """tau -> 0: creep is extra instant compliance, so the pipe rings like an elastic
    pipe with 1/E_eff = 1/E + J (analytic, Korteweg wave speed)."""
    extra = 2.0e-10
    e_eff_psi = 1.0 / (1.0 / 1.43e9 + extra) / PA_PER_PSI
    creep_p, creep_a = _period_and_amplitude(*_valve_head(_build([(extra, 1e-5)]), total_time=12.0))
    soft_p, soft_a = _period_and_amplitude(*_valve_head(_build([], youngs_psi=e_eff_psi), total_time=12.0))
    assert creep_p == pytest.approx(soft_p, rel=0.005)
    assert creep_a == pytest.approx(soft_a, rel=0.01)


def test_hdpe_creep_damps_and_delays_the_surge() -> None:
    t, elastic = _valve_head(_build([]))
    _, visco = _valve_head(_build(HDPE_CREEP))
    # Dispersion: a lower first peak and a longer period (spacing of the downward
    # crossings of the steady head: about 2.45 s elastic, 2.7 s with creep).
    assert visco.max() < elastic.max()
    assert _downward_period(t, visco) > 1.05 * _downward_period(t, elastic)
    # Damping: by 18-20 s the HDPE wall has taken out most of what remains in an elastic pipe.
    assert _half_range(t, visco, 18.0, 20.0) < 0.3 * _half_range(t, elastic, 18.0, 20.0)


def test_pvc_damps_less_than_hdpe() -> None:
    t, elastic = _valve_head(_build([]))
    _, pvc = _valve_head(_build(PVC_CREEP))
    _, hdpe = _valve_head(_build(HDPE_CREEP))
    late = lambda h: _half_range(t, h, 18.0, 20.0)
    assert late(hdpe) < late(pvc) < late(elastic)


@pytest.mark.parametrize("creep", [[(1e-10, 0.0)], [(-1e-10, 0.5)], [(float("nan"), 0.5)]])
def test_bad_creep_values_are_refused(creep) -> None:
    with pytest.raises((ValueError, RuntimeError)):
        _valve_head(_build(creep), total_time=0.1)


def test_mismatched_lists_are_refused() -> None:
    solver = _build([])
    pipe = m.PipeInput()
    pipe.id, pipe.from_node, pipe.to_node = "X", "R", "V"
    pipe.creep_compliance = [1e-10, 1e-10]
    pipe.retardation_times = [0.5]
    solver.add_pipe(pipe)
    with pytest.raises((ValueError, RuntimeError)):
        solver.run(total_time=0.1, dt=0.002)
