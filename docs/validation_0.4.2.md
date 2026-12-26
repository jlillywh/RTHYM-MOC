# Validation table for 0.4.2

Measured with the 0.4.2 release build. "Allowed" is the limit in the test, not the result.

| Case | Compared with | Quantity | Error | Allowed | Test |
|---|---|---|---:|---:|---|
| Instant valve closure | Joukowsky | Highest head | 0.004% | 1% | `test_f12_textbook_benchmarks.py` |
| Instant valve closure | Joukowsky | Lowest head | 0.05% | 1% | same |
| Slow linear closure, 3 s | Allievi, exact | Highest head | 0.69% | 1% | same |
| Slow linear closure, 8 s | Allievi, approximate | Highest head | 0.50% | 2.5% | same |
| Surge tank swing | Closed form, no friction | Height | 0.76% | 2% | same |
| Surge tank swing | Closed form, no friction | Period | 0.05% | 2% | same |
| Valve closure curve, power 1.5 | Wylie and Streeter | Highest head | 0.005% | 1% | `test_f9_valve_curves.py` |
| Turbine after load rejection | Rated torque over inertia | First speed rise | within limit | 3% | `test_turbine_inertia.py` |

Other independent checks that pass: the Bergant and Simpson laboratory peaks, EPANET steady states through wntr, the vapor cavity mass balance and collapse, surge device laws, and steady friction decay. [validation.md](validation.md) lists them.

## Test run

| Set | Result |
|---|---|
| Default (`pytest -q`) | 587 passed, 2 skipped |
| Slow and WASM (`-m "slow or wasm_runtime"`) | 3 passed, 2 failed |

- **Skipped:** two comparisons whose reference traces are not in the repository (Bergant Adelaide digitized trace, TSNet standpipe trace).
- **Failed:** two checks of the Vitkovsky friction model against a trace stored in June 2026 (`test_transient_friction_literature.py`). The late surge is 11.3 ft against 13.2 ft stored. The stored trace predates the sign correction in #151. The physical checks in the same tests, more damping than steady friction, pass. The default model, `VardyBrownIIR`, is not affected.
