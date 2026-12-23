"""Independent analytical wave-mechanics verification suite (Milestone 1).

Verifies RTHYM-MOC against closed-form 1-D acoustic / water-hammer wave
transmission and reflection laws (Wylie & Streeter 1993 Ch. 3; Chaudhry 2014 Ch. 2):

1. Series pipe transition (diameter contraction, diameter expansion, and
   pipe-material wave-speed impedance jump):
     T = 2*Y1 / (Y1 + Y2),   R = (Y1 - Y2) / (Y1 + Y2),   Y_i = A_i / a_i.
2. Branched 3-pipe Y-junction (symmetric and asymmetric diameters):
     T = 2*Y1 / (Y1 + Y2 + Y3),   R = (Y1 - Y2 - Y3) / (Y1 + Y2 + Y3),
     and branch acoustic flow split dQ2 / dQ3 = Y2 / Y3.
3. Dead-end pressure doubling:
     dH_dead = 2 * dH_inc  (R = +1, T = 2).
4. Matched-impedance non-reflecting terminal valve:
     linearized orifice impedance R_v = 2*H0/Q0 == B_c = a/(g*A) absorbs a small
     incident pulse with near-zero reflection (|Gamma| < 0.03), contrasting with
     over-damped (Gamma -> +1) and under-damped (Gamma -> -1) orifices.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

import rthym_moc as rm


def _make_node(node_id: str, node_type: str, **kwargs: float) -> rm.NodeInput:
    node = rm.NodeInput()
    node.id = node_id
    node.type = node_type
    for k, v in kwargs.items():
        setattr(node, k, v)
    return node


def _make_pipe(
    pipe_id: str,
    from_node: str,
    to_node: str,
    length_ft: float,
    diameter_in: float,
    *,
    roughness: float = 10000.0,
    flow_gpm: float = 0.0,
    youngs_modulus: float = 0.0,
    wall_thickness: float = 0.25,
    poissons_ratio: float = 0.3,
) -> rm.PipeInput:
    pipe = rm.PipeInput()
    pipe.id = pipe_id
    pipe.from_node = from_node
    pipe.to_node = to_node
    pipe.length = length_ft
    pipe.diameter = diameter_in
    pipe.roughness = roughness
    pipe.flow_gpm = flow_gpm
    pipe.youngs_modulus = youngs_modulus
    pipe.wall_thickness = wall_thickness
    pipe.poissons_ratio = poissons_ratio
    return pipe


@pytest.mark.parametrize(
    ("label", "d1_in", "d2_in", "e1_psi", "e2_psi"),
    [
        ("contraction_24_to_12", 24.0, 12.0, 0.0, 0.0),
        ("expansion_12_to_24", 12.0, 24.0, 0.0, 0.0),
        ("material_steel_to_hdpe", 12.0, 12.0, 29_000_000.0, 200_000.0),
    ],
)
def test_series_pipe_transmission_and_reflection_exact(
    label: str,
    d1_in: float,
    d2_in: float,
    e1_psi: float,
    e2_psi: float,
) -> None:
    """Series-pipe impedance jump matches analytical T and R within 0.3%."""
    h0 = 200.0
    dh_inc = 20.0
    dt = 0.005
    L1 = 2000.0
    L2 = 2000.0

    solver = rm.MOCSolver()
    solver.set_max_wave_speed_distortion(-1.0)
    solver.add_node(_make_node("R1", "PressureBoundary", head=h0))
    solver.add_node(_make_node("J1", "Junction", head=h0, demand=0.0))
    solver.add_node(_make_node("R2", "PressureBoundary", head=h0))
    solver.add_pipe(
        _make_pipe("P1", "R1", "J1", L1, d1_in, youngs_modulus=e1_psi, wall_thickness=0.5)
    )
    solver.add_pipe(
        _make_pipe("P2", "J1", "R2", L2, d2_in, youngs_modulus=e2_psi, wall_thickness=0.5)
    )
    solver.set_head_schedule("R1", [(0.0, h0), (dt, h0 + dh_inc), (5.0, h0 + dh_inc)])

    res = solver.run(
        total_time=2.5,
        dt=dt,
        friction_model=rm.TransientFrictionModel.Steady,
        record_pipe_profiles=True,
    )

    # Use actual Courant-adjusted wave speeds for exact impedance ratio Y = A / a
    a1 = res["pipe_wave_speed_adjusted_fps"]["P1"]
    a2 = res["pipe_wave_speed_adjusted_fps"]["P2"]
    A1 = math.pi * (d1_in / 24.0) ** 2
    A2 = math.pi * (d2_in / 24.0) ** 2
    Y1 = A1 / a1
    Y2 = A2 / a2
    T_exact = 2.0 * Y1 / (Y1 + Y2)
    R_exact = (Y1 - Y2) / (Y1 + Y2)

    t = np.asarray(res["time"])
    h_j1 = np.asarray(res["node_head"]["J1"])
    t_arr = L1 / a1
    t_ret = min(3.0 * L1 / a1, L1 / a1 + 2.0 * L2 / a2)
    # Sample midpoint of the clean plateau after wave arrives at J1 and before any boundary reflection
    t_sample = 0.5 * (t_arr + t_ret)
    idx_j = int(np.argmin(np.abs(t - t_sample)))
    dh_j_sim = float(h_j1[idx_j] - h0)
    T_sim = dh_j_sim / dh_inc

    assert abs(T_sim - T_exact) / T_exact < 0.003, (
        f"{label}: junction transmission T mismatch: sim={T_sim:.5f} vs exact={T_exact:.5f}"
    )

    # Verify reflected wave back at midpoint of P1 after reflection passes (1.5*L1/a1 < t < 2.5*L1/a1)
    h_p1_prof = np.asarray(res["pipe_profile_head"]["P1"])
    mid_idx_p1 = h_p1_prof.shape[1] // 2
    t_mid_incident = 0.75 * (L1 / a1)
    t_mid_reflected = min(2.0 * L1 / a1, L1 / a1 + 0.5 * L1 / a1 + 0.25 * (t_ret - t_arr))
    # Before reflection hits midpoint: head rise == dh_inc
    dh_p1_inc = float(h_p1_prof[int(np.argmin(np.abs(t - t_mid_incident))), mid_idx_p1] - h0)
    assert abs(dh_p1_inc - dh_inc) / dh_inc < 0.003, (
        f"{label}: incident wave at P1 midpoint mismatch: sim={dh_p1_inc:.3f} vs {dh_inc:.3f}"
    )
    # After reflection passes midpoint: head rise == (1 + R) * dh_inc == T * dh_inc
    if t_mid_reflected < t_ret:
        dh_p1_tot = float(h_p1_prof[int(np.argmin(np.abs(t - t_mid_reflected))), mid_idx_p1] - h0)
        R_sim = (dh_p1_tot - dh_inc) / dh_inc
        assert abs(R_sim - R_exact) < 0.005, (
            f"{label}: reflected coefficient R mismatch: sim={R_sim:.5f} vs exact={R_exact:.5f}"
        )


@pytest.mark.parametrize(
    ("label", "d1_in", "d2_in", "d3_in"),
    [
        ("symmetric_12_12_12", 12.0, 12.0, 12.0),
        ("asymmetric_18_12_8", 18.0, 12.0, 8.0),
    ],
)
def test_branched_three_pipe_y_junction_transmission_and_flow_split(
    label: str,
    d1_in: float,
    d2_in: float,
    d3_in: float,
) -> None:
    """Branched 3-pipe Y-junction matches exact T = 2*Y1/(Y1+Y2+Y3) and flow split Y2/Y3 within 0.3%."""
    h0 = 200.0
    dh_inc = 20.0
    dt = 0.005
    L = 2000.0  # a = 4000 ft/s -> 100 segments, exact Cr = 1.0, L/a = 0.5 s

    solver = rm.MOCSolver()
    solver.add_node(_make_node("R1", "PressureBoundary", head=h0))
    solver.add_node(_make_node("J1", "Junction", head=h0, demand=0.0))
    solver.add_node(_make_node("R2", "PressureBoundary", head=h0))
    solver.add_node(_make_node("R3", "PressureBoundary", head=h0))
    solver.add_pipe(_make_pipe("P1", "R1", "J1", L, d1_in))
    solver.add_pipe(_make_pipe("P2", "J1", "R2", L, d2_in))
    solver.add_pipe(_make_pipe("P3", "J1", "R3", L, d3_in))
    solver.set_head_schedule("R1", [(0.0, h0), (dt, h0 + dh_inc), (3.0, h0 + dh_inc)])

    res = solver.run(
        total_time=1.4,
        dt=dt,
        friction_model=rm.TransientFrictionModel.Steady,
        record_pipe_profiles=True,
    )

    a = 4000.0
    Y1 = math.pi * (d1_in / 24.0) ** 2 / a
    Y2 = math.pi * (d2_in / 24.0) ** 2 / a
    Y3 = math.pi * (d3_in / 24.0) ** 2 / a
    T_exact = 2.0 * Y1 / (Y1 + Y2 + Y3)

    t = np.asarray(res["time"])
    # Clean window: t in (0.5 s, 1.5 s) -> sample at t = 0.85 s
    idx = int(np.argmin(np.abs(t - 0.85)))
    T_sim = float(res["node_head"]["J1"][idx] - h0) / dh_inc
    assert abs(T_sim - T_exact) / T_exact < 0.003, (
        f"{label}: Y-junction T mismatch: sim={T_sim:.5f} vs exact={T_exact:.5f}"
    )

    # Branch acoustic flows at inlet of P2 and P3 must satisfy dQ2 / dQ3 == Y2 / Y3
    v2_in = float(np.asarray(res["pipe_profile_velocity_fps"]["P2"])[idx, 0])
    v3_in = float(np.asarray(res["pipe_profile_velocity_fps"]["P3"])[idx, 0])
    q2_cfs = v2_in * (math.pi * (d2_in / 24.0) ** 2)
    q3_cfs = v3_in * (math.pi * (d3_in / 24.0) ** 2)
    expected_ratio = Y2 / Y3
    sim_ratio = q2_cfs / q3_cfs
    assert abs(sim_ratio - expected_ratio) / expected_ratio < 0.003, (
        f"{label}: branch flow split dQ2/dQ3 mismatch: sim={sim_ratio:.5f} vs exact={expected_ratio:.5f}"
    )


def test_dead_end_pressure_wave_doubling() -> None:
    """Incident pressure step doubles (dH_dead = 2 * dH_inc) at a closed dead-end junction."""
    h0 = 200.0
    dh_inc = 15.0
    dt = 0.005
    L = 2000.0  # L/a = 0.5 s

    solver = rm.MOCSolver()
    solver.add_node(_make_node("R1", "PressureBoundary", head=h0))
    solver.add_node(_make_node("DEAD", "Junction", head=h0, demand=0.0))
    solver.add_pipe(_make_pipe("P1", "R1", "DEAD", L, 12.0))
    solver.set_head_schedule("R1", [(0.0, h0), (dt, h0 + dh_inc), (3.0, h0 + dh_inc)])

    res = solver.run(total_time=1.3, dt=dt, friction_model=rm.TransientFrictionModel.Steady)
    t = np.asarray(res["time"])
    h_dead = np.asarray(res["node_head"]["DEAD"])

    # Clean plateau after t = L/a = 0.5 s and before 3*L/a = 1.5 s
    plateau = h_dead[(t >= 0.65) & (t <= 1.25)]
    dh_dead = float(np.mean(plateau) - h0)
    assert abs(dh_dead - 2.0 * dh_inc) / (2.0 * dh_inc) < 0.002, (
        f"Dead-end doubling mismatch: sim dH={dh_dead:.4f} ft vs exact {2.0 * dh_inc:.4f} ft"
    )


def test_matched_impedance_terminal_valve_non_reflecting() -> None:
    """Matched-impedance terminal valve (2*H0/Q0 == a/(g*A)) absorbs a small pulse with |Gamma| < 0.03."""
    L = 2000.0
    d_in = 12.0
    a = 4000.0
    dt = 0.005  # L/a = 0.5 s
    D_ft = d_in / 12.0
    A = math.pi * (D_ft * 0.5) ** 2
    B_c = a / (rm.G_FT_S2 * A)

    # Match linearized valve impedance R_v = 2 * H0 / Q0 == B_c => H0 = 0.5 * (a * V0 / g)
    V0 = 4.0  # ft/s
    Q0_cfs = V0 * A
    Q0_gpm = Q0_cfs / rm.GPM_TO_CFS
    H_matched = 0.5 * B_c * Q0_cfs  # ~248.45 ft

    def measure_reflection(H0: float) -> float:
        dh_pulse = 5.0  # small relative to H0 (~2%) for linear regime
        solver = rm.MOCSolver()
        solver.add_node(_make_node("R1", "PressureBoundary", head=H0))
        solver.add_node(
            _make_node("V1", "Valve", elevation=0.0, head=H0, diameter=d_in, current_setting=100.0)
        )
        solver.add_pipe(_make_pipe("P1", "R1", "V1", L, d_in, roughness=10000.0, flow_gpm=Q0_gpm))
        # Short rectangular pulse of duration 0.10 s launched from R1
        solver.set_head_schedule(
            "R1",
            [
                (0.0, H0),
                (dt, H0 + dh_pulse),
                (0.10, H0 + dh_pulse),
                (0.10 + dt, H0),
                (3.0, H0),
            ],
        )
        res = solver.run(
            total_time=1.3,
            dt=dt,
            friction_model=rm.TransientFrictionModel.Steady,
            record_pipe_profiles=True,
        )
        t = np.asarray(res["time"])
        h_mid = np.asarray(res["pipe_profile_head"]["P1"])[:, res["pipe_num_segments"]["P1"] // 2]
        # Baseline steady head at midpoint before the pulse arrives at t = 0.25 s
        h_base = float(np.mean(h_mid[(t >= 0.05) & (t <= 0.20)]))
        # Incident pulse crosses midpoint around t = 0.25..0.35 s;
        # reflected pulse crosses midpoint around t = 0.75..0.85 s.
        inc_window = h_mid[(t >= 0.27) & (t <= 0.33)] - h_base
        ref_window = h_mid[(t >= 0.77) & (t <= 0.83)] - h_base
        return float(np.mean(ref_window) / np.mean(inc_window))

    gamma_matched = measure_reflection(H_matched)
    gamma_high_z = measure_reflection(4.0 * H_matched)  # R_v = 4*B_c -> Gamma = +3/5 = +0.60
    gamma_low_z = measure_reflection(0.25 * H_matched)  # R_v = 0.25*B_c -> Gamma = -3/5 = -0.60

    assert abs(gamma_matched) < 0.03, (
        f"Matched-impedance valve should absorb pulse (|Gamma| < 0.03), got Gamma={gamma_matched:.4f}"
    )
    assert gamma_high_z == pytest.approx(0.60, abs=0.03), (
        f"High-impedance orifice Gamma mismatch: sim={gamma_high_z:.4f} vs exact=0.60"
    )
    assert gamma_low_z == pytest.approx(-0.60, abs=0.03), (
        f"Low-impedance orifice Gamma mismatch: sim={gamma_low_z:.4f} vs exact=-0.60"
    )
