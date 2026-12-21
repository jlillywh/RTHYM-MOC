"""F13 regression tests: steady-head consistency warning, altitude atmospheric/vapor helpers,
and zero-flow startup rebuild of Darcy f and Vardy-Brown B*.

Covers:
  1. Steady-head residual > 0.5 ft between non-device endpoints emits a clear UserWarning
     (and consistent steady heads produce zero steady-head warnings).
  2. Barometric atmospheric head and water vapor gauge pressure at sea level (0 ft -> 33.9 ft,
     ~-14.36 psig) and 5,000 ft Denver altitude (~28.21 ft, ~-11.9 psig), plus solver.set_site_elevation().
  3. Zero-flow startup (flow_gpm = 0) rebuilds Darcy f from pipe roughness (moving away from the
     placeholder 0.02) and Vardy-Brown B* from live turbulent Reynolds number (moving away from
     laminar B* = 26.3744) once turbulent flow develops.
"""

from __future__ import annotations

import warnings

import pytest

import rthym_moc as rm


def test_f13_site_elevation_atmosphere_and_vapor_pressure() -> None:
    """Barometric head and vapor pressure match standard atmosphere at sea level and 5,000 ft."""
    assert rm.atmospheric_head_ft_at_elevation(0.0) == pytest.approx(33.90, abs=0.01)
    assert rm.atmospheric_head_ft_at_elevation(5000.0) == pytest.approx(28.21, abs=0.10)

    # At 5,000 ft and 68 F, water vapor gauge pressure is ~ -11.9 psig (audit F13 exact value)
    pv_sea = rm.vapor_pressure_psig_at_elevation(0.0, 68.0)
    pv_5000 = rm.vapor_pressure_psig_at_elevation(5000.0, 68.0)
    assert pv_sea == pytest.approx(-14.36, abs=0.10)
    assert pv_5000 == pytest.approx(-11.9, abs=0.10)

    solver = rm.MOCSolver()
    assert solver.get_site_elevation() == 0.0
    assert solver.get_atmospheric_head_ft() == pytest.approx(33.90, abs=0.01)
    solver.set_site_elevation(5000.0)
    assert solver.get_site_elevation() == 5000.0
    assert solver.get_atmospheric_head_ft() == pytest.approx(28.21, abs=0.10)


def test_f13_steady_head_consistency_warning() -> None:
    """Mismatched initial heads (> 0.5 ft off HW loss) warn; consistent heads stay clean."""
    L_ft = 2000.0
    D_in = 12.0
    hw_c = 120.0
    q0_gpm = 2000.0
    hf_hw = 10.44 * L_ft * (q0_gpm**1.852) / ((hw_c**1.852) * (D_in**4.871))

    def run_case(h_down: float):
        solver = rm.MOCSolver()
        r1 = rm.NodeInput()
        r1.id = "R1"
        r1.type = "Tank"
        r1.head = 200.0
        solver.add_node(r1)

        r2 = rm.NodeInput()
        r2.id = "R2"
        r2.type = "Tank"
        r2.head = h_down
        solver.add_node(r2)

        p1 = rm.PipeInput()
        p1.id = "P1"
        p1.from_node = "R1"
        p1.to_node = "R2"
        p1.length = L_ft
        p1.diameter = D_in
        p1.roughness = hw_c
        p1.flow_gpm = q0_gpm
        solver.add_pipe(p1)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            solver.run(total_time=0.5, dt=0.01)
        return solver.get_steady_head_warnings(), caught

    # 1. Balanced heads (exact HW loss) -> zero steady-head warnings
    w_ok, _ = run_case(200.0 - hf_hw)
    assert w_ok == [], f"Expected no steady-head warnings for balanced pipe, got {w_ok}"

    # 2. Out-of-balance by 9.5 ft (audit F13 E3a/E3b case) -> emits warning
    w_bad, caught_bad = run_case(200.0 - hf_hw + 9.5)
    assert len(w_bad) == 1
    assert "differ from computed steady friction loss" in w_bad[0]
    assert any("differ from computed steady friction loss" in str(w.message) for w in caught_bad)


def test_f13_zero_flow_start_rebuilds_friction_and_vardy_brown_b_star() -> None:
    """Starting from rest (flow_gpm=0) rebuilds Darcy f and Vardy-Brown B* once turbulent flow develops."""
    solver = rm.MOCSolver()

    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "PressureBoundary"
    r1.head = 100.0
    solver.add_node(r1)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "PressureBoundary"
    r2.head = 100.0
    solver.add_node(r2)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "R2"
    p1.length = 400.0
    p1.diameter = 12.0
    p1.roughness = 150.0  # Smooth pipe -> turbulent f ~ 0.012-0.015 (far from 0.020 default)
    p1.flow_gpm = 0.0  # Start completely at rest!
    solver.add_pipe(p1)

    # Ramp upstream pressure head to accelerate water into turbulent flow (Re >> 4000)
    solver.set_head_schedule("R1", [(0.0, 100.0), (0.05, 100.0), (0.20, 180.0), (2.0, 180.0)])
    solver.run(total_time=2.0, dt=0.01, friction_model=rm.TransientFrictionModel.VardyBrownIIR)

    f_final = solver.get_pipe_friction_factor("P1")
    b_star_final = solver.get_pipe_vb_b_star("P1")

    # Must have rebuilt away from zero-flow laminar B* = 26.3744 and placeholder f = 0.02
    assert b_star_final > 30.0, f"Expected turbulent Vardy-Brown B* > 30 after startup, got {b_star_final:.2f}"
    assert abs(f_final - 0.02) > 0.002, f"Expected Darcy f rebuilt from HW C=150 (not stuck at 0.02), got {f_final:.5f}"


def test_f13_wasm_bindings_expose_f9_to_f13_api():
    """WASM Embind bindings must expose all F9-F13 fields/methods expected by transientWorker.js."""
    from pathlib import Path

    wasm_cpp = (Path(__file__).resolve().parents[1] / "bindings" / "wasm" / "wasm_bindings.cpp").read_text(
        encoding="utf-8"
    )
    required_symbols = [
        '"ValveCurve"',
        '"valve_curve"',
        '"valve_curve_exponent"',
        '"CheckValveType"',
        '"check_valve_type"',
        '"check_valve_thorley_coeff"',
        '"check_valve_thorley_exp"',
        '"overflow_elevation"',
        '"set_site_elevation"',
        '"get_atmospheric_head_ft"',
        '"get_standpipe_level"',
        '"get_standpipe_warnings"',
        '"get_steady_head_warnings"',
        '"atmospheric_head_ft_at_elevation"',
        '"vapor_pressure_psig_at_elevation"',
    ]
    missing = [sym for sym in required_symbols if sym not in wasm_cpp]
    assert not missing, f"Missing F9-F13 Embind bindings in wasm_bindings.cpp: {missing}"
