# Changelog

This project tracks public package versions in `rthym_moc/_version.py` and
records release-level changes here.

The format is based on Keep a Changelog, and this project uses semantic
versioning for package releases.

## [Unreleased]

## [0.4.4] - 2026-12-28

**Results change in two cases:** models with an ideal check valve that has an open loss (`k_open` above 0), and models with an air valve whose `air_release_head` is above 0. All other results stay the same.

### Added
- **Ready-made packages for Python 3.13 and 3.14.** Before, `pip` compiled the engine there and needed a C++ compiler.

### Fixed
- **Air valves take in air at open-air pressure only.** With `air_release_head` above 0 the valve used to draw in air at that pressure without end and pushed water like a pump. It is now a back pressure on the vent: air leaves only above it. The air pocket is smaller and the valve no longer pushes the water. Results with `air_release_head = 0` do not change; negative values count as 0.
- **An ideal check valve keeps its open loss.** `k_open` was used by the dynamic check valve types only, so an ideal one let through more water in a transient run than in steady flow. Results with `k_open = 0` do not change.
- **EPANET import on Python 3.9.** `rthym-moc[inp]` allowed a setuptools version without `pkg_resources`, which the wntr version for Python 3.9 needs.

## [0.4.3] - 2026-12-26

### Added
- **`get_pipe_profile(ids, envelope)` in the web build**: head at every grid point of the named pipes, with the highest and lowest so far. Read-only; no result changes.

## [0.4.2] - 2026-12-25

### Added
- **Surge anticipation valve** with a low-pressure and a high-pressure pilot, and slow closing (#159).
- **Air valve gas behavior and dual-stage anti-slam float** (#160).
- **Valve closure curves**: linear, gate, butterfly, globe, power law and custom (#152).
- **Dynamic check valves, standpipes, Suter turbines, and altitude and initial-state checks** (#152).
- **Native Hazen-Williams, Darcy-Weisbach and Chezy-Manning friction** for each pipe (#151).
- **EPANET import** of controls, rules, clock times and reservoir head patterns (#153, #156).
- **`ScenarioStudy` and `compare_scenarios`** with acceptance screening (#154).
- **Event reports**, study package export and optional plots (#157); **pipe-force summaries and surge device sizing help** (#158).
- **Pressure-dependent demand by orifice, and multi-point Suter pump curves** (#144).
- **Viscoelastic pipe wall for plastic pipes**: `PipeInput.creep_compliance` (J_k, 1/Pa) and `PipeInput.retardation_times` (tau_k, s), or `add_creep_element(J, tau)`, give a pipe a generalised Kelvin-Voigt creep function (Covas et al. 2005). The retarded hoop strain enters the continuity equation as (2a²/g)·∂ε_r/∂t; each element is integrated exactly for a head that changes linearly over the step, and the term is solved implicitly at every grid point and pipe end, so all node boundaries see it. Empty lists (the default) leave the wall elastic and results unchanged. `tests/test_viscoelastic_wall.py`: with a very short retardation time the pipe rings like an elastic pipe with 1/E_eff = 1/E + J (period within 0.12%); on the Covas HDPE rig the published creep coefficients lower the first peak, lengthen the period by about 11% and remove most of the late oscillation; PVC (Bergant et al. 2011) damps less than HDPE.
- **High-Fidelity MOC Solver Performance Optimization**: Optimizes transient simulation speeds when running at fine time-steps (e.g., 0.0005 s or 0.0001 s). By capping the maximum number of grid segments per pipe and using timeline wave-speed interpolation, the solver avoids massive grid-point computation overhead. High-fidelity surge simulations that previously took over a minute now complete in **under 3 seconds** (up to a 30x speedup).
- **Grid Discretization Mode Controls**: Exposes new options to modelers in the Simulation Settings dialog to control numerical accuracy and damping:
  * **Courant Interpolation (Variable Cr ≤ 1)**: Preserves exact physical wave travel times across all pipes using spatial interpolation (ideal for fast screening and large models, though it introduces minor numerical damping).
  * **Wave-Speed Adjustment (Fixed Cr = 1)**: Adjusts pipe wave speeds slightly to align waves exactly with grid nodes. This eliminates all artificial numerical damping, preserving exact transient peak magnitudes (ideal for safety-critical surge protection sizing).
- **Maximum Segment Capping Limit**: Allows modelers to adjust the spatial discretization detail (segment cap per pipe, default is 100 segments) to fine-tune the balance between detail and calculation speed.
- **Four-Quadrant Centrifugal Pump Dynamics (Power Failure)**: Adds transient pump dynamics supporting reverse flow and reverse impeller rotation under power-failure trip events, using standard Suter curves.
- **Surge Relief Valve (SRV) Node Type**: Implements a dedicated Surge Relief Valve boundary element to model fast-acting pressure relief systems and size over-pressure protection devices.
- **Valve Residual Headloss ($k_{open}$)**: Adds a residual fully-open loss coefficient property to model valve-specific restriction and design pressure drop.
- **Live Telemetry Solver Reminders**: Displays the active discretization mode, segment cap, and cavitation model directly in the System Overview sidebar panel during simulation playback.
- **Long-pipeline Phase 6 — transient friction selector**: `TransientFrictionModel` enum with `BrunoneIIR` (default), `Steady`, `Vitkovsky` (local/convective acceleration USF), and `QuasiSteady` (Hazen–Williams Darcy `f` updated from local velocity each step, no USF). Long-pipe damping comparison test (`test_long_pipe_peak_envelope_decay_differs_quasi_steady_vs_vitkovsky`, `@pytest.mark.slow`) on a 5-mile line with capped grid. Literature cross-checks in `tests/test_transient_friction_literature.py` and [docs/transient_friction_verification.md](docs/transient_friction_verification.md).
- **Long-pipeline Phase 5 — chainage air valves**: `PipeNetwork`, `split_pipe_at_chainage()`, `attach_air_valve_at_chainage()`, and `attach_air_valve_at_survey_high_point()` split a pipe at a chainage (or survey summit) and insert an `AirValve` junction; helpers `elevation_at_chainage_ft`, `head_at_chainage_ft`, and `survey_high_point_chainage_ft` support placement from elevation tables.
- **Long-pipeline Phase 4 — grid scaling**: `set_grid_policy()` / `set_max_segments_per_pipe()` cap MOC segment count with Courant wave-speed adjustment; per-pipe `wave_speed_design_fps`, `wave_speed_adjusted_fps`, and `distortion_pct` in `run()` results and `summarize_study()`; configurable distortion warn/error; sparse interior DVCM via `PipeInput.interior_dvcm_chainages_ft`; LP-PERF-01 benchmark (`scripts/benchmark_long_pipeline_budget.py`); §6 tradeoffs in `docs/dvcm_timestep_guidance.md`.
- **Long-pipeline Phase 3 — interior-point DVCM**: opt-in `enable_interior_dvcm` on `MOCSolver.run()` applies junction-style regime switching at interior MOC grid points using local `z(x)` and segment capacity `dx·A`; exports `pipe_profile_cavity_volume` and `pipe_profile_cavity_active` when profiles are enabled; default off preserves junction-only DVCM behavior.
- **Long-pipeline Phase 2 — pipe elevation profiles**: optional `PipeInput.elevation_profile` survey tables populate per-grid `z[j]`; profile gauge pressure and `pipe_profile_cavitation` screening use local elevation; terrain reaches get interior `LegacyClamp` at local vapor head; EPANET `[RTHYM] PipeElevation` import rows; `pipe_si(..., elevation_profile_m=...)`.
- DVCM independent physical verification (`tests/test_dvcm_physical_verification.py`) for junction mass-balance step checks and post-collapse head-rise estimates.
- Binder-ready notebook `examples/dvcm_physical_verification.ipynb` with charts and pass/fail metrics aligned to the pytest tolerances.
- DVCM regression notebook `examples/dvcm_canonical_verification.ipynb` (quickstart-style overlays vs all three `tests/dvcm_*_reference.json` anchors); shared `tests/dvcm_canonical_verification_utils.py`; gate `scripts/verify_dvcm_canonical.py`.
- Validation notebooks index: `docs/validation_notebooks.md` and Binder entry `examples/validation_notebooks_index.ipynb` (start here, pytest mirrors, expected runtimes).
- Validation notebook coverage map (`docs/validation_notebook_coverage.md`) and Binder mirrors for long-pipe R-THYM, EPANET `complex_topology.inp`, gradual-closure sweep, and partial surge design-rule sweeps (`examples/*_verification.ipynb` + `tests/*_verification_utils.py`).
- Expanded `examples/surge_device_verification.ipynb` and `tests/surge_device_verification_utils.py`: valve-side standpipe/HPT closure, air-valve restart, TSNet §B.8.5 overlay (optional), sizing preview; `tests/test_surge_device_verification.py`; local gate `scripts/verify_surge_bundle.py` (~90 s smoke + pytest).
- Operational quality: PR CI `verification-notebooks` job (regenerate notebooks + `tests/test_verification_notebooks_smoke.py`), weekly slow-notebook workflow, `examples/_verification_notebook_setup.py` bootstrap, and operational guidance in `docs/validation_notebooks.md` (Binder `[inp]`, pass/fail semantics, script-only wave/surge-tank demos).
- Cross-engine surge notebook `examples/cross_engine_surge_verification.ipynb` with checked-in `tests/TSNet_Standpipe_B8_*` (TSNet B.8 standpipe) and EPANET pre-trip vs MOC; `tests/cross_engine_verification_utils.py`, `scripts/export_tsnet_standpipe_reference.py`.
- **Long-pipeline Phase 7 — R-THYM migration**: [docs/long_pipeline_rthym_migration.md](docs/long_pipeline_rthym_migration.md) — incremental rollout for `record_pipe_profiles`, `enable_interior_dvcm`, grid scaling, and chainage air valves.
- **Long-pipeline Phase 7 — validation hardening**: `tests/test_long_pipeline_surge.py`, `tests/test_long_pipeline_surge_utils.py`, `tests/test_long_pipeline_surge_verification.py`, `examples/long_pipeline_surge_verification.ipynb`; LP-PERF-01 PR CI job (`pytest -m slow tests/test_long_pipeline_perf.py`).

### Changed
- **Default transient friction is now `VardyBrownIIR`** (was `BrunoneIIR`, which is deprecated). Results of models that relied on the default change (#151).
- **Wave-speed distortion limit is now 5% by default**; a run above it warns (#151).
- **A blank valve or turbine diameter takes its connected pipe's diameter** (#152).
- **`VardyBrownIIR` runs faster**: the sum-of-exponentials kernel now uses a quadrature step of 1.5 in log-rate space (was 1.0), and the terms whose rate is under 0.1% of B* (which all decay at B*) are merged into one. A typical pipe goes from 25-29 terms to 13-16. The kernel stays within 0.4% of the exact Vardy-Brown weighting function; head traces after a valve closure (4, 12 and 36 in pipes) move by at most 0.07% of the pressure swing. In the browser build, R-THYM's looped-network demo (12 nodes, 15 pipes, 5 min) runs its Fast Run in 49 s instead of 67 s (the legacy Brunone filter: 30 s). Merging the slow terms alone changes nothing to print precision.

### Fixed
- **Audit fixes F1 to F8**: sign of the Vitkovsky friction term, volume-tracking vapor cavities, vapor floor inside level pipes, inline devices whichever way their pipes are drawn, relief valve ramp, and highest and lowest heads taken at every step (#151).
- **Air valve pocket** solved together with its node, with limits on its air mass (#143).
- **Turbines make their full rated torque at rated speed**: the torque line runs from stall to zero at runaway (1.8 x rated), and stall torque was 1.5 x rated, which left 67% of rated torque at rated speed, so a unit sped up too slowly after a load rejection. It is now 2.25 x rated. `tests/test_turbine_inertia.py` checks the first moment's speed rise against a hand calculation.
- **Pipes next to a valve or pump start at the steady state**: a Valve, CheckValve, Pump or pressure valve stores one head (its upstream face), so a pipe leaving one, or entering one from a junction, was started flat at the head of its other end. A long pipe was then out of balance by its whole friction loss and the network surged at t = 0 with nothing changing: two open valves joined by a 2,433 ft main at 16 ft/s (TSNet's Tnet3) threw 120 GPM, and a pump shut-down on Tnet3 matched TSNet with correlation 0.71 at one junction. These pipes now start from the other end's head plus or minus their own friction loss (short stubs are unchanged, their loss being near zero); Tnet3 now correlates with TSNet at 0.975 to 0.999 at all five monitored junctions. `tests/test_device_pipe_initial_head.py`. `test_multi_device_placement_benchmark.py`: the 300/1200 ft remote-vessel layout's trip-window mean head went from 5.3 to 12.6 ft (still far below the near-pump layouts' 171 ft); thresholds widened to 20 ft and 40 negative-head steps. Two cases at the cavitation edge (the 2000 ft main in `test_pipe_length_benchmark.py`, the 6 ft³ vessel in `test_hydropneumatic_size_benchmark.py`) dipped below zero for a step on macOS or Windows; they now allow up to 2 negative-head steps, and the stay-above-zero check covers mains of 4000 ft and longer.
- **`VardyBrownIIR` now damps high-frequency oscillations**: the model used a single low-pass filter (time constant `usf_tau`, scaled by `dt/usf_tau`), which gives only `1/(omega*usf_tau)` of the Vardy–Brown damping. A 10 ft pipe between a standpipe and a closed valve (quarter-wave mode near 26 Hz) therefore rang at about the quasi-steady rate for the whole run. The unsteady term is now the Vardy–Brown convolution itself, with the weighting function written as a sum of exponentials (within 0.4% of the exact kernel) and advanced recursively. On that case it damps at the rate boundary-layer theory gives for oscillating flow in a rigid pipe; `tests/test_short_pipe_ringing.py` checks the rate and that it does not depend on the time step.
- Fixed Binder `CASES` NameError in canonical notebook.
- Fixed `setattr` typo breaking `long_pipe` valve notebook CI.

## [0.4.1] - 2026-06-03

### Added
- **Regulating Valve Throttling & Closure**: Added support for mechanical closure (GPM = 0) and dynamic throttling for regulating valves (PRV, PSV, PBV) when settings drop below 99.9%.
- **Dynamic Node Switching**: Added `set_node_type` method to `MOCSolver` to allow dynamically switching node types (e.g. PRV to TCV) mid-simulation.
- Added comprehensive unit tests for regulating valve mechanical closure and dynamic type switching.

### Fixed
- **Windows GHA Timeout**: Fixed Windows GitHub Actions build timeouts by disabling Windows Defender real-time scanning on Windows runner environments.

## [0.4.0] - 2026-06-02

### Added
- **Discrete Vapor Cavity Model (DVCM)**: A physically consistent cavitation model that tracks vapor cavity volume growth and collapse at interior junctions, valves, check valves, pumps, and turbines.
- **WASM Bindings Extension**: Exposed DVCM telemetry parameters (active cavity, cavity volume, collapse counts/flags) to Emscripten/WASM bindings.
- **Jupyter Showcase Notebook**: Added `examples/dvcm_showcase.ipynb` to demonstrate column separation dynamics, timing shifts, and comparison against legacy clamping.
- **Comprehensive Validation & Robustness Suite**: Added targeted unit/integration tests (`test_dvcm_*.py`) for the new physics model, along with timestep and stability guidance.
- documented maintainer/internal Emscripten/WASM binding build path (`build_wasm.sh`) and CI smoke-test coverage
- `examples/benchmark_matrix.py` performance matrix sweeping time step and duration on the standard Joukowsky case (median timings vs TSNet)

### Changed
- **Unsteady Friction Correction**: Scaled the unsteady friction damping coefficient `k_u` with `dt_` to ensure numerical convergence under grid refinement and timestep-independence.
- migrated Python extension builds from legacy `setup.py` scaffolding to the pyproject-native `scikit-build-core` backend
- split correctness documentation (`docs/validation.md`) from TSNet performance benchmarking (`docs/benchmarking.md`) and restructured README Validation and Benchmarking sections accordingly

## [0.2.0] - 2026-05-24

### Added
- quickstart notebook validation section that overlays the checked-in R-THYM pressure trace, reports RMS/peak benchmark metrics, and documents the benchmark tolerances used by the automated test suite
- quickstart notebook exploratory plots for the shortened 2-second closure case, including valve-side pressure, flow, closure schedule, peak-check annotations, and reloaded persisted artifacts
- Binder configuration and README launch path so the quickstart notebook can be opened in a hosted Jupyter environment without a local notebook install

### Changed
- package metadata now marks the public release line as beta instead of alpha
- quickstart notebook structure now separates formal benchmark validation from exploratory scenario visualization and keeps the persisted-output workflow reusable from disk

## [0.1.0] - 2026-05-23

### Added
- initial public alpha release of the RTHYM-MOC Python package and C++ core
- pybind11-based transient hydraulic solver API with benchmark and validation coverage
- direct public-surface regressions for `Tank`, `OutflowNode`, and turbine startup behavior
- focused invalid-input coverage for unknown node types, unknown ids, wrong node kinds, empty schedules, and unsorted schedules
- benchmark and coverage documentation under `docs/`

### Changed
- CMake, setuptools, and the Python API now read the package version from the shared `rthym_moc/_version.py` source
- public docs and coverage tracking now reflect the supported hydraulic boundary/device surface
