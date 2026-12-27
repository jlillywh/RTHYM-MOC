"""An air valve takes in air at open-air pressure only; a vent back pressure only holds air back on its way out."""

import numpy as np
import pytest

import rthym_moc as m

DT_S = 0.01
AREA_FT2 = np.pi * 3.0**2 / 4.0
ELEV_FT = 18.1
GPM_PER_CFS = 448.831


def _run(release_head_ft, *, polytropic_n=1.0, downstream_head=25.0, seconds=60.0):
    """A 36 in main; the valve shuts from 5 to 6 s, 500 ft upstream of the air valve."""
    solver = m.MOCSolver()

    def node(node_id, node_type, **kwargs):
        n = m.NodeInput()
        n.id, n.type = node_id, node_type
        for key, value in kwargs.items():
            setattr(n, key, value)
        solver.add_node(n)

    def pipe(pipe_id, a, b, length):
        p = m.PipeInput()
        p.id, p.from_node, p.to_node, p.length = pipe_id, a, b, length
        p.diameter, p.roughness, p.flow_gpm = 36.0, 130.0, 0.0
        solver.add_pipe(p)

    node("Up", "PressureBoundary", head=100.0)
    node("V", "Valve", head=60.0, elevation=ELEV_FT, diameter=24.0, current_setting=100.0)
    node("AV", "AirValve", head=60.0, elevation=ELEV_FT, diameter=6.0, air_release_diameter=0.25,
         air_release_head=release_head_ft, air_polytropic_n=polytropic_n)
    node("Down", "PressureBoundary", head=downstream_head)
    pipe("P1", "Up", "V", 1000.0)
    pipe("PV", "V", "AV", 500.0)
    pipe("P2", "AV", "Down", 1000.0)
    steps = int(round(seconds / DT_S))
    time = np.arange(1, steps + 1) * DT_S
    head, pocket = np.zeros(steps), np.zeros(steps)
    solver.set_dt(DT_S)
    solver.initGrid()
    for i, t in enumerate(time):
        solver.set_valve_setting("V", 100.0 * float(np.clip(6.0 - t, 0.0, 1.0)))
        solver.stepMOC()
        head[i], pocket[i] = solver.get_node_head("AV"), solver.get_node_gas_volume("AV")
    # Air in the pocket, as a volume at open-air pressure.
    atm = solver.get_atmospheric_head_ft()
    air = pocket * np.maximum(0.0, (head - ELEV_FT + atm) / atm) ** (1.0 / polytropic_n)
    return time, head, pocket, air


@pytest.mark.parametrize("polytropic_n", [1.0, 1.2])
@pytest.mark.parametrize("release_head_ft", [0.0, 20.0])
def test_air_comes_in_only_below_open_air_pressure(release_head_ft, polytropic_n):
    _, head, pocket, air = _run(release_head_ft, polytropic_n=polytropic_n)
    assert pocket.max() > 1.0, "the closing valve must draw air in"
    gained = np.diff(air)
    # Heads are per step, so allow the step in which the head crosses the valve's elevation.
    outside = (head[1:] > ELEV_FT + 1e-6) & (head[:-1] > ELEV_FT + 1e-6)
    assert gained[outside].max(initial=0.0) < 1e-6


def test_back_pressure_does_not_pump_water():
    """With a back pressure the pocket used to be fed at that pressure: a steady 40,000 gpm without end."""
    time, _, pocket, _ = _run(20.0, seconds=120.0)
    late = time > 60.0
    growth_gpm = np.polyfit(time[late], pocket[late], 1)[0] * GPM_PER_CFS
    assert abs(growth_gpm) < 2000.0
    assert pocket.max() < 1000.0 * AREA_FT2, "more air than the pipe downstream can hold"


def test_air_leaves_only_above_the_back_pressure():
    _, head, _, air = _run(20.0)
    lost = -np.diff(air)
    below = (head[1:] < ELEV_FT + 20.0 - 1e-6) & (head[:-1] < ELEV_FT + 20.0 - 1e-6)
    assert lost[below].max(initial=0.0) < 1e-6
    held, free = _run(20.0, downstream_head=60.0), _run(0.0, downstream_head=60.0)
    assert held[3][-1] > 0.0 or free[3][-1] == 0.0
    above = held[1][1:] > ELEV_FT + 20.0 + 1e-6
    assert (-np.diff(held[3]))[above].max(initial=0.0) > 0.0, "above the back pressure air must leave"


@pytest.mark.parametrize("polytropic_n", [1.0, 1.2])
def test_negative_back_pressure_is_open_air(polytropic_n):
    for a, b in zip(_run(-5.0, polytropic_n=polytropic_n), _run(0.0, polytropic_n=polytropic_n)):
        np.testing.assert_array_equal(a, b)
