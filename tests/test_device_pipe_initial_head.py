"""A long pipe leaving an inline device must start on its steady friction slope.

A Valve or Pump node stores one head (its upstream face). Until 2026-12 a pipe leaving such a
node, or entering one from a junction, started flat at the head of its other end, which left the
whole pipe out of balance by its friction loss at t = 0. Two open valves joined by a 2,433 ft main
(TSNet's Tnet3: VALVE-178 to VALVE-179, 16 ft/s) then threw a 120 GPM surge with nothing changing.
"""

import numpy as np
import pytest
import rthym_moc

Q_GPM = 5600.0
D_IN = 12.0
C_HW = 140.0


def _hf(length_ft):
    """Hazen-Williams head loss, the same formula the engine uses for its initial state."""
    return 10.44 * length_ft * Q_GPM ** 1.852 / (C_HW ** 1.852 * D_IN ** 4.871)


def _node(node_id, node_type, **kwargs):
    node = rthym_moc.NodeInput()
    node.id = node_id
    node.type = node_type
    for key, value in kwargs.items():
        setattr(node, key, value)
    return node


def _pipe(pipe_id, a, b, length):
    pipe = rthym_moc.PipeInput()
    pipe.id = pipe_id
    pipe.from_node = a
    pipe.to_node = b
    pipe.length = length
    pipe.diameter = D_IN
    pipe.roughness = C_HW
    pipe.flow_gpm = Q_GPM
    return pipe


def _quiet_run(middle_type):
    """R1 - 291 ft - V1 - 2433 ft - <middle> - 1845 ft - R2, all heads at the steady state."""
    lengths = (291.0, 2433.0, 1845.0)
    h_r2 = 1000.0
    h_mid = h_r2 + _hf(lengths[2])
    h_v1 = h_mid + _hf(lengths[1])
    h_r1 = h_v1 + _hf(lengths[0])
    solver = rthym_moc.MOCSolver()
    solver.set_friction_model(rthym_moc.TransientFrictionModel.QuasiSteady)
    solver.add_node(_node("R1", "PressureBoundary", head=h_r1))
    solver.add_node(_node("V1", "Valve", head=h_v1, diameter=D_IN, current_setting=100.0))
    if middle_type == "Valve":
        solver.add_node(_node("M", "Valve", head=h_mid, diameter=D_IN, current_setting=100.0))
    else:
        solver.add_node(_node("M", "Junction", head=h_mid))
    solver.add_node(_node("R2", "PressureBoundary", head=h_r2))
    solver.add_pipe(_pipe("P1", "R1", "V1", lengths[0]))
    solver.add_pipe(_pipe("P2", "V1", "M", lengths[1]))
    solver.add_pipe(_pipe("P3", "M", "R2", lengths[2]))
    return solver.run(total_time=2.0, dt=0.002)


@pytest.mark.parametrize("middle_type", ["Valve", "Junction"])
def test_pipe_leaving_open_valve_starts_at_steady_state(middle_type):
    res = _quiet_run(middle_type)
    for pid in ("P1", "P2", "P3"):
        q = np.asarray(res["pipe_flow_gpm"][pid])
        drift = float(np.max(np.abs(q - Q_GPM)))
        # Before the fix: about 120 GPM on P1 in the first step (two valves); with a junction in
        # the middle, P2 started flat across 133 ft of friction loss.
        assert drift < 0.005 * Q_GPM, f"{middle_type}: {pid} drifts {drift:.1f} GPM from {Q_GPM} GPM at rest"
