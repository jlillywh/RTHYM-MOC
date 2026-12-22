"""Regression tests for EPANET import fidelity (roadmap item 4)."""

from __future__ import annotations

import unittest.mock as mock
from pathlib import Path

import pytest

import rthym_moc as m
import numpy as np

from rthym_moc.epanet import (
    _apply_pattern_demands,
    _attach_control_rules,
    _attach_import_schedules,
    _build_step_schedule,
    _clocktime_to_sim_seconds,
    _control_token_to_pct,
    _parse_at_time_or_clocktime,
    _parse_clocktime_seconds,
    _parse_epanet_time_seconds,
    _parse_link_controls,
    _parse_link_setting_controls,
    _parse_node_threshold_controls,
    _parse_patterns,
    _parse_rthym_pipe_elevation_profiles,
    _parse_rules,
    _parse_simple_rules,
    _pattern_timestep_seconds,
    _start_clocktime_seconds,
)


NETWORK_PATH = Path(__file__).resolve().parent / "networks" / "import_fidelity.inp"


def test_parse_patterns_and_controls_helpers():
    sec = {
        "PATTERNS": [["PAT1", "2.0", "1.0", "0.5"]],
        "CONTROLS": [
            ["LINK", "PU1", "STATUS", "CLOSED", "AT", "TIME", "0.02"],
            ["NODE", "J1", "STATUS", "OPEN", "AT", "TIME", "1"],
        ],
        "TIMES": [["PATTERN", "TIMESTEP", "0.01"]],
    }
    assert _parse_patterns(sec) == {"PAT1": [2.0, 1.0, 0.5]}
    assert _pattern_timestep_seconds(sec) == pytest.approx(0.01 * 3600.0)
    events = _parse_link_controls(sec)
    assert events == [("PU1", "CLOSED", pytest.approx(0.02 * 3600.0))]


def test_load_inp_applies_pattern_multiplier_to_junction_demand():
    added: dict[str, m.NodeInput] = {}
    original = m.MOCSolver.add_node

    def capture(self, node):
        added[node.id] = node
        return original(self, node)

    with mock.patch.object(m.MOCSolver, "add_node", capture):
        m.load_inp(
            str(NETWORK_PATH),
            use_wntr=False,
            initial_flows={
                "P3": 50.0,
                "PU1": 50.0,
                "V1": 50.0,
                "_P_PU1_up": 50.0,
                "_P_PU1_dn": 50.0,
                "_P_V1_up": 50.0,
                "_P_V1_dn": 50.0,
            },
        )

    assert added["J1"].demand == pytest.approx(20.0)  # 10 * PAT1[0]=2.0
    assert added["J2"].demand == pytest.approx(10.0)  # (0+5) * 2.0


def test_load_inp_attaches_pattern_and_control_schedules():
    pump_schedules: list[tuple[str, list]] = []
    valve_schedules: list[tuple[str, list]] = []
    demand_schedules: list[tuple[str, list]] = []

    def capture_pump(self, node_id, schedule):
        pump_schedules.append((node_id, list(schedule)))

    def capture_valve(self, node_id, schedule):
        valve_schedules.append((node_id, list(schedule)))

    def capture_demand(self, node_id, schedule):
        demand_schedules.append((node_id, list(schedule)))

    with (
        mock.patch.object(m.MOCSolver, "set_pump_schedule", capture_pump),
        mock.patch.object(m.MOCSolver, "set_valve_schedule", capture_valve),
        mock.patch.object(m.MOCSolver, "set_demand_schedule", capture_demand),
    ):
        m.load_inp(
            str(NETWORK_PATH),
            use_wntr=False,
            initial_flows={"P3": 50.0, "PU1": 50.0, "V1": 50.0},
        )

    assert demand_schedules, "Expected demand schedules from multi-point PAT1"
    j1_sched = next(s for nid, s in demand_schedules if nid == "J1")
    assert j1_sched[0] == (0.0, pytest.approx(20.0))
    assert j1_sched[1][1] == pytest.approx(10.0)

    assert any(nid == "_PUMP_PU1" for nid, _ in pump_schedules)
    pump = next(s for nid, s in pump_schedules if nid == "_PUMP_PU1")
    assert pump[-1] == (pytest.approx(0.02 * 3600.0), 0.0)

    assert any(nid == "_VALVE_V1" for nid, _ in valve_schedules)
    valve = next(s for nid, s in valve_schedules if nid == "_VALVE_V1")
    assert valve[-1] == (pytest.approx(0.03 * 3600.0), 0.0)


def test_pattern_timestep_defaults_and_invalid_row():
    assert _pattern_timestep_seconds({}) == 3600.0
    assert _pattern_timestep_seconds({"TIMES": [["PATTERN", "TIMESTEP", "bad"]]}) == 3600.0


def test_parse_patterns_skips_malformed_rows():
    sec = {
        "PATTERNS": [
            ["ONLY"],
            ["P2", "not-a-number", "2.0"],
            ["P3"],
        ]
    }
    assert _parse_patterns(sec) == {"P2": [2.0]}


def test_parse_link_controls_open_and_skip_invalid_rows():
    sec = {
        "CONTROLS": [
            ["LINK", "P1", "STATUS", "OPEN", "AT", "TIME", "1"],
            ["LINK", "P2", "SETTING", "10", "AT", "TIME", "1"],
            ["LINK", "P3", "STATUS", "HALF", "AT", "TIME", "1"],
            ["LINK", "P4", "STATUS", "CLOSED", "AT", "CLOCKTIME", "1"],
            ["LINK", "P4B", "STATUS", "CLOSED", "AT", "PRESSURE", "1"],
            ["LINK", "P5", "STATUS", "CLOSED", "AT", "TIME", "x"],
            ["SHORT"],
        ]
    }
    assert _parse_link_controls(sec) == [
        ("P1", "OPEN", 3600.0),
        ("P4", "CLOSED", 3600.0),
    ]


def test_build_step_schedule_empty_and_duplicate_times():
    assert _build_step_schedule(50.0, []) == [(0.0, 50.0)]
    sched = _build_step_schedule(
        100.0,
        [(10.0, 0.0), (5.0, 50.0), (10.0, 0.0)],
    )
    assert sched == [(0.0, 100.0), (5.0, 50.0), (10.0, 0.0)]


def test_apply_pattern_demands_skips_non_junctions():
    r1 = m.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    j1 = m.NodeInput()
    j1.id = "J1"
    j1.type = "Junction"
    j1.demand = 0.0
    nodes = {"R1": r1, "J1": j1}
    _apply_pattern_demands(
        nodes,
        {"P1": [3.0]},
        {"R1": 5.0, "J1": 4.0, "GHOST": 1.0},
        {"J1": "P1", "GHOST": "P1"},
    )
    assert j1.demand == pytest.approx(12.0)
    assert r1.type == "PressureBoundary"


def test_attach_import_schedules_rules_warning():
    solver = m.MOCSolver()
    with pytest.warns(UserWarning, match="RULES"):
        _attach_import_schedules(
            solver,
            {"RULES": [["IF", "TANK", "LEVEL", "BELOW", "1"]]},
            {},
            {},
            {},
            [],
            [],
            {},
            {},
        )


def test_load_inp_warns_on_rules_and_non_link_controls(tmp_path: Path):
    inp_path = tmp_path / "minimal.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 10

[RESERVOIRS]
R1 100
R2 80

[PIPES]
P1 R1 J1 100 12 130 0 OPEN
P2 J1 R2 100 12 130 0 OPEN

[RULES]
IF TANK LEVEL BELOW 1 THEN PUMP P1 STATUS IS CLOSED

[CONTROLS]
NODE J1 STATUS OPEN AT TIME 1
LINK P99 STATUS CLOSED AT TIME 0.01

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    with pytest.warns(UserWarning) as caught:
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P1": 10.0, "P2": 10.0})
    messages = " ".join(str(w.message) for w in caught)
    assert "RULES" in messages
    assert "unsupported object types" in messages


def test_load_inp_skips_invalid_demands_row(tmp_path: Path):
    inp_path = tmp_path / "demands.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 10
J2 0 0

[RESERVOIRS]
R1 100
R2 80

[PIPES]
P1 R1 J1 100 12 130 0 OPEN
P2 J1 J2 100 12 130 0 OPEN
P3 J2 R2 100 12 130 0 OPEN

[DEMANDS]
J2 bad

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    added: dict[str, m.NodeInput] = {}
    original = m.MOCSolver.add_node

    def capture(self, node):
        added[node.id] = node
        return original(self, node)

    with mock.patch.object(m.MOCSolver, "add_node", capture):
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P1": 10.0, "P2": 10.0, "P3": 10.0})
    assert added["J2"].demand == 0.0


def test_load_inp_pump_open_control_schedule(tmp_path: Path):
    inp_path = tmp_path / "pump_open.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 0
J2 0 0

[RESERVOIRS]
R1 120
R2 80

[PIPES]
P3 J2 R2 200 12 130 0 OPEN

[PUMPS]
PU1 R1 J1 HEAD C1

[VALVES]
V1 J1 J2 12 TCV 0

[CURVES]
C1 0 80

[CONTROLS]
LINK PU1 STATUS OPEN AT TIME 0.01

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    pump_schedules: list[tuple[str, list]] = []

    def capture_pump(self, node_id, schedule):
        pump_schedules.append((node_id, list(schedule)))

    with mock.patch.object(m.MOCSolver, "set_pump_schedule", capture_pump):
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P3": 50.0, "PU1": 50.0, "V1": 50.0})

    pump = next(s for nid, s in pump_schedules if nid == "_PUMP_PU1")
    assert pump[-1] == (pytest.approx(0.01 * 3600.0), 100.0)


def test_load_inp_single_point_pattern_no_demand_schedule(tmp_path: Path):
    inp_path = tmp_path / "single_pat.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 10 PAT1

[RESERVOIRS]
R1 100
R2 80

[PIPES]
P1 R1 J1 100 12 130 0 OPEN
P2 J1 R2 100 12 130 0 OPEN

[PATTERNS]
PAT1 1.5

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    demand_schedules: list[str] = []

    def capture_demand(self, node_id, schedule):
        demand_schedules.append(node_id)

    with mock.patch.object(m.MOCSolver, "set_demand_schedule", capture_demand):
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P1": 10.0, "P2": 10.0})
    assert demand_schedules == []


def test_load_inp_valve_head_falls_back_to_downstream_junction(tmp_path: Path):
    inp_path = tmp_path / "valve_heads.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 0
J2 0 0

[RESERVOIRS]
R1 100
R2 80

[PIPES]
P1 R1 J1 100 12 130 0 OPEN
P2 J1 J2 100 12 130 0 OPEN
P3 J2 R2 100 12 130 0 OPEN

[VALVES]
V1 J1 J2 12 TCV 50

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    added: dict[str, m.NodeInput] = {}
    original = m.MOCSolver.add_node

    def capture(self, node):
        added[node.id] = node
        return original(self, node)

    with mock.patch.object(m.MOCSolver, "add_node", capture):
        m.load_inp(
            str(inp_path),
            use_wntr=False,
            initial_flows={"P1": 10.0, "P2": 10.0, "P3": 10.0, "V1": 10.0},
            initial_heads={"J2": 95.0},
        )
    assert added["_VALVE_V1"].head == pytest.approx(95.0)


def test_parse_rthym_pipe_elevation_profiles_us_and_si() -> None:
    sec = {
        "RTHYM": [
            ["P1", "PipeElevation", "0=100", "500=250", "1000=200"],
            ["J1", "Standpipe", "tank_area=1.0"],
        ]
    }
    us = _parse_rthym_pipe_elevation_profiles(sec, "GPM")
    assert us == {"P1": [(0.0, 100.0), (500.0, 250.0), (1000.0, 200.0)]}

    sec_si = {
        "RTHYM": [
            ["P1", "PipeElevation", "0=30.48", "152.4=91.44", "304.8=60.96"],
        ]
    }
    si = _parse_rthym_pipe_elevation_profiles(sec_si, "LPS")
    assert si["P1"][0][0] == pytest.approx(0.0, abs=1e-6)
    assert si["P1"][1][0] == pytest.approx(500.0, rel=1e-3)
    assert si["P1"][1][1] == pytest.approx(300.0, rel=1e-3)


def test_load_inp_applies_rthym_pipe_elevation_profile(tmp_path: Path) -> None:
    inp_path = tmp_path / "rthym_pipe_elev.inp"
    inp_path.write_text(
        """[TITLE]
Pipe elevation survey

[JUNCTIONS]
J1   100        0
J2   200        0

[RESERVOIRS]
R1   350
R2   350

[PIPES]
P1   R1  J1  1000    12        130        0
P2   J1  J2  1000    12        130        0
P3   J2  R2  1000    12        130        0

[RTHYM]
P2   PipeElevation   0=100   500=300   1000=200

[OPTIONS]
UNITS GPM
HEADLOSS H-W

[END]
""",
        encoding="utf-8",
    )

    added_pipes: dict[str, m.PipeInput] = {}
    original_add_pipe = m.MOCSolver.add_pipe

    def capture_pipe(self, pipe):
        added_pipes[pipe.id] = pipe
        return original_add_pipe(self, pipe)

    with mock.patch.object(m.MOCSolver, "add_pipe", capture_pipe):
        solver = m.load_inp(
            str(inp_path),
            use_wntr=False,
            initial_flows={"P1": 0.0, "P2": 0.0, "P3": 0.0},
        )

    assert added_pipes["P1"].elevation_profile == []
    assert added_pipes["P2"].elevation_profile == [(0.0, 100.0), (500.0, 300.0), (1000.0, 200.0)]
    assert added_pipes["P3"].elevation_profile == []

    survey = added_pipes["P2"].elevation_profile
    results = solver.run(total_time=0.05, dt=0.01, record_pipe_profiles=True)
    chainage = np.asarray(results["pipe_profile_chainage_ft"]["P2"])
    head = np.asarray(results["pipe_profile_head"]["P2"])
    pressure = np.asarray(results["pipe_profile_pressure"]["P2"])
    summit_idx = int(np.argmin(np.abs(chainage - 500.0)))
    x_ft = float(chainage[summit_idx])

    def _survey_z_ft(chainage_ft: float) -> float:
        ordered = sorted(survey, key=lambda pair: pair[0])
        if chainage_ft <= ordered[0][0]:
            return ordered[0][1]
        if chainage_ft >= ordered[-1][0]:
            return ordered[-1][1]
        for (x0, z0), (x1, z1) in zip(ordered, ordered[1:]):
            if chainage_ft <= x1:
                frac = (chainage_ft - x0) / (x1 - x0)
                return z0 + frac * (z1 - z0)
        return ordered[-1][1]

    z_at = _survey_z_ft(x_ft)
    z_linear = 100.0 + (x_ft / 1000.0) * (200.0 - 100.0)

    assert pressure[0, summit_idx] == pytest.approx(
        (head[0, summit_idx] - z_at) / m.PSI_TO_FT,
        rel=1e-6,
    )
    assert pressure[0, summit_idx] < (head[0, summit_idx] - z_linear) / m.PSI_TO_FT


def test_parse_rthym_pipe_elevation_requires_two_points_warns() -> None:
    sec = {"RTHYM": [["P1", "PipeElevation", "0=10"]]}
    with pytest.warns(UserWarning, match="at least two chainage=elevation"):
        assert _parse_rthym_pipe_elevation_profiles(sec, "GPM") == {}


def test_parse_rthym_pipe_elevation_skips_invalid_tokens() -> None:
    sec = {
        "RTHYM": [
            ["P1", "PipeElevation", "noequals", "0=100", "bad=x", "500=250", "1000=200"],
        ]
    }
    profiles = _parse_rthym_pipe_elevation_profiles(sec, "GPM")
    assert profiles["P1"] == [(0.0, 100.0), (500.0, 250.0), (1000.0, 200.0)]


def test_load_inp_rthym_pipe_elevation_unknown_pipe_warns(tmp_path: Path) -> None:
    inp_path = tmp_path / "missing_pipe_elev.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1   0   0
J2   0   0
[RESERVOIRS]
R1   100
R2   100
[PIPES]
P1   R1  J1  100   12   130   0
P2   J1  R2  100   12   130   0
[RTHYM]
PX   PipeElevation   0=0   100=10
[OPTIONS]
UNITS GPM
HEADLOSS H-W
[END]
""",
        encoding="utf-8",
    )

    with pytest.warns(UserWarning, match="unknown \\[PIPES\\] link"):
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P1": 0.0, "P2": 0.0})


def test_control_token_to_pct_conversions() -> None:
    assert _control_token_to_pct("OPEN", is_pump=True) == 100.0
    assert _control_token_to_pct("CLOSED", is_pump=False) == 0.0
    assert _control_token_to_pct("0.6", is_pump=True) == pytest.approx(60.0)
    assert _control_token_to_pct("1.5", is_pump=True) == 100.0
    assert _control_token_to_pct("45", is_pump=False) == pytest.approx(45.0)
    assert _control_token_to_pct("-5", is_pump=True) is None
    assert _control_token_to_pct("HALF", is_pump=False) is None


def test_parse_link_setting_controls_shorthand_and_numeric() -> None:
    sec = {
        "CONTROLS": [
            ["SHORT"],
            ["LINK", "PU1", "STATUS", "CLOSED", "AT", "TIME", "0.01"],
            ["LINK", "PU1", "CLOSED", "AT", "TIME", "0.01"],
            ["LINK", "PU1", "0.5", "AT", "TIME", "0.02"],
            ["LINK", "V1", "SETTING", "40", "AT", "TIME", "0.03"],
            ["LINK", "V2", "SETTING", "40", "AT", "CLOCKTIME", "1"],
            ["LINK", "V2B", "SETTING", "40", "AT", "PRESSURE", "1"],
            ["LINK", "V3", "BAD", "AT", "TIME", "0.01"],
            ["LINK", "V4", "50", "AT", "TIME", "bad"],
        ]
    }
    assert _parse_link_setting_controls(sec) == [
        ("PU1", "CLOSED", pytest.approx(0.01 * 3600.0)),
        ("PU1", "0.5", pytest.approx(0.02 * 3600.0)),
        ("V1", "40", pytest.approx(0.03 * 3600.0)),
        ("V2", "40", pytest.approx(3600.0)),
    ]


def test_parse_node_threshold_controls_and_invalid_rows() -> None:
    sec = {
        "CONTROLS": [
            ["SHORT"],
            ["LINK", "PU1", "OPEN", "IF", "NODE", "T1", "BELOW", "10"],
            ["LINK", "PU1", "STATUS", "CLOSED", "IF", "NODE", "T1", "ABOVE", "20"],
            ["LINK", "PU1", "SETTING", "0.75", "IF", "NODE", "J1", "BELOW", "30"],
            ["LINK", "PU1", "OPEN", "AT", "NODE", "T1", "BELOW", "10"],
            ["LINK", "PU1", "OPEN", "IF", "NODE", "T1", "EQUALS", "10"],
            ["LINK", "PU1", "BAD", "IF", "NODE", "T1", "BELOW", "10"],
            ["LINK", "PU1", "OPEN", "IF", "NODE", "T1", "BELOW", "nan_x"],
        ]
    }
    assert _parse_node_threshold_controls(sec) == [
        ("PU1", "OPEN", "T1", "BELOW", 10.0),
        ("PU1", "CLOSED", "T1", "ABOVE", 20.0),
        ("PU1", "0.75", "J1", "BELOW", 30.0),
    ]


def test_parse_simple_rules_supported_and_unsupported() -> None:
    assert _parse_simple_rules({}) == ([], 0)
    sec = {
        "RULES": [
            ["ORPHAN", "ROW"],
            ["RULE", "R_OK_1"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "12"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_OK_2"],
            ["IF", "JUNCTION", "J1", "PRESSURE", "ABOVE", "60"],
            ["THEN", "VALVE", "V1", "SETTING", "IS", "25"],
            ["RULE", "R_MULTI"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["AND", "NODE", "J1", "PRESSURE", "BELOW", "40"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_BAD_IF"],
            ["IF", "SYSTEM", "DEMAND", "ABOVE", "100"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_BAD_THEN"],
            ["IF", "NODE", "J1", "HEAD", "ABOVE", "100"],
            ["THEN", "PIPE", "P1", "STATUS", "IS", "CLOSED"],
            ["RULE", "R_BAD_VAL"],
            ["IF", "NODE", "J1", "HEAD", "ABOVE", "100"],
            ["THEN", "VALVE", "V1", "STATUS", "IS", "HALF"],
            ["RULE", "R_BAD_NUM"],
            ["IF", "NODE", "J1", "HEAD", "ABOVE", "nope"],
            ["THEN", "VALVE", "V1", "STATUS", "IS", "CLOSED"],
        ]
    }
    parsed, unsupported = _parse_simple_rules(sec)
    assert parsed == [
        ("R_OK_1", "PU1", "OPEN", "T1", "LEVEL", "BELOW", 12.0),
        ("R_OK_2", "V1", "25", "J1", "PRESSURE", "ABOVE", 60.0),
    ]
    assert unsupported == 6


def test_load_inp_shorthand_and_numeric_setting_schedules(tmp_path: Path) -> None:
    inp_path = tmp_path / "settings_controls.inp"
    inp_path.write_text(
        """[JUNCTIONS]
J1 0 0
J2 0 0

[RESERVOIRS]
R1 120
R2 80

[PIPES]
P3 J2 R2 200 12 130 0 OPEN

[PUMPS]
PU1 R1 J1 HEAD C1

[VALVES]
V1 J1 J2 12 TCV 0

[CURVES]
C1 0 80

[CONTROLS]
LINK PU1 0.5 AT TIME 0.01
LINK V1 SETTING 40 AT TIME 0.02

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    pump_scheds: list[tuple[str, list]] = []
    valve_scheds: list[tuple[str, list]] = []

    with (
        mock.patch.object(
            m.MOCSolver,
            "set_pump_schedule",
            lambda self, nid, sched: pump_scheds.append((nid, list(sched))),
        ),
        mock.patch.object(
            m.MOCSolver,
            "set_valve_schedule",
            lambda self, nid, sched: valve_scheds.append((nid, list(sched))),
        ),
    ):
        m.load_inp(str(inp_path), use_wntr=False, initial_flows={"P3": 50.0, "PU1": 50.0, "V1": 50.0})

    assert pump_scheds == [("_PUMP_PU1", [(0.0, 100.0), (pytest.approx(36.0), 50.0)])]
    assert valve_scheds == [("_VALVE_V1", [(0.0, 100.0), (pytest.approx(72.0), 40.0)])]


def test_attach_control_rules_deadband_fill_drain_and_si_pressure() -> None:
    t1 = m.NodeInput()
    t1.id = "T1"
    t1.type = "Tank"
    t1.elevation = 100.0
    t1.max_level = 30.0
    j1 = m.NodeInput()
    j1.id = "J1"
    j1.type = "Junction"
    j1.elevation = 0.0
    nodes = {"T1": t1, "J1": j1}

    added_rules: list[m.ControlRuleInput] = []
    solver = m.MOCSolver()
    with mock.patch.object(
        m.MOCSolver, "add_control_rule", lambda self, cr: added_rules.append(cr)
    ):
        _attach_control_rules(
            solver,
            [
                ("r_skip_link", "UNKNOWN", "OPEN", "T1", "LEVEL", "BELOW", 10.0),
                ("r_skip_node", "PU1", "OPEN", "NO_NODE", "LEVEL", "BELOW", 10.0),
                ("c_fill_lo", "PU1", "OPEN", "T1", "AUTO", "BELOW", 10.0),
                ("c_fill_hi", "PU1", "CLOSED", "T1", "AUTO", "ABOVE", 20.0),
                ("c_drain_hi", "V1", "OPEN", "T1", "LEVEL", "ABOVE", 22.0),
                ("c_drain_lo", "V1", "CLOSED", "T1", "LEVEL", "BELOW", 8.0),
                ("c_head", "V2", "OPEN", "J1", "HEAD", "ABOVE", 10.0),
                ("c_press_si", "PU2", "CLOSED", "J1", "AUTO", "BELOW", 10.0),
            ],
            nodes,
            ["PU1", "PU2"],
            ["V1", "V2"],
            "LPS",
        )

    by_ctrl = {r.controlled_node: r for r in added_rules}
    fill = by_ctrl["_PUMP_PU1"]
    assert fill.type == m.ControlType.Deadband
    assert fill.action == "fill"
    assert fill.monitored_quantity == "head"
    assert fill.threshold == pytest.approx(100.0 + 10.0 / 0.3048, rel=1e-4)
    assert fill.deadband == pytest.approx(10.0 / 0.3048, rel=1e-4)

    drain = by_ctrl["_VALVE_V1"]
    assert drain.type == m.ControlType.Deadband
    assert drain.action == "drain"
    assert drain.monitored_quantity == "head"
    assert drain.threshold == pytest.approx(100.0 + 8.0 / 0.3048, rel=1e-4)
    assert drain.deadband == pytest.approx(14.0 / 0.3048, rel=1e-4)

    head_rule = by_ctrl["_VALVE_V2"]
    assert head_rule.type == m.ControlType.Threshold
    assert head_rule.monitored_quantity == "head"
    assert head_rule.condition == "gt"
    assert head_rule.threshold == pytest.approx(10.0 / 0.3048, rel=1e-4)

    psi_rule = by_ctrl["_PUMP_PU2"]
    assert psi_rule.type == m.ControlType.Threshold
    assert psi_rule.monitored_quantity == "pressure"
    assert psi_rule.condition == "gt"
    assert psi_rule.threshold == pytest.approx((10.0 / 0.3048) / m.PSI_TO_FT_EXACT, rel=1e-4)


def test_load_inp_imported_rule_closes_valve_in_transient_run(tmp_path: Path) -> None:
    """End-to-end physics check: an imported [RULES] pressure trip closes the valve during run()."""
    def _make_inp(with_rule: bool) -> Path:
        rule_block = (
            """[RULES]
RULE SHUT_ON_HIGH_P
IF JUNCTION J1 PRESSURE ABOVE 40
THEN VALVE V1 STATUS IS CLOSED
"""
            if with_rule
            else ""
        )
        p = tmp_path / ("rule_trip_e2e.inp" if with_rule else "rule_open_e2e.inp")
        p.write_text(
            f"""[JUNCTIONS]
J1   0   0
J2   0   0

[RESERVOIRS]
R1   160
R2   100

[PIPES]
P1   R1   J1   400   12   130   0   OPEN
P2   J2   R2   400   12   130   0   OPEN

[VALVES]
V1   J1   J2   12   TCV   0

{rule_block}
[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
            encoding="utf-8",
        )
        return p

    kwargs = dict(
        use_wntr=False,
        initial_flows={"P1": 500.0, "P2": 500.0, "V1": 500.0},
        initial_heads={"J1": 155.0, "J2": 105.0},
    )
    res_open = m.load_inp(str(_make_inp(False)), **kwargs).run(total_time=1.0, dt=0.01)
    res_rule = m.load_inp(str(_make_inp(True)), **kwargs).run(total_time=1.0, dt=0.01)

    assert res_rule["valve_setting"]["_VALVE_V1"][-1] == pytest.approx(0.0)
    assert res_open["valve_setting"]["_VALVE_V1"][-1] == pytest.approx(100.0)
    q_open = float(np.mean(res_open["pipe_flow_gpm"]["_P_V1_dn"][-20:]))
    q_rule = float(np.mean(res_rule["pipe_flow_gpm"]["_P_V1_dn"][-20:]))
    # Rigid-column acceleration over 1.0 s under dH=60 ft, L=880 ft: Q ~ 500 + 700 -> ~1170 GPM open vs ~0 closed
    assert q_open > 1000.0, f"Expected open baseline flow > 1000 GPM, got {q_open:.1f} GPM"
    assert abs(q_rule) < 0.05 * q_open, (
        f"Expected rule-closed valve stub flow < 5% of open ({q_open:.1f} GPM), got {q_rule:.1f} GPM"
    )


def test_epanet_time_and_clocktime_parsers() -> None:
    assert _parse_epanet_time_seconds("") is None
    assert _parse_epanet_time_seconds("-1") is None
    assert _parse_epanet_time_seconds("bad") is None
    assert _parse_epanet_time_seconds("1:2:3:4") is None
    assert _parse_epanet_time_seconds("1:xx") is None
    assert _parse_epanet_time_seconds("1:60") is None
    assert _parse_epanet_time_seconds("0.5") == pytest.approx(1800.0)
    assert _parse_epanet_time_seconds("1:30") == pytest.approx(5400.0)
    assert _parse_epanet_time_seconds("0:00:30") == pytest.approx(30.0)

    assert _parse_clocktime_seconds("") is None
    assert _parse_clocktime_seconds("6:00", "NOON") is None
    assert _parse_clocktime_seconds("1:2:3:4") is None
    assert _parse_clocktime_seconds("1:xx") is None
    assert _parse_clocktime_seconds("bad") is None
    assert _parse_clocktime_seconds("10:60") is None
    assert _parse_clocktime_seconds("0:00", "AM") is None
    assert _parse_clocktime_seconds("13:00", "PM") is None
    assert _parse_clocktime_seconds("24:00") is None
    assert _parse_clocktime_seconds("12:00", "AM") == pytest.approx(0.0)
    assert _parse_clocktime_seconds("12:30", "PM") == pytest.approx(12.5 * 3600.0)
    assert _parse_clocktime_seconds("6", "PM") == pytest.approx(18.0 * 3600.0)
    assert _parse_clocktime_seconds("14:15:30") == pytest.approx(14 * 3600.0 + 930.0)

    assert _start_clocktime_seconds({}) == 0.0
    assert _start_clocktime_seconds(
        {"TIMES": [["START", "CLOCKTIME", "bad"], ["START", "CLOCKTIME", "6:00", "AM"]]}
    ) == pytest.approx(6.0 * 3600.0)
    assert _clocktime_to_sim_seconds(2.0 * 3600.0, 23.0 * 3600.0) == pytest.approx(3.0 * 3600.0)

    assert _parse_at_time_or_clocktime(["IF", "TIME", "1"], 0.0) is None
    assert _parse_at_time_or_clocktime(["AT", "OTHER", "1"], 0.0) is None
    assert _parse_at_time_or_clocktime(["AT", "CLOCKTIME", "bad"], 0.0) is None
    assert _parse_at_time_or_clocktime(["AT", "TIME", "0:00:45"], 0.0) == pytest.approx(45.0)
    assert _parse_at_time_or_clocktime(
        ["AT", "CLOCKTIME", "6:00:30", "AM"], 6.0 * 3600.0
    ) == pytest.approx(30.0)

    assert _pattern_timestep_seconds({"TIMES": [["PATTERN", "TIMESTEP", "0:15"]]}) == pytest.approx(900.0)
    assert _pattern_timestep_seconds({"TIMES": [["PATTERN", "TIMESTEP", "0"]]}) == pytest.approx(3600.0)


def test_parse_rules_multiclause_else_priority_and_clocktime() -> None:
    sec = {
        "TIMES": [["START", "CLOCKTIME", "6:00", "AM"]],
        "RULES": [
            ["RULE", "R_EMPTY"],
            ["RULE", "R_MULTI_THEN"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["AND", "VALVE", "V1", "SETTING", "IS", "80"],
            ["PRIORITY", "2"],
            ["RULE", "R_ELSE_SAME_OPEN"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "12"],
            ["THEN", "PUMP", "PU2", "STATUS", "IS", "OPEN"],
            ["ELSE", "PUMP", "PU2", "STATUS", "IS", "CLOSED"],
            ["RULE", "R_ELSE_SAME_CLOSED"],
            ["IF", "JUNCTION", "J1", "PRESSURE", "ABOVE", "70"],
            ["THEN", "VALVE", "V2", "STATUS", "IS", "CLOSED"],
            ["ELSE", "VALVE", "V2", "STATUS", "IS", "OPEN"],
            ["AND", "VALVE", "V3", "STATUS", "IS", "OPEN"],
            ["PRIORITY", "5"],
            ["RULE", "R_SYS_TIME"],
            ["IF", "SYSTEM", "TIME", "IS", "0:00:30"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            ["PRIORITY", "3"],
            ["RULE", "R_SYS_CLOCK"],
            ["IF", "SYSTEM", "CLOCKTIME", ">=", "6:01:00", "AM"],
            ["THEN", "VALVE", "V1", "STATUS", "IS", "CLOSED"],
            ["RULE", "R_UNSUP_NONZERO_ELSE"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["THEN", "PUMP", "PU1", "SETTING", "IS", "0.8"],
            ["ELSE", "PUMP", "PU1", "SETTING", "IS", "0.5"],
            ["RULE", "R_UNSUP_SYS_ELSE"],
            ["IF", "SYSTEM", "TIME", "IS", "0:01:00"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            ["ELSE", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_UNSUP_SYS_BELOW"],
            ["IF", "SYSTEM", "TIME", "BELOW", "1:00"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_UNSUP_SYS_BAD_T"],
            ["IF", "SYSTEM", "CLOCKTIME", "IS", "bad", "AM"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_UNSUP_BAD_PRIO"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["PRIORITY", "high"],
            ["RULE", "R_UNSUP_BAD_ELSE_ACT"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["ELSE", "PIPE", "P1", "STATUS", "IS", "CLOSED"],
            ["RULE", "R_UNSUP_OR"],
            ["IF", "TANK", "T1", "LEVEL", "BELOW", "10"],
            ["OR", "TANK", "T2", "LEVEL", "BELOW", "10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["RULE", "R_UNSUP_OBJ"],
            ["IF", "RESERVOIR", "R1", "HEAD", "ABOVE", "100"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
        ],
    }
    thresh, timed, unsupported = _parse_rules(sec)
    assert unsupported == 9
    assert timed == [
        ("PU1", "CLOSED", pytest.approx(30.0), 3.0),
        ("V1", "CLOSED", pytest.approx(60.0), 0.0),
    ]
    assert thresh == [
        ("R_MULTI_THEN_0", "PU1", "OPEN", "T1", "LEVEL", "BELOW", 10.0, 2.0),
        ("R_MULTI_THEN_1", "V1", "80", "T1", "LEVEL", "BELOW", 10.0, 2.0),
        ("R_ELSE_SAME_OPEN", "PU2", "OPEN", "T1", "LEVEL", "BELOW", 12.0, 0.0),
        ("R_ELSE_SAME_CLOSED", "V2", "OPEN", "J1", "PRESSURE", "BELOW", 70.0, 5.0),
        ("R_ELSE_SAME_CLOSED_else_1", "V3", "OPEN", "J1", "PRESSURE", "BELOW", 70.0, 5.0),
    ]


def test_load_inp_clocktime_controls_and_rule_priority_e2e(tmp_path: Path) -> None:
    """AT CLOCKTIME controls and PRIORITY-ranked SYSTEM/node rules execute in run()."""
    inp_path = tmp_path / "clocktime_priority.inp"
    inp_path.write_text(
        """[TIMES]
Start ClockTime 6:00 AM

[JUNCTIONS]
J1   0   0
J2   0   0

[RESERVOIRS]
R1   160
R2   100

[PIPES]
P1   R1   J1   400   12   130   0   OPEN
P2   J2   R2   400   12   130   0   OPEN

[VALVES]
V1   J1   J2   12   TCV   0

[CONTROLS]
LINK V1 STATUS CLOSED AT CLOCKTIME 6:00:00.2 AM

[RULES]
RULE LOW_PRIO_KEEP_OPEN
IF SYSTEM CLOCKTIME IS 6:00:00.2 AM
THEN VALVE V1 STATUS IS OPEN
PRIORITY 0

RULE HIGH_PRIO_CLOSE
IF SYSTEM CLOCKTIME IS 6:00:00.2 AM
THEN VALVE V1 STATUS IS CLOSED
PRIORITY 5

RULE LOW_PRIO_PRESS
IF JUNCTION J1 PRESSURE ABOVE 999
THEN VALVE V1 STATUS IS OPEN
PRIORITY 1

RULE HIGH_PRIO_PRESS
IF JUNCTION J1 PRESSURE ABOVE 40
THEN VALVE V1 STATUS IS CLOSED
PRIORITY 4

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    valve_scheds: list[tuple[str, list]] = []
    added_rules: list[m.ControlRuleInput] = []
    orig_add = m.MOCSolver.add_control_rule
    orig_vs = m.MOCSolver.set_valve_schedule

    def cap_vs(self, nid, sched):
        valve_scheds.append((nid, list(sched)))
        return orig_vs(self, nid, sched)

    def cap_rule(self, cr):
        added_rules.append(cr)
        return orig_add(self, cr)

    with (
        mock.patch.object(m.MOCSolver, "set_valve_schedule", cap_vs),
        mock.patch.object(m.MOCSolver, "add_control_rule", cap_rule),
    ):
        solver = m.load_inp(
            str(inp_path),
            use_wntr=False,
            initial_flows={"P1": 500.0, "P2": 500.0, "V1": 500.0},
            initial_heads={"J1": 155.0, "J2": 105.0},
        )

    assert valve_scheds == [("_VALVE_V1", [(0.0, 100.0), (pytest.approx(0.2), 0.0)])]
    assert len(added_rules) == 1
    assert added_rules[0].id == "HIGH_PRIO_PRESS"
    assert added_rules[0].threshold == pytest.approx(40.0)

    res = solver.run(total_time=0.6, dt=0.01)
    assert res["valve_setting"]["_VALVE_V1"][-1] == pytest.approx(0.0)


def test_parse_rules_system_time_windows_and_invalid_multi_and() -> None:
    """Two-clause SYSTEM TIME/CLOCKTIME AND time windows parse into schedule events; invalid forms warn."""
    sec = {
        "TIMES": [["Start", "ClockTime", "6:00", "AM"]],
        "RULES": [
            # TOU clocktime window with THEN + ELSE (t_start > 0 emits initial ELSE at t=0)
            ["RULE", "TOU_PEAK"],
            ["IF", "SYSTEM", "CLOCKTIME", ">=", "6:00:10", "AM"],
            ["AND", "SYSTEM", "CLOCKTIME", "<", "6:00:25", "AM"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            ["ELSE", "PUMP", "PU1", "STATUS", "IS", "OPEN"],
            ["PRIORITY", "2"],
            # Elapsed time window starting at 0 without ELSE
            ["RULE", "START_WINDOW"],
            ["IF", "SYSTEM", "TIME", "ABOVE", "0"],
            ["AND", "SYSTEM", "TIME", "BELOW", "0:00:05"],
            ["THEN", "VALVE", "V1", "SETTING", "IS", "50"],
            # Inverted bounds (t_start >= t_end) -> unsupported
            ["RULE", "BAD_INVERTED"],
            ["IF", "SYSTEM", "TIME", ">=", "0:00:20"],
            ["AND", "SYSTEM", "TIME", "<=", "0:00:10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            # Two upper bounds (no lower bound) -> unsupported
            ["RULE", "BAD_BOUNDS"],
            ["IF", "SYSTEM", "TIME", "<", "0:00:10"],
            ["AND", "SYSTEM", "TIME", "<=", "0:00:20"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            # Three AND premises -> unsupported
            ["RULE", "BAD_THREE_AND"],
            ["IF", "SYSTEM", "TIME", ">=", "0:00:05"],
            ["AND", "SYSTEM", "TIME", "<", "0:00:15"],
            ["AND", "NODE", "J1", "PRESSURE", "ABOVE", "20"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            # Invalid operator on single-clause SYSTEM rule -> unsupported
            ["RULE", "BAD_SYS_OP"],
            ["IF", "SYSTEM", "TIME", "<>", "0:00:10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            # AND after PRIORITY (state == DONE) -> malformed / unsupported
            ["RULE", "BAD_AND_AFTER_PRIO"],
            ["IF", "SYSTEM", "TIME", "IS", "0:00:10"],
            ["THEN", "PUMP", "PU1", "STATUS", "IS", "CLOSED"],
            ["PRIORITY", "1"],
            ["AND", "VALVE", "V1", "STATUS", "IS", "CLOSED"],
        ],
    }
    thresh, timed, unsupported = _parse_rules(sec)
    assert thresh == []
    assert unsupported == 5
    assert timed == [
        ("PU1", "OPEN", pytest.approx(0.0), 2.0),
        ("PU1", "CLOSED", pytest.approx(10.0), 2.0),
        ("PU1", "OPEN", pytest.approx(25.0), 2.0),
        ("V1", "50", pytest.approx(0.0), 0.0),
    ]


def test_load_inp_reservoir_head_pattern_and_tou_window_e2e(tmp_path: Path) -> None:
    """[RESERVOIRS] head patterns call set_head_schedule() and TOU time-window rules run end-to-end."""
    inp_path = tmp_path / "reservoir_pattern_tou.inp"
    inp_path.write_text(
        """[TIMES]
Pattern Timestep 0:00:00.2
Start ClockTime 6:00 AM

[PATTERNS]
HPAT 1.0 1.25 1.25

[JUNCTIONS]
J1 0 0
J2 0 0

[RESERVOIRS]
R1 100 HPAT
R2 80

[PIPES]
P1 R1 J1 400 12 130 0 OPEN
P2 J2 R2 400 12 130 0 OPEN

[VALVES]
V1 J1 J2 12 TCV 0

[RULES]
RULE TOU_CLOSE_WINDOW
IF SYSTEM CLOCKTIME >= 6:00:00.1 AM
AND SYSTEM CLOCKTIME < 6:00:00.3 AM
THEN VALVE V1 STATUS IS CLOSED
ELSE VALVE V1 STATUS IS OPEN
PRIORITY 3

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    head_scheds: list[tuple[str, list]] = []
    valve_scheds: list[tuple[str, list]] = []
    orig_hs = m.MOCSolver.set_head_schedule
    orig_vs = m.MOCSolver.set_valve_schedule

    def cap_hs(self, nid, sched):
        head_scheds.append((nid, list(sched)))
        return orig_hs(self, nid, sched)

    def cap_vs(self, nid, sched):
        valve_scheds.append((nid, list(sched)))
        return orig_vs(self, nid, sched)

    with (
        mock.patch.object(m.MOCSolver, "set_head_schedule", cap_hs),
        mock.patch.object(m.MOCSolver, "set_valve_schedule", cap_vs),
    ):
        solver = m.load_inp(
            str(inp_path),
            use_wntr=False,
            initial_flows={"P1": 300.0, "P2": 300.0, "V1": 300.0},
            initial_heads={"J1": 95.0, "J2": 85.0},
        )

    assert head_scheds == [
        ("R1", [(0.0, 100.0), (pytest.approx(0.2), 125.0), (pytest.approx(0.4), 125.0)])
    ]
    assert valve_scheds == [
        ("_VALVE_V1", [(0.0, 100.0), (pytest.approx(0.1), 0.0), (pytest.approx(0.3), 100.0)])
    ]

    res = solver.run(total_time=0.5, dt=0.01)
    assert res["node_head"]["R1"][0] == pytest.approx(100.0, abs=0.5)
    assert res["node_head"]["R1"][-1] == pytest.approx(125.0, abs=0.5)
    idx_close = int(round(0.1 / 0.01))
    assert res["valve_setting"]["_VALVE_V1"][idx_close] == pytest.approx(0.0, abs=1e-6)
    assert res["valve_setting"]["_VALVE_V1"][-1] == pytest.approx(100.0)


def test_load_inp_multi_device_wntr_parity_benchmark(tmp_path: Path) -> None:
    """Multi-device INP (reservoir head pattern, pump, CV, PRV, demand pattern, TOU window) matches wntr steady state."""
    wntr = pytest.importorskip("wntr")
    inp_path = tmp_path / "utility_parity.inp"
    inp_path.write_text(
        """[TITLE]
Multi-device utility parity benchmark

[TIMES]
Duration 0:05
Hydraulic Timestep 0:01
Pattern Timestep 0:00:01
Start ClockTime 6:00 AM

[PATTERNS]
HPAT 1.1 1.15
DPAT 1.0 1.1

[RESERVOIRS]
R_SRC 100 HPAT

[TANKS]
T_ZONE 120 20 0 40 50 0

[JUNCTIONS]
J_SUC 50 0
J_DIS 50 0
J_PRV_IN 50 0
J_PRV_OUT 50 0
J_ZONE 50 200 DPAT

[PIPES]
P_SUC R_SRC J_SUC 200 12 130 0 OPEN
P_CV J_DIS J_PRV_IN 500 12 130 0 CV
P_DIST J_PRV_OUT J_ZONE 500 12 130 0 OPEN
P_TANK J_ZONE T_ZONE 300 12 130 0 OPEN

[PUMPS]
PU1 J_SUC J_DIS HEAD C_PUMP

[VALVES]
PRV1 J_PRV_IN J_PRV_OUT 12 PRV 45 0

[CURVES]
C_PUMP 0 120
C_PUMP 400 100
C_PUMP 800 40

[RULES]
RULE TOU_PUMP_PAUSE
IF SYSTEM CLOCKTIME >= 6:00:01 AM
AND SYSTEM CLOCKTIME < 6:00:02 AM
THEN PUMP PU1 STATUS IS CLOSED
ELSE PUMP PU1 STATUS IS OPEN

[OPTIONS]
UNITS GPM
HEADLOSS H-W
""",
        encoding="utf-8",
    )
    wn = wntr.network.WaterNetworkModel(str(inp_path))
    wntr_res = wntr.sim.EpanetSimulator(wn).run_sim()

    solver = m.load_inp(str(inp_path), use_wntr=True)
    res = solver.run(total_time=2.5, dt=0.05)

    # Initial t=0 heads match wntr steady state (including R_SRC = 1.1 * 100 = 110 ft)
    assert res["node_head"]["R_SRC"][0] == pytest.approx(110.0, abs=0.5)
    for nid in ("R_SRC", "J_SUC", "J_DIS", "J_PRV_IN", "J_PRV_OUT", "J_ZONE", "T_ZONE"):
        wntr_head_ft = float(wntr_res.node["head"].iloc[0][nid]) / 0.3048
        assert res["node_head"][nid][0] == pytest.approx(wntr_head_ft, abs=0.5)

    assert res["node_head"]["R_SRC"][-1] == pytest.approx(115.0, abs=0.5)
    assert res["pump_speed"]["_PUMP_PU1"][0] == pytest.approx(100.0)
    idx_closed = int(round(1.0 / 0.05))
    assert res["pump_speed"]["_PUMP_PU1"][idx_closed] == pytest.approx(0.0, abs=1e-6)
    assert res["pump_speed"]["_PUMP_PU1"][-1] == pytest.approx(100.0)
