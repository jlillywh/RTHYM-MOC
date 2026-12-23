"""Regression tests for PRV/PSV/PBV DVCM state preservation and active-mode vapor clamping (Item 8)."""

from __future__ import annotations

import numpy as np
import pytest

import rthym_moc as rm


def _node(node_id: str, node_type: str, **kwargs: float) -> rm.NodeInput:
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
    roughness: float = 130.0,
    flow_gpm: float = 500.0,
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


def test_psv_active_mode_downstream_cavitation_preserves_upstream_setpoint() -> None:
    """When downstream of an active PSV drops below vapor pressure, PSV sustains upstream head
    near its setpoint instead of collapsing upstream head to H_vap."""
    setpoint_ft = 170.0
    solver = rm.MOCSolver()
    solver.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=220.0))
    solver.add_node(
        _node("PSV1", "PSV", elevation=0.0, head=setpoint_ft, diameter=12.0, current_setting=100.0)
    )
    solver.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=140.0))
    solver.add_pipe(_pipe("P1", "R1", "PSV1", 400.0, 12.0, flow_gpm=800.0))
    solver.add_pipe(_pipe("P2", "PSV1", "R2", 400.0, 12.0, flow_gpm=800.0))

    # Severe downstream drop well below vapor pressure (-32.3 ft)
    solver.set_head_schedule("R2", [(0.0, 140.0), (0.05, 140.0), (0.06, -80.0), (1.0, -80.0)])

    for cav_model in (rm.CavitationModel.LegacyClamp, rm.CavitationModel.DVCM):
        s = rm.MOCSolver()
        s.add_node(_node("R1", "PressureBoundary", elevation=0.0, head=220.0))
        s.add_node(
            _node("PSV1", "PSV", elevation=0.0, head=setpoint_ft, diameter=12.0, current_setting=100.0)
        )
        s.add_node(_node("R2", "PressureBoundary", elevation=0.0, head=140.0))
        s.add_pipe(_pipe("P1", "R1", "PSV1", 400.0, 12.0, flow_gpm=800.0))
        s.add_pipe(_pipe("P2", "PSV1", "R2", 400.0, 12.0, flow_gpm=800.0))
        s.set_head_schedule("R2", [(0.0, 140.0), (0.05, 140.0), (0.06, -80.0), (1.0, -80.0)])
        res = s.run(
            total_time=0.8,
            dt=0.005,
            p_vapor_psi=-14.0,
            cavitation_model=cav_model,
            record_pipe_profiles=True,
        )
        h_up = np.asarray(res["pipe_profile_head"]["P1"])[:, -1]
        h_dn = np.asarray(res["pipe_profile_head"]["P2"])[:, 0]
        h_vap = -14.0 * rm.PSI_TO_FT

        # Downstream hits vapor floor
        assert float(np.min(h_dn)) <= h_vap + 0.5, f"{cav_model}: expected downstream cavitation"
        # Upstream MUST stay sustained near setpoint (NOT collapsed to vapor head -32.3 ft!)
        assert float(np.min(h_up)) >= setpoint_ft - 5.0, (
            f"{cav_model}: PSV upstream head collapsed to {np.min(h_up):.1f} ft "
            f"(expected >= {setpoint_ft - 5.0:.1f} ft)"
        )
        if cav_model == rm.CavitationModel.DVCM:
            vc = np.asarray(res["node_cavity_volume"]["PSV1"])
            assert float(np.max(vc)) > 0.0, "Active PSV in DVCM mode must track downstream cavity volume"


def test_pbv_active_mode_downstream_cavitation_preserves_head_break() -> None:
    """When downstream of an active PBV hits H_vap, upstream maintains H_vap + delta (not H_vap)."""
    delta_ft = 90.0
    elev_ft = 100.0
    h_vap = elev_ft - 14.0 * rm.PSI_TO_FT  # ~67.66 ft

    s = rm.MOCSolver()
    s.add_node(_node("R1", "PressureBoundary", elevation=elev_ft, head=165.0))
    s.add_node(_node("PBV1", "PBV", elevation=elev_ft, head=delta_ft, diameter=12.0, current_setting=100.0))
    s.add_node(_node("R2", "PressureBoundary", elevation=elev_ft, head=75.0))
    s.add_pipe(_pipe("P1", "R1", "PBV1", 400.0, 12.0, flow_gpm=1200.0))
    s.add_pipe(_pipe("P2", "PBV1", "R2", 400.0, 12.0, flow_gpm=1200.0))
    # Drop R2 below H_vap -> downstream face of PBV hits H_vap while upstream keeps H_vap + delta
    s.set_head_schedule("R2", [(0.0, 75.0), (0.04, 75.0), (0.05, 10.0), (1.0, 10.0)])

    res = s.run(
        total_time=0.8,
        dt=0.005,
        p_vapor_psi=-14.0,
        cavitation_model=rm.CavitationModel.LegacyClamp,
        record_pipe_profiles=True,
    )
    h_up = np.asarray(res["pipe_profile_head"]["P1"])[:, -1]
    h_dn = np.asarray(res["pipe_profile_head"]["P2"])[:, 0]

    cav_mask = h_dn <= h_vap + 0.5
    assert np.any(cav_mask), "Expected PBV downstream face to reach vapor floor"
    # While downstream is at H_vap, upstream must remain near/above H_vap + delta (never collapsed to H_vap!)
    assert float(np.min(h_up[cav_mask])) >= h_vap + delta_ft - 5.0, (
        f"PBV upstream head collapsed to {np.min(h_up[cav_mask]):.1f} ft instead of holding >= {h_vap + delta_ft:.1f} ft"
    )


def test_throttled_prv_preserves_dvcm_cavity_volume_and_collapse_count() -> None:
    """Throttled PRV (current_setting < 99.9) in DVCM mode preserves non-zero cavity volume and collapse count."""
    elev_ft = 100.0
    s = rm.MOCSolver()
    s.add_node(_node("R1", "PressureBoundary", elevation=elev_ft, head=180.0))
    s.add_node(_node("PRV1", "PRV", elevation=elev_ft, head=140.0, diameter=12.0, current_setting=5.0))
    s.add_node(_node("R2", "PressureBoundary", elevation=elev_ft, head=140.0))
    s.add_pipe(_pipe("P1", "R1", "PRV1", 400.0, 12.0, flow_gpm=800.0))
    s.add_pipe(_pipe("P2", "PRV1", "R2", 400.0, 12.0, flow_gpm=800.0))

    # Rapid drop below H_vap (~67.7 ft) then pressure recovery drives cavity open -> grow -> collapse
    s.set_head_schedule("R2", [(0.0, 140.0), (0.04, 140.0), (0.05, 10.0), (0.25, 10.0), (0.26, 170.0), (1.2, 170.0)])

    res = s.run(
        total_time=1.2,
        dt=0.002,
        p_vapor_psi=-14.0,
        cavitation_model=rm.CavitationModel.DVCM,
    )
    vc = np.asarray(res["node_cavity_volume"]["PRV1"])
    active = np.asarray(res["node_cavity_active"]["PRV1"])
    collapses = np.asarray(res["node_cavity_collapse_count"]["PRV1"])

    assert float(np.max(vc)) > 1e-3, f"Throttled PRV DVCM cavity volume was overwritten/zeroed: max={np.max(vc):.6f}"
    assert np.any(active == 1), "Expected active DVCM cavity flag on throttled PRV"
    assert int(collapses[-1]) >= 1, "Expected at least one DVCM collapse event on throttled PRV after pressure recovery"
    assert float(vc[-1]) == pytest.approx(0.0, abs=1e-12)
