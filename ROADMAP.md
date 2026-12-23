# RTHYM-MOC Verification, Testing & Engine Hardening Roadmap

## Vision

**R-THYM is one unified schematic model across timescales — from millisecond
Method-of-Characteristics (MOC) hydraulic surge to seasonal water-system
operations.** To serve as the transient physics kernel beneath that unified
model, **RTHYM-MOC** must be physically rigorous, numerically verified against
independent analytical and experimental benchmarks, conservative in mass and
energy, resilient across arbitrary topologies and edge cases, and fast enough
for interactive and multi-scenario engineering workflows across C++, Python, and
WASM.

Baseline verified at `main@32ae540` on TRADMAN (Windows 11, Python 3.12, MSVC 14.44):
- `ruff check rthym_moc`: **PASS**
- `mypy rthym_moc`: **PASS** (11 source files)
- `pytest --cov=rthym_moc --cov-fail-under=100`: **586 passed, 2 skipped, 5 deselected; 100.00% coverage**
- `ctest` (Release): **1/1 passed** (`rthym_core_tests`; MSVC Debug currently fails with `D8016: '/O2' and '/RTC1' incompatible`)

---

## Milestones

### Milestone 1 — Analytical & Published Benchmark Verification Suite
Establish an independent, closed-form and literature-backed verification suite
beyond snapshot regressions:
- Impedance transmission and reflection at series pipe transitions and branched
  3-pipe junctions (Wylie & Streeter / Chaudhry exact analytical coefficients).
- Dead-end wave doubling and matched-impedance non-reflecting boundary laws.
- Hydropneumatic surge-tank linearized natural period and frictionless
  polytropic energy-balance excursion bounds (Wylie & Streeter §7.5 / Parmakian).
- Bergant & Simpson (1999) Adelaide column-separation verification across grid
  refinement, friction models, and both valve and mid-pipe pressure gauges.
- Thorley dynamic check-valve slam surge $\Delta H = a V_R / g$ across presets
  and viscoelastic pipe-wall dispersion/attenuation against Covas (2005).

### Milestone 2 — Convergence, Courant-Number & Multi-Timescale Studies
Quantify numerical discretization accuracy, stability, and long-horizon fidelity:
- Spatial/temporal $h$-refinement convergence-order study ($N \in [10, 160]$) on
  smooth gradual-closure transients with measured $L_2$/$L_\infty$ convergence rates.
- Courant-number sweep ($Cr \in [0.25, 1.0]$) quantifying linear-interpolation
  numerical dissipation/dispersion versus wave-speed adjustment distortion on
  incommensurate multi-pipe networks.
- Multi-timescale fidelity check bridging millisecond MOC surge into extended
  quiet-hold and slow operational demand/head ramps without secular drift.

### Milestone 3 — Conservation Laws & Core Solver Hardening
Prove fundamental physical conservation invariants and eliminate core C++ /
build / helper defects discovered during engine audits:
- Global and local mass conservation across closed networks, junctions,
  standpipes, hydropneumatic tanks, air valves, and DVCM vapor cavities.
- Global mechanical energy conservation (elastic + kinetic + surge-device
  stored energy) in frictionless oscillations and strict passivity (no spurious
  energy creation) across all unsteady-friction and viscoelastic models.
- Fix identified core defects (each with a dedicated regression test): MSVC
  Debug `/O2`+`/RTC1` conflict, `HydropneumaticTank` altitude-aware
  `gas_pressure_psi`, `Standpipe` `tank_flow_gpm` telemetry, wet-well `Pump`
  power-outage rotational inertia coast-down, `PRV`/`PSV`/`PBV` DVCM and vapor
  clamp consistency, `total_time == 0` envelope initialization, `chainage_air_valve`
  property preservation, and dead-code cleanup.
- Expand native C++ Doctest coverage in `tests/cpp/test_core.cpp` beyond the
  current 6 smoke cases.

### Milestone 4 — Property-Based, Fuzz & Invariant Stress Testing
Verify robustness under broad, adversarial, and randomized valid inputs without
adding heavy runtime dependencies:
- Deterministic seeded randomized topology and parameter fuzzer covering
  series, branched, and looped networks with all node types, friction formulas,
  cavitation models, and interpolation modes.
- Core physical/API invariants: zero NaN/Inf, non-negative cavity volumes,
  `valve_position` in `[0, 1]`, exact running-envelope vs trace-extrema
  agreement, bit-identical deterministic repeatability, and US-vs-SI equivalence.
- Boundary-condition edge fuzzing (extreme stiffness ratios, tiny/huge `dt`,
  rapid repeated valve/pump cycling, high-elevation vapor limits, zero-flow
  reversals).

### Milestone 5 — Performance Profiling & Documented Validation Report
Quantify engine throughput and publish a reproducible, evidence-backed
validation report:
- Repeatable profiling harness measuring `initGrid`, `stepMOC`, and serialization
  throughput (segment-steps/sec) across friction models (`Steady`, `QuasiSteady`,
  `VardyBrownIIR`, `Vitkovsky`), cavitation modes (`LegacyClamp`, `DVCM`, interior
  `DVCM`), viscoelastic walls, and `interpolation_mode`, plus `LP-PERF-01`.
- Publication-grade `docs/verification_report.md` summarizing analytical error
  tables, convergence orders, Courant trade-offs, mass/energy conservation
  residuals, Bergant/Adelaide accuracy, and throughput profiles.

---

## Next (Ready Queue)

Execute top-down on feature branches. Never loosen tolerances or regenerate
baselines; every fix gets a regression test.

1. **Fix MSVC Debug build (`/O2` + `/RTC1`) & remove unused `stepInteriorSegmentDvcm`**
   - *Done when:* `CMakeLists.txt` gates `/O2` to non-Debug MSVC configs, dead `stepInteriorSegmentDvcm` is removed from `src/solver/moc_solver.cpp`, both `cmake --build build --config Debug` and `Release` succeed cleanly with zero errors, and `ctest` passes in both configs.

2. **Add analytical series-pipe & branched-junction transmission/reflection verification suite**
   - *Done when:* `tests/test_analytical_wave_mechanics.py` verifies exact Wylie & Streeter / Chaudhry reflection & transmission coefficients ($T, R$) for diameter/wave-speed step transitions, 3-pipe Y-junctions, dead-end pressure doubling ($\Delta H = 2\Delta H_{\text{inc}}$), and matched-impedance non-reflecting orifice termination within `< 0.5%`, and passes in CI.

3. **Add hydropneumatic tank analytical oscillation & energy-balance verification**
   - *Done when:* `tests/test_hpt_analytical_verification.py` verifies linearized small-amplitude natural frequency $\omega_n = \sqrt{n g H_{g,\text{abs},0} A_p / (L V_{g,0})}$ (within `< 2%`) and finite-amplitude frictionless polytropic energy-balance excursion bounds across $n \in \{1.0, 1.2, 1.4\}$, plus exact `C = H_g_abs * V_g^n` conservation.

4. **Add spatial/temporal $h$-convergence & Courant-number interpolation study tests**
   - *Done when:* `tests/test_convergence_and_courant.py` runs an automated grid-refinement sweep ($N = 10, 20, 40, 80, 160$) verifying monotonic $L_2$/$L_\infty$ error reduction and measured convergence rate $\ge 0.9$ on smooth closure, plus a Courant sweep ($Cr \in \{0.3, 0.5, 0.75, 0.9, 1.0\}$) verifying bounded monotonic interpolation damping and zero wave-speed distortion vs wave-speed-adjusted MOC.

5. **Add global & local mass-conservation and mechanical-energy conservation test suite**
   - *Done when:* `tests/test_mass_and_energy_conservation.py` verifies mass balance (Kirchhoff junction continuity, standpipe $\Delta V = \int Q\,dt$, HPT $\Delta V_g = -\int Q\,dt$, DVCM cavity growth/collapse volume integral) and mechanical energy conservation in frictionless standing waves (< 1% drift over 5 periods) plus strict non-creation of energy (passive decay) across `Steady`, `QuasiSteady`, `VardyBrownIIR`, `Vitkovsky`, and viscoelastic walls.

6. **Fix altitude-aware `HydropneumaticTank` `gas_pressure_psi` and `Standpipe` `tank_flow_gpm` telemetry**
   - *Done when:* `moc_solver.cpp` uses `H_ATM_FT` (`atmospheric_head_ft_`) instead of hardcoded `33.9` in `HydropneumaticTank::gas_pressure_psi`, updates `ns.tank_flow_gpm = net_Q / GPM_TO_CFS` in `Standpipe` (and `0.0` when drained), and dedicated regression tests verify exact steady-state `gas_pressure_psi` at 5,000 ft elevation and live `get_node_tank_flow_gpm()` on a standpipe.

7. **Fix wet-well / multi-pipe `Pump` rotational inertia coast-down on power outage**
   - *Done when:* `moc_solver.cpp` preserves `alpha = spd / 100.0` when `!n.has_power && n.inertia_wr2 > 0.0` in the non-inline pump branch so wet-well source pumps with finite `inertia_wr2` coast down smoothly instead of snapping to 0% speed in one step, verified by a regression test comparing `inertia_wr2 = 0` vs `inertia_wr2 > 0` coast-down speed and downsurge attenuation.

8. **Fix `PRV`/`PSV`/`PBV` DVCM state preservation and active-mode vapor-floor handling**
   - *Done when:* `moc_solver.cpp` includes `PRV`/`PSV`/`PBV` in `is_dvcm_supported` so throttled DVCM cavity volumes/collapses are not overwritten post-step, fixes the active-mode `H_dn < H_vap` clamp so upstream head is not spuriously collapsed to `H_vap` (and supports DVCM in active mode), and regression tests verify both throttled and active-mode cavitation at PRV/PSV/PBV nodes without breaking any existing PCV tests.

9. **Fix `total_time == 0` envelope init and `chainage_air_valve` pipe/air-valve field preservation**
   - *Done when:* `MOCSolver::run(total_time=0.0)` reports initial heads/pressures in `node_min/max_head_ft` (not `0.0`), `chainage_air_valve._copy_pipe()` preserves `friction_formula`, `creep_compliance`, and `retardation_times`, `_make_air_valve_node()` forwards `air_polytropic_n`, `air_anti_slam_diameter`, and `air_float_switch_psi`, with regression tests keeping `rthym_moc` at 100% coverage.

10. **Add Bergant–Simpson Adelaide grid-refinement, friction-model & mid-pipe verification tests**
    - *Done when:* `tests/test_bergant_adelaide_extended.py` verifies both moderate and severe Adelaide column-separation cases across grid refinement ($N = 8, 16, 32$) and friction models (`Steady`, `QuasiSteady`, `VardyBrownIIR`, `Vitkovsky`), checking valve AND mid-pipe ($x = L/2$) cavitation/collapse physics, cavity mass closure, and convergence stability.

11. **Add deterministic seeded property-based & fuzz test suite for MOC topologies and devices**
    - *Done when:* `tests/test_property_and_fuzz.py` executes 50+ deterministic seeded randomized networks (series, branched, looped; randomized lengths, diameters, elevations, friction formulas, valve/pump/tank/HPT/air-valve/SRV/SAV/CV/PRV devices; DVCM & LegacyClamp; interpolation on/off) verifying finiteness, physical bounds, envelope-vs-trace exact agreement, deterministic bit-identical reruns, and US-vs-SI equivalence.

12. **Add multi-timescale surge-to-extended-operations stability & drift verification**
    - *Done when:* `tests/test_multi_timescale_stability.py` exercises millisecond MOC valve/pump transients transitioning into long quiet holds and slow operational demand/head schedules (60–120 s at fine `dt`, plus mid-run `dt` stepping via `initGrid`/`stepMOC`), asserting bounded steady-state convergence, zero secular drift, and smooth control-rule/schedule handoff.

13. **Expand native C++ Doctest suite (`tests/cpp/test_core.cpp`)**
    - *Done when:* `tests/cpp/test_core.cpp` grows from 6 to 15+ native C++ tests covering Joukowsky surge, series-pipe wave reflection, junction Kirchhoff continuity, DVCM cavity growth/collapse, HPT altitude pressure, standpipe `tank_flow_gpm`, wet-well pump inertia coast-down, PRV/PSV/PBV cavitation, viscoelastic creep, and invalid-input exceptions, all passing via `ctest`.

14. **Build performance profiling harness and publish `docs/verification_report.md`**
    - *Done when:* `scripts/profile_moc_engine.py` runs cleanly and benchmarks setup vs solve throughput across friction models, cavitation modes, viscoelastic walls, interpolation, and `LP-PERF-01` (with `pytest -m slow tests/test_long_pipeline_perf.py` verified), and `docs/verification_report.md` documents quantitative results for all milestones with exact commands and tolerances.

---

## Fallback Pool (Once Next Queue Is Cleared)

- Audit and test `interpolation_mode=True` unsteady-friction characteristic-foot interpolation (`usf_A`/`usf_B` at $Cr < 1$).
- Audit `AirValve` extreme-parameter robustness (high `air_polytropic_n`, zero-mass/rapid-rejoin edge cases, dual-stage anti-slam hysteresis).
- Audit `Pump` four-quadrant Suter curve continuity across all 4 quadrants and custom multi-point pump-curve boundary edge cases.
- Verify slow test suite (`pytest -m slow`) and notebook parity (`scripts/verify_verification_notebooks.py`).
- Review `rthym_moc/sizing.py` `recommended_loss_coeff_in/out` ($K$-factor vs $C_d$ convention) and flag for CEO decision before changing any public API contract.
