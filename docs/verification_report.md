# RTHYM-MOC Quantitative Verification, Conservation & Performance Report

This report documents the independent verification, convergence, conservation,
fuzzing, and performance-profiling evidence for **RTHYM-MOC** (`v0.4.2`, built
above `main@32ae540`). It complements [validation.md](validation.md) (trust
taxonomy and test map) and [benchmarking.md](benchmarking.md) (cross-engine
comparisons with TSNet and PTSNet).

---

## 1. Executive Summary

| Verification Pillar | Suite / Artifact | Status | Key Quantitative Result |
|---|---|---|---|
| Analytical wave mechanics | `tests/test_analytical_wave_mechanics.py` | PASS (7/7) | Series & Y-junction $T, R$ and dead-end doubling `< 0.3%`; matched orifice $\|\Gamma\| < 0.03$ |
| Textbook Joukowsky / Allievi / Standpipe | `tests/test_f12_textbook_benchmarks.py` | PASS | Joukowsky `< 1.0%`; $2L/a, 4L/a < 0.5\%$; Allievi recurrence `< 1.0%`; standpipe $T, z_{\max} < 2\%$ |
| Hydropneumatic tank closed-form | `tests/test_hpt_analytical_verification.py` | PASS (7/7) | Linearized $T_n < 2\%$; Parmakian energy integral `< 3%` ($n \in \{1.0, 1.2, 1.4\}$); orifice/volume balance `< 10^{-6}` |
| Bergant–Simpson Adelaide DVCM | `tests/test_dvcm_bergant_adelaide_*.py`, `tests/test_bergant_adelaide_extended.py` | PASS | Moderate & severe lab peaks within tolerance; $N \in \{16, 32, 64\}$ Joukowsky spread `< 3%`; mid-pipe interior DVCM verified |
| $h$-Convergence & Courant sweep | `tests/test_convergence_and_courant.py` | PASS (3/3) | Monotonic $L_2, L_\infty$ reduction ($N = 10 \to 80$ vs $320$, order $p \ge 0.9$, $N=80$ err `< 0.5%`); interpolation $Cr \in [0.3, 1.0]$ non-amplifying & `< 3 ms` transit error |
| Mass & mechanical energy conservation | `tests/test_mass_and_energy_conservation.py` | PASS (11/11) | Kirchhoff `< 10^{-9}` cfs; Standpipe/HPT `< 10^{-6}` ft³; DVCM cavity `< 10^{-12}` ft³; $E(t) + \int P_f\,dt = E(0)$ within `< 1.5%`; zero energy creation across all 7 dissipation modes |
| Multi-timescale stability | `tests/test_multi_timescale_stability.py` | PASS (4/4) | 50 ms surge $\to$ 80 s hold (16,000 steps): `< 0.1 ft` late ptp; slow 60 s ramp tracks rigid-column + friction ODE `< 0.5 ft`; `set_dt()` handoff stable |
| Property-based & fuzz testing | `tests/test_property_and_fuzz.py` | PASS (62/62) | 50 seeded topologies/devices, bit-identical determinism & `clear()` isolation, 10 randomized US/SI equivalence checks (`< 10^{-5}`), extreme 12:1 diameter & 8,000 ft altitude stress |
| Native C++ core Doctest | `tests/cpp/test_core.cpp` | PASS (16/16) | 3,689 C++ assertions passing in both MSVC Debug and Release via `ctest` |
| Performance & LP-PERF-01 | `scripts/profile_moc_engine.py`, `tests/test_long_pipeline_perf.py` | PASS | 22.7 M seg-steps/s (`VardyBrownIIR`), 48.6 M seg-steps/s (`Steady`), 25.7 M seg-steps/s on 20-mile `N=2000`; `LP-PERF-01` budget met |

---

## 2. Analytical & Published Benchmark Verification (Milestone 1)

### 2.1 Wave Transmission, Reflection & Impedance Matching
Verified in `tests/test_analytical_wave_mechanics.py` (Wylie & Streeter 1993 Ch. 3; Chaudhry 2014 Ch. 2):

- **Series-pipe impedance transitions** ($Y_i = A_i / a_i$, $T = \frac{2 Y_1}{Y_1 + Y_2}$, $R = \frac{Y_1 - Y_2}{Y_1 + Y_2}$):
  - Diameter contraction $24\text{ in} \to 12\text{ in}$ ($T = 1.600$, $R = +0.600$): error `< 0.3%`.
  - Diameter expansion $12\text{ in} \to 24\text{ in}$ ($T = 0.400$, $R = -0.600$): error `< 0.3%`.
  - Material wave-speed transition (steel $E = 29\times 10^6$ psi $\to$ HDPE $E = 2\times 10^5$ psi): error `< 0.3%`.
- **Branched 3-pipe Y-junction** ($T = \frac{2 Y_1}{Y_1 + Y_2 + Y_3}$, $\Delta Q_2 / \Delta Q_3 = Y_2 / Y_3$):
  - Symmetric ($12/12/12$ in, $T = 2/3$) and asymmetric ($18/12/8$ in): both head transmission and acoustic flow split match exact theory within `< 0.3%`.
- **Dead-end doubling**: incident step doubles ($\Delta H_{\text{dead}} = 2 \Delta H_{\text{inc}}$) within `< 0.2%`.
- **Matched-impedance terminal valve**: linearized orifice impedance $R_v = 2 H_0 / Q_0 = B_c = a / (g A)$ absorbs a small rectangular pulse with $|\Gamma| < 0.03$, while $4 B_c$ and $0.25 B_c$ reproduce $\Gamma = \pm 0.60 \pm 0.03$.

### 2.2 Hydropneumatic Surge Tank Closed-Form Verification
Verified in `tests/test_hpt_analytical_verification.py` (Wylie & Streeter §7.5; Parmakian 1963):

- **Small-amplitude linearized mass oscillation** across $n \in \{1.0, 1.2, 1.4\}$:
  - Natural period $T_n = 2\pi \sqrt{\frac{L V_{g,0}}{n g H_{g,\text{abs},0} A_p}}$ matched within `< 2%`; step-response peak doubling $2\Delta H_{\text{step}}$ matched within `< 3%`.
- **Finite-amplitude Parmakian energy-balance excursion** across $n \in \{1.0, 1.2, 1.4\}$:
  - Peak surge rise $\Delta H_{\max}$ and gas compression $\Delta V_{g,\max}$ match the exact polytropic energy integral within `< 3%`.
- **Step-by-step asymmetric orifice & gas continuity**:
  - $V_g^{k+1} = V_g^k - Q_{\text{tank}}\Delta t$ holds to `< 10^{-12}` ft³ and $H_P - H_{\text{tank}}(V_g^k) = K_{\text{dir}} Q |Q|$ holds to `< 10^{-6}` ft across both inflow ($C_{\text{in}}$) and outflow ($C_{\text{out}}$) reversals.

### 2.3 Bergant & Simpson (1999) Adelaide Column-Separation Suite
Verified in `tests/test_dvcm_bergant_adelaide_experiment.py`, `tests/test_dvcm_bergant_adelaide_trace.py`, and `tests/test_bergant_adelaide_extended.py`:

- Moderate ($V_0 = 0.30$ m/s, 1,015 kPa abs) and severe ($V_0 = 1.40$ m/s, 2,057 kPa abs) laboratory peaks match He et al. (2025) / Bergant & Simpson (1999) within acceptance bands.
- Grid refinement $N \in \{16, 32, 64\}$ preserves finiteness, non-negative cavity volume, and `< 3%` primary Joukowsky peak spread.
- True mid-pipe ($x = L/2$) transducer profiling with `enable_interior_dvcm=True` captures initial wave arrival at $L/(2a) \approx 0.0141$ s, interior vapor cavity formation, and secondary collapse rebound (> 800 kPa gauge).
- Unsteady friction models (`VardyBrownIIR`, `Vitkovsky`) match `Steady` on the primary Joukowsky peak (`< 3%`) while attenuating late-time pressure swings strictly more than `Steady`, consistent with Bergant, Simpson & Vítkovský (2001).

---

## 3. Convergence, Courant-Number & Multi-Timescale Studies (Milestone 2)

### 3.1 Spatial / Temporal $h$-Refinement
Verified in `tests/test_convergence_and_courant.py` on a 2,000 ft pipe with power-law closure $\tau = (1 - t/t_c)^{1.5}$ ($t_c = 2.0$ s) against an $N = 320$ reference:

- Strict monotonic reduction in both $L_2$ and $L_\infty$ valve-head trace error across $N \in \{10, 20, 40, 80\}$.
- Observed convergence order $p = \log_2(E_N / E_{2N}) \ge 0.9$ on every grid doubling (consistent with explicit first-order friction/schedule coupling at $Cr = 1.0$).
- At $N = 80$, both relative $L_2$ and peak head error are `< 0.5%`.

### 3.2 Courant-Number Interpolation Study
Verified in `tests/test_convergence_and_courant.py`:

- Across $Cr \in \{0.3, 0.5, 0.75, 0.9, 1.0\}$ in `interpolation_mode=True` on a 20-segment pipe carrying a smooth raised-cosine pulse:
  - Wave-speed distortion is identically `0.0%`.
  - Linear space-line interpolation is strictly non-amplifying (von Neumann stable: peak $\le$ exact $Cr = 1.0$ peak).
  - RMS trace error decreases strictly monotonically as $Cr \to 1.0$.
- On an incommensurate two-pipe series network ($L_1 = 1000$ ft, $L_2 = 1140$ ft at $\Delta t = 0.025$ s), `interpolation_mode=True` preserves wave transit time $(L_1 + L_2)/a$ within `< 3 ms` (more than $3\times$ more accurate than wave-speed adjustment).

### 3.3 Multi-Timescale Stability (Millisecond Surge to Extended Operations)
Verified in `tests/test_multi_timescale_stability.py`:

- **Fast-to-long settling**: 50 ms valve throttle followed by 80 s hold (16,000 steps at $\Delta t = 5$ ms) settles to `< 0.1 ft` peak-to-peak and matches the exact terminal-valve orifice law within `< 1%`.
- **Slow operational ramps**: 60 s smooth demand & reservoir-head ramp tracks the exact rigid-column + friction ODE $H_{J1}(t) = H_{R1}(t) - H_f(Q(t)) - \frac{L}{gA}\frac{dQ}{dt}$ within `< 0.5 ft`.
- **Closed-loop operational control & `set_dt()` handoff**: 30 s Standpipe + Pump + Deadband cycling and 5x mid-run `set_dt()` coarsening (`0.002 s -> 0.01 s`) execute with zero chatter or blowup.

---

## 4. Conservation Laws & Core Engine Fixes (Milestone 3)

### 4.1 Mass & Energy Conservation Invariants
Verified in `tests/test_mass_and_energy_conservation.py`:

- **Local Kirchhoff continuity**: branched & looped 4-pipe network with scheduled demands satisfies $\sum Q_{\text{in}} - \sum Q_{\text{out}} = Q_{\text{dem}}$ to `< 10^{-9}` cfs at every time step.
- **Surge-device mass balance**: Standpipe $A_s \Delta H = \int (Q_{\text{in}} - Q_{\text{out}})\,dt$ and HPT $-\Delta V_g = \int Q_{\text{tank}}\,dt$ hold to `< 10^{-6}` ft³.
- **DVCM cavity continuity**: across a full open–grow–collapse cycle, $\Delta V_c = (Q_{\text{out}} - Q_{\text{in}})\Delta t$ holds to `< 10^{-12}` ft³.
- **Mechanical energy balance & passivity**: in a reservoir–pipe–closed-valve free oscillation (zero net boundary power relative to $H_0$), $E(t) + \int_0^t P_{\text{fric}}(\tau)\,d\tau = E(0)$ holds within `< 1.5%` under both near-frictionless ($C=10000$) and strongly damped ($C=90$, >25% dissipated) regimes. All 7 dissipation modes (`Steady`, `QuasiSteady`, `VardyBrownIIR`, `Vitkovsky`, `VitkovskyCorrected`, `interpolation_mode=True`, and HDPE viscoelastic creep) exhibit strict passivity ($\max E(t)/E(0) \le 1.005$ and net decay).

### 4.2 Engine & Build Defects Fixed (with Regression Tests)

| Defect | Root Cause | Fix & Regression Test |
|---|---|---|
| MSVC Debug build failure (`D8016: /O2 and /RTC1 incompatible`) | Unconditional `/O2` on `rthym_core` MSVC compile options in `CMakeLists.txt` | Gated `/O2` to `$<NOT:$<CONFIG:Debug>>`; removed unused dead `stepInteriorSegmentDvcm` in `moc_solver.cpp`; verified Debug + Release `ctest` |
| HPT `gas_pressure_psi` ignored site altitude | Hardcoded `33.9` instead of `H_ATM_FT` (`atmospheric_head_ft_`) at `moc_solver.cpp` | Replaced `33.9` with `H_ATM_FT`; exposed optional telemetry fields in Python `capture_step_snapshot()`; `tests/test_hpt_altitude_and_standpipe_telemetry.py` |
| Standpipe `get_node_tank_flow_gpm()` always returned `0.0` | `Standpipe` branch computed `net_Q` without assigning `ns.tank_flow_gpm` | Populated `ns.tank_flow_gpm = net_Q / GPM_TO_CFS` (and `0.0` when drained) and included `Standpipe` in `StepSnapshot`; `tests/test_hpt_altitude_and_standpipe_telemetry.py` |
| Wet-well / multi-pipe `Pump` rotational inertia dead code | `if (!n.has_power)` zeroed `alpha` before the `if (!n.has_power && n.inertia_wr2 > 0.0)` coast-down block | Gated instant zeroing to `if (!n.has_power && n.inertia_wr2 <= 0.0)` and guarded non-power-law custom pump curves; `tests/test_wet_well_pump_inertia.py` |
| `PRV`/`PSV`/`PBV` DVCM overwritten & active-mode vapor clamp collapsed `H_up` | Post-step `is_dvcm_supported` omitted `PRV`/`PSV`/`PBV`, and active `H_dn < H_vap` clamp solved `Q = (C_up - H_vap)/Bi` ignoring PSV/PBV setpoints | Added `PRV`/`PSV`/`PBV` to `is_dvcm_supported` and implemented setpoint-preserving active-mode DVCM and vapor-clamp lambdas; `tests/test_pcv_dvcm_and_vapor_clamp.py` |
| `run(total_time=0.0)` returned `0.0` for `node_min/max_head_ft` | Running envelope fields initialized only inside `stepMOC()` | Fallback to initial node head/pressure when `!ns.envelope_initialized`; `tests/test_zero_time_and_chainage_preservation.py` |
| `chainage_air_valve` dropped `friction_formula`, viscoelastic creep, and polytropic/anti-slam air-valve kwargs | `_copy_pipe()` and `_make_air_valve_node()` omitted newer `PipeInput`/`NodeInput` fields | Forwarded all missing fields while maintaining 100% coverage; `tests/test_zero_time_and_chainage_preservation.py` |

---

## 5. Performance Profiling (Milestone 5)

Measured on TRADMAN (Windows 11 AMD64, MSVC 19.44 `/O2`, Python 3.12.10, `rthym-moc 0.4.2`) via `python scripts/profile_moc_engine.py --repeats 3`:

| Case | Segs | Steps | `initGrid` (ms) | `stepMOC` loop (ms) | Full `run()` (ms) | `stepMOC` (M seg-steps/s) | `run()` (M seg-steps/s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single_4000ft_Steady` | 200 | 2,000 | 0.01 | 8.23 | 11.08 | 48.59 | 36.10 |
| `single_4000ft_Vitkovsky` | 200 | 2,000 | 0.02 | 14.77 | 19.04 | 27.07 | 21.01 |
| `single_4000ft_InterpCr0.9` | 180 | 2,000 | 0.02 | 13.96 | 16.91 | 25.80 | 21.29 |
| `single_4000ft_VardyBrownIIR` | 200 | 2,000 | 0.02 | 17.64 | 22.30 | 22.68 | 17.94 |
| `single_4000ft_DVCM` | 200 | 2,000 | 0.01 | 17.84 | 19.16 | 22.42 | 20.87 |
| `single_4000ft_QuasiSteady` | 200 | 2,000 | 0.01 | 21.19 | 35.16 | 18.88 | 11.38 |
| `single_4000ft_InteriorDVCM` | 200 | 2,000 | 0.01 | 23.91 | 30.69 | 16.73 | 13.04 |
| `single_4000ft_Viscoelastic` | 772 | 2,000 | 0.07 | 131.10 | 167.94 | 11.78 | 9.19 |
| `loop_8pipe_multi_device` | 372 | 2,000 | 0.11 | 30.87 | 41.53 | 24.10 | 17.91 |
| `LP_PERF_01_20mi_N2000` | 2,000 | 10,000 | 0.13 | 777.34 | 870.24 | 25.73 | 22.98 |

Key takeaways:
- **Junction DVCM overhead is ~1.1%** relative to `LegacyClamp` under default `VardyBrownIIR`.
- **Interior DVCM** adds ~35% overhead over junction-only DVCM on full-interior tracking (use sparse `interior_dvcm_chainages_ft` watchpoints on multi-mile mains for lower cost).
- **QuasiSteady** is slightly slower than `VardyBrownIIR` on Hazen–Williams pipes because `darcyFFromHazenWilliamsAtVelocity` evaluates `exp(-0.148 * log(|V|))` at each characteristic foot.
- **`LP-PERF-01` (20-mile capped grid, `N = 2000`, 60 s at `dt = 0.001 s`)** passes the Phase 4 performance budget gate (`pytest -m slow tests/test_long_pipeline_perf.py`).

---

## 6. Reproduction Commands

```bash
# Native C++ core tests (Debug and Release)
cmake -B build -DBUILD_TESTS=ON -DRTHYM_BUILD_PYTHON=OFF
cmake --build build --config Debug --target rthym_core_tests
ctest --test-dir build -C Debug --output-on-failure
cmake --build build --config Release --target rthym_core_tests
ctest --test-dir build -C Release --output-on-failure

# Full Python CI gates (100% package coverage, lint, type-check)
ruff check rthym_moc
mypy rthym_moc
pytest -q --cov=rthym_moc --cov-report=term-missing --cov-fail-under=100

# Slow performance & long-pipe literature gates
pytest -m slow -v

# Engine throughput profile
python scripts/profile_moc_engine.py --repeats 3
```
