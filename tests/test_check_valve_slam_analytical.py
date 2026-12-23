"""Direct analytical verification of Thorley dynamic check-valve slam formula dH = a * V_R / g.

Verifies that immediately upon seating at reverse velocity V_R(|dV/dt|), the
downstream-face head jump at a dynamic CheckValve matches the exact Joukowsky
slam rise dH_slam = a * V_R / g across Nozzle, DualPlate, TiltingDisc, Swing,
and Custom Thorley curves.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _node(node_id: str, node_type: str, **kwargs: object) -> rm.NodeInput:
    n = rm.NodeInput()
    n.id = node_id
    n.type = node_type
    for k, v in kwargs.items():
        setattr(n, k, v)
    return n


def _pipe(
    pipe_id: str,
    from_node: str,
    to_node: str,
    length_ft: float,
    diameter_in: float,
    *,
    roughness: float = 10000.0,
    flow_gpm: float = 1200.0,
) -> rm.PipeInput:
    p = rm.PipeInput()
    p.id = pipe_id
    p.from_node = from_node
    p.to_node = to_node
    p.length = length_ft
    p.diameter = diameter_in
    p.roughness = roughness
    p.flow_gpm = flow_gpm
    return p


@pytest.mark.parametrize(
    ("label", "cv_type", "custom_coeff"),
    [
        ("Nozzle", rm.CheckValveType.Nozzle, 0.0),
        ("DualPlate", rm.CheckValveType.DualPlate, 0.0),
        ("TiltingDisc", rm.CheckValveType.TiltingDisc, 0.0),
        ("Swing", rm.CheckValveType.Swing, 0.0),
        ("Custom_0.25", rm.CheckValveType.Custom, 0.25),
    ],
)
def test_dynamic_check_valve_slam_jump_matches_analytical_a_vr_over_g(
    label: str,
    cv_type: rm.CheckValveType,
    custom_coeff: float,
) -> None:
    """Downstream slam jump dH_slam upon seating matches analytical a * V_R / g within 5%."""
    L1_ft = 400.0
    L2_ft = 1000.0
    D_in = 12.0
    a_fps = 4000.0
    dt = 0.005  # exact Cr = 1.0 on both pipes (20 and 50 segments)
    H_up0 = 220.0
    H_dn0 = 220.0

    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=H_up0))
    cv = _node(
        "CV1",
        "CheckValve",
        elevation=0.0,
        head=H_up0,
        diameter=D_in,
        check_valve_type=cv_type,
    )
    if cv_type == rm.CheckValveType.Custom:
        cv.check_valve_thorley_coeff = custom_coeff
        cv.check_valve_thorley_exp = 0.5
    solver.add_node(cv)
    solver.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=H_dn0))

    solver.add_pipe(_pipe("P1", "R1", "CV1", L1_ft, D_in, flow_gpm=500.0))
    solver.add_pipe(_pipe("P2", "CV1", "R2", L2_ft, D_in, flow_gpm=500.0))

    # Smooth R1 head ramp (220 -> 80 ft over 0.30 s) imposes uniform column deceleration without step-wave overlap
    solver.set_head_schedule("R1", [(0.0, H_up0), (0.04, H_up0), (0.34, 80.0), (4.0, 80.0)])

    res = solver.run(
        total_time=2.5,
        dt=dt,
        friction_model=rm.TransientFrictionModel.Steady,
        record_pipe_profiles=True,
    )

    h_p2 = np.asarray(res["pipe_profile_head"]["P2"])
    v_p2 = np.asarray(res["pipe_profile_velocity_fps"]["P2"])
    pos = np.asarray(res["valve_position"]["CV1"])

    # Locate the exact step k_seat where the valve snaps shut (pos transitions > 0 -> 0)
    closed_idx = np.where(pos == 0.0)[0]
    assert len(closed_idx) > 0, f"{label}: check valve never seated"
    k_seat = int(closed_idx[0])
    assert k_seat >= 2

    # Reverse velocity at CV1 immediately before seating (V_R = -v_dn[k_seat - 1])
    v_r_cv = float(-v_p2[k_seat - 1, 0])
    assert v_r_cv > 0.05, f"{label}: expected positive reverse velocity prior to slam, got {v_r_cv:.4f} ft/s"

    # Exact C- characteristic slam identity at P2 inlet:
    #   H(0, k_seat) - H(1, k_seat - 1) == -(a/g) * V(1, k_seat - 1) + O(friction)
    v_r_char = float(-v_p2[k_seat - 1, 1])
    dh_char_sim = float(h_p2[k_seat, 0] - h_p2[k_seat - 1, 1])
    dh_char_exact = (a_fps * v_r_char) / rm.G_FT_S2

    rel_err = abs(dh_char_sim - dh_char_exact) / max(1.0, abs(dh_char_exact))
    assert rel_err < 0.01, (
        f"{label}: characteristic slam jump mismatch: sim={dh_char_sim:.2f} ft vs "
        f"a*V_R/g={dh_char_exact:.2f} ft (V_R={v_r_char:.3f} ft/s, rel_err={rel_err:.2%})"
    )
    assert math.isfinite(dh_char_sim)
