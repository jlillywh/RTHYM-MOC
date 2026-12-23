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

## Completed (2026-12-22 Night Shift — `feat/verification-roadmap-and-suite`)

All 14 initial Next items plus Fallback Pool edge-case testing were completed:

- [x] 1. Fix MSVC Debug build (`/O2` + `/RTC1`) & remove unused `stepInteriorSegmentDvcm` (`3073749`)
- [x] 2. Add analytical series-pipe & branched-junction transmission/reflection verification suite (`871a7ed`)
- [x] 3. Add hydropneumatic tank analytical oscillation & energy-balance verification (`2603984`)
- [x] 4. Add spatial/temporal $h$-convergence & Courant-number interpolation study tests (`49a534a`)
- [x] 5. Add global & local mass-conservation and mechanical-energy conservation test suite (`2a1f4c9`)
- [x] 6. Fix altitude-aware `HydropneumaticTank` `gas_pressure_psi` and `Standpipe` `tank_flow_gpm` telemetry (`eccef6d`)
- [x] 7. Fix wet-well / multi-pipe `Pump` rotational inertia coast-down on power outage (`b221129`)
- [x] 8. Fix `PRV`/`PSV`/`PBV` DVCM state preservation and active-mode vapor-floor handling (`9063e5c`)
- [x] 9. Fix `total_time == 0` envelope init and `chainage_air_valve` pipe/air-valve field preservation (`505e468`)
- [x] 10. Add Bergant–Simpson Adelaide grid-refinement, friction-model & mid-pipe verification tests (`fdf97e0`)
- [x] 11. Add deterministic seeded property-based & fuzz test suite for MOC topologies and devices (`407f524`)
- [x] 12. Add multi-timescale surge-to-extended-operations stability & drift verification (`a52399c`)
- [x] 13. Expand native C++ Doctest suite from 6 to 16 tests / 3,689 assertions (`649e2ef`)
- [x] 14. Build performance profiling harness (`scripts/profile_moc_engine.py`) and publish `docs/verification_report.md` (`9db4243`)
- [x] Fallback A. AirValve high-altitude polytropic/anti-slam and 4-quadrant Pump Suter edge-case suite (`570ff9c`)

---

## Next (Ready Queue — Wave 2)

Execute top-down on feature branches. Never loosen tolerances or regenerate
baselines; every fix gets a regression test.

1. **Audit & interpolate unsteady friction at characteristic feet in `interpolation_mode=True` ($Cr < 1$)**
   - *Done when:* `moc_solver.cpp` interpolates `usf_A`/`usf_B` along the $C^+/C^-$ characteristic foot when `interpolation_mode_ == true` (for `VardyBrownIIR`, `Vitkovsky`, `BrunoneIIR`), verified by a Courant-sweep accuracy test showing improved $Cr < 1$ convergence against $Cr = 1.0$ without regressing any existing test.

2. **Add analytical viscoelastic frequency-domain dispersion & Covas (2005) quantitative peak/period check**
   - *Done when:* `tests/test_viscoelastic_dispersion_verification.py` verifies single- and multi-element Kelvin–Voigt effective wave speed $a_{\text{eff}}(\omega)$ and attenuation against the closed-form complex wave-number dispersion relation within `< 2%`.

3. **Add Thorley dynamic check-valve slam analytical formula $\Delta H = a V_R / g$ direct verification**
   - *Done when:* `tests/test_check_valve_slam_analytical.py` verifies downstream pressure jump $\Delta H_{\text{slam}}$ against exact $a V_R / g$ across `Nozzle`, `DualPlate`, `TiltingDisc`, `Swing`, and `Custom` presets within `< 5%`.

4. **Resolve `rthym_moc/sizing.py` `recommended_loss_coeff_in/out` ($K$-factor vs $C_d$ convention) pending CEO approval**
   - *Done when:* CEO confirms whether `recommended_loss_coeff_in/out` should return orifice discharge coefficients $C_d \in (0, 1]$ matching `NodeInput` (`loss_coeff_in < loss_coeff_out`, e.g., `0.4` / `0.7`) or be renamed, and `sizing.py` + `tests/test_forces_and_sizing.py` are updated with a physics test proving inflow damping > outflow resistance.

5. **Audit `QuasiSteady` Hazen–Williams inner-loop performance (`exp(-0.148 * log(|V|))`)**
   - *Done when:* Profiling identifies whether a fast power approximation or cached coefficient speeds up `QuasiSteady` by > 25% while keeping head traces identical within `1e-9 ft`, verified by `scripts/profile_moc_engine.py` and full pytest suite.

6. **Add EPANET `[RULES]` multi-condition node premises (`AND`/`OR`) and import parity tests**
   - *Done when:* Remaining `docs/industry_roadmap.md` item 4 gap (multi-condition node `[RULES]`) is implemented in `rthym_moc/epanet.py` with 100% coverage and deterministic control-sequence tests.

7. **Add WASM parity verification in local CI if Emscripten toolchain is installed on TRADMAN**
   - *Done when:* `bash build_wasm.sh` and `pytest -q bindings/wasm/tests --override-ini='addopts='` pass locally and verify parity with C++ fixes from Wave 1 (HPT altitude, Standpipe flow, wet-well pump inertia, PRV/PSV/PBV DVCM).

8. **Add multi-device energy-conservation audit (Pipe + Standpipe + HPT total system energy)**
   - *Done when:* `tests/test_mass_and_energy_conservation.py` includes a full coupled system energy invariant combining pipe elastic/kinetic energy + standpipe gravitational potential energy $\frac{1}{2} A_s (H_s - H_0)^2$ + HPT polytropic gas compression work, conserved within `< 1.5%`.

9. **Add C++ sanitizers / strict-warning audit (`-Wall -Wextra -Wpedantic` / `/W4`)**
   - *Done when:* `src/solver/moc_solver.cpp` compiles cleanly under MSVC `/W4` (and GCC/Clang `-Wall -Wextra` in CI) with zero unused-variable, sign-conversion, or dead-code warnings.

10. **Add long-duration multi-event DVCM fatigue & air-valve hysteresis soak test (`@pytest.mark.slow`)**
    - *Done when:* A slow soak test runs 10+ consecutive pump-trip/restart cycles with combined interior DVCM + polytropic anti-slam air valves + SAV, verifying zero state drift, zero negative volumes, and bounded cavity/air-mass closure.

---

## Fallback Pool (Once Next Queue Is Cleared)

- Audit and test `interpolation_mode=True` unsteady-friction characteristic-foot interpolation (`usf_A`/`usf_B` at $Cr < 1$).
- Audit `AirValve` extreme-parameter robustness (high `air_polytropic_n`, zero-mass/rapid-rejoin edge cases, dual-stage anti-slam hysteresis).
- Audit `Pump` four-quadrant Suter curve continuity across all 4 quadrants and custom multi-point pump-curve boundary edge cases.
- Verify slow test suite (`pytest -m slow`) and notebook parity (`scripts/verify_verification_notebooks.py`).
- Review `rthym_moc/sizing.py` `recommended_loss_coeff_in/out` ($K$-factor vs $C_d$ convention) and flag for CEO decision before changing any public API contract.
