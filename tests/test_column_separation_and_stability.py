"""Column-separation and long-run stability regressions."""

import numpy as np

import rthym_moc as m


def _make_node(node_id, node_type, **kwargs):
    node = m.NodeInput()
    node.id = node_id
    node.type = node_type
    for key, value in kwargs.items():
        setattr(node, key, value)
    return node


def _make_pipe(pipe_id, from_node, to_node, length_ft, flow_gpm):
    pipe = m.PipeInput()
    pipe.id = pipe_id
    pipe.from_node = from_node
    pipe.to_node = to_node
    pipe.length = length_ft
    pipe.diameter = 12.0
    pipe.roughness = 130.0
    pipe.flow_gpm = flow_gpm
    return pipe


def _mean_over_window(time_s, values, start_s, end_s):
    mask = (time_s >= start_s) & (time_s <= end_s)
    assert np.any(mask), f"No samples found in window [{start_s}, {end_s}] s"
    return float(np.asarray(values)[mask].mean())


def _run_column_separation_case(total_time_s, *, flow_gpm=500.0, k_bru=-1.0, usf_tau=0.5):
    solver = m.MOCSolver()
    solver.add_node(_make_node("R1", "PressureBoundary", head=150.0))
    solver.add_node(_make_node("V1", "Valve", diameter=12.0, current_setting=100.0, head=148.0))
    solver.add_node(_make_node("R2", "PressureBoundary", head=147.9))
    solver.add_pipe(_make_pipe("P1", "R1", "V1", 3000.0, flow_gpm))
    solver.add_pipe(_make_pipe("P2", "V1", "R2", 40.0, flow_gpm))
    solver.set_valve_schedule(
        "V1",
        [
            (0.0, 100.0),
            (0.09, 100.0),
            (0.1, 0.0),
            (total_time_s, 0.0),
        ],
    )
    return solver.run(total_time=total_time_s, dt=0.01, p_vapor_psi=-14.0, usf_tau=usf_tau, k_bru=k_bru)


def test_column_separation_forms_then_rejoins_after_valve_closure():
    """A severe valve closure whose Joukowsky drop exceeds H0 - H_vap creates a vapor pocket that collapses and clears.

    Analytical Joukowsky drop for Q=700 GPM in D=12 in (V0=1.985 ft/s, a=4000 ft/s):
      dH_J = a * V0 / g = 246.8 ft -> H0 - dH_J = 150 - 246.8 = -96.8 ft << H_vap (-32.34 ft).
    (At Q=500 GPM, dH_J = 176.3 ft -> H_min = -26.3 ft > -32.34 ft, so separation only
    occurred previously under deprecated BrunoneIIR due to artificial surge inflation.)
    """
    data = _run_column_separation_case(total_time_s=15.0, flow_gpm=700.0)
    time_s = np.asarray(data["time"])
    valve_head_ft = np.asarray(data["node_head"]["V1"])
    valve_cavitation = np.asarray(data["node_cavitation"]["V1"])

    trip_window = (time_s >= 1.5) & (time_s <= 4.5)
    recovery_window = (time_s >= 12.0) & (time_s <= 15.0)

    assert int(valve_cavitation.sum()) >= 100, (
        f"Expected an extended cavitation episode at V1, got only {int(valve_cavitation.sum())} cavitating steps"
    )
    assert int(valve_cavitation[trip_window].sum()) >= 100, (
        f"Expected strong first-reflection column separation at V1, got {int(valve_cavitation[trip_window].sum())} cavitating steps"
    )
    assert float(np.min(valve_head_ft[trip_window])) <= -30.0, (
        f"Expected subatmospheric vapor-floor collapse during separation, got minimum head {float(np.min(valve_head_ft[trip_window])):.2f} ft"
    )
    assert int(valve_cavitation[recovery_window].sum()) == 0, (
        f"Expected the vapor pocket to collapse and clear by the late recovery window, got {int(valve_cavitation[recovery_window].sum())} cavitating steps"
    )
    # Period-averaged over one full acoustic cycle 4L/a = 3.0 s [12.0, 15.0] recovers to R1=150 ft.
    assert _mean_over_window(time_s, valve_head_ft, 12.0, 15.0) >= 140.0, (
        f"Expected the valve-node head to recover close to the upstream boundary after rejoining, got {_mean_over_window(time_s, valve_head_ft, 12.0, 15.0):.2f} ft"
    )


def test_extended_damped_transient_remains_finite_and_does_not_drift_late():
    """An extended Vardy-Brown damped run stays finite, zero-drift, and monotonically decaying."""
    data = _run_column_separation_case(total_time_s=60.0)
    time_s = np.asarray(data["time"])
    valve_head_ft = np.asarray(data["node_head"]["V1"])
    upstream_flow_gpm = np.asarray(data["pipe_flow_gpm"]["P1"])

    early_window = (time_s >= 2.0) & (time_s <= 6.0)
    mid_window = (time_s >= 20.0) & (time_s <= 26.0)
    late_window = (time_s >= 50.0) & (time_s <= 60.0)

    early_head_abs_ft = float(np.mean(np.abs(valve_head_ft[early_window] - 150.0)))
    mid_head_abs_ft = float(np.mean(np.abs(valve_head_ft[mid_window] - 150.0)))
    late_head_abs_ft = float(np.mean(np.abs(valve_head_ft[late_window] - 150.0)))
    early_flow_std_gpm = float(np.std(upstream_flow_gpm[early_window]))
    mid_flow_std_gpm = float(np.std(upstream_flow_gpm[mid_window]))
    late_flow_std_gpm = float(np.std(upstream_flow_gpm[late_window]))
    late_flow_mean_gpm = float(np.mean(upstream_flow_gpm[late_window]))

    assert np.isfinite(valve_head_ft).all(), "Expected the extended transient head trace to remain finite throughout the run"
    assert np.isfinite(upstream_flow_gpm).all(), "Expected the extended transient flow trace to remain finite throughout the run"
    assert abs(late_flow_mean_gpm) <= 1.0, (
        f"Expected negligible late-time mean flow drift after damping, got {late_flow_mean_gpm:.2f} GPM"
    )
    assert late_head_abs_ft < mid_head_abs_ft < early_head_abs_ft, (
        f"Expected monotonic head envelope decay under Vardy-Brown friction, got early={early_head_abs_ft:.2f}, mid={mid_head_abs_ft:.2f}, late={late_head_abs_ft:.2f} ft"
    )
    assert late_head_abs_ft <= early_head_abs_ft * 0.60, (
        f"Expected at least 40% head-envelope attenuation over 60 s, got late={late_head_abs_ft:.2f} ft vs early={early_head_abs_ft:.2f} ft"
    )
    assert late_flow_std_gpm < mid_flow_std_gpm < early_flow_std_gpm, (
        f"Expected monotonic flow oscillation decay under Vardy-Brown friction, got early={early_flow_std_gpm:.2f}, mid={mid_flow_std_gpm:.2f}, late={late_flow_std_gpm:.2f} GPM"
    )
