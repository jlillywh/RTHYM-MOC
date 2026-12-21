# EPANET import fidelity (`load_inp`)

Roadmap item **4 — Industry-ready import fidelity**: what `rthym_moc.load_inp()` imports today, what is still manual, and how control times are interpreted.

## Supported on import

| EPANET input | R-THYM behavior |
|--------------|-----------------|
| `[JUNCTIONS]` base demand + optional pattern ID | Base demand stored; multiplier at pattern index 0 applied to initial `Junction.demand` |
| `[DEMANDS]` | Added to junction base demand; optional pattern ID |
| `[PATTERNS]` | Index 0 sets initial junction demand / reservoir head; 2+ points → `set_demand_schedule()` on junctions and `set_head_schedule()` on `[RESERVOIRS]` |
| `[TIMES]` `Pattern Timestep` & `Start ClockTime` | Decimal hours or `H:MM[:SS]` converted to seconds; `Start ClockTime` anchors `AT CLOCKTIME` and `SYSTEM CLOCKTIME` (default `12:00 AM`) |
| `[CONTROLS]` `LINK … [STATUS\|SETTING] OPEN\|CLOSED\|<num> AT TIME\|CLOCKTIME …` | → `set_pump_schedule("_PUMP_<id>")` or `set_valve_schedule("_VALVE_<id>")` (decimal hours, `H:MM[:SS]`, 12-h AM/PM, or 24-h clock time; pump speed multiplier converted to `%`) |
| `[CONTROLS]` `LINK … [STATUS\|SETTING] OPEN\|CLOSED\|<num> IF NODE <nid> ABOVE\|BELOW <val>` | → `add_control_rule()` (`ControlType.Threshold`, or paired `BELOW`+`ABOVE` hysteresis → `ControlType.Deadband`) |
| `[RULES]` single-clause `IF NODE\|TANK\|JUNCTION … LEVEL\|PRESSURE\|HEAD ABOVE\|BELOW …`, `SYSTEM TIME\|CLOCKTIME IS\|=\|ABOVE\|>= …`, two-clause `SYSTEM TIME\|CLOCKTIME` `AND` time windows (`>= t1 AND < t2`), multi-action `THEN … AND …`, binary `ELSE`, and `PRIORITY` | → `add_control_rule()` (`ControlType.Threshold` / paired `ControlType.Deadband`, highest `PRIORITY` wins) or deterministic time-schedule events; unsupported multi-condition node `AND`/`OR` premises or non-zero `THEN`+`ELSE` pairs emit `UserWarning` |
| `[STATUS]` | Pipe/pump/valve open, closed, CV |
| wntr steady solve (`use_wntr=True`) | Initial link flows and node heads |
| Inline pump/valve heads | Prefer wntr head on generated node, else upstream, else downstream junction |

## Not imported (use explicit API or `[RTHYM]`)

| EPANET input | Workaround |
|--------------|------------|
| Multi-condition node `[RULES]` premises (`AND`/`OR`) or non-zero `THEN`+`ELSE` pairs on the same link | `MOCSolver.add_control_rule()` (Threshold, Deadband, PID, PCV) |
| Non-`LINK` `[CONTROLS]` objects | Build schedules in Python or JS |
| `[PATTERNS]` on tanks | Not mapped |
| FCV / GPV valves | Treated as open TCV with warning |

## Control time units

EPANET `AT TIME` and `Pattern Timestep` accept **decimal hours** or **`H:MM[:SS]`** (converted to seconds for `run(total_time=…, dt=…)`):

```
t_seconds = time_hours * 3600    # e.g. AT TIME 0.02 -> 72 s, AT TIME 0:00:30 -> 30 s
```

`AT CLOCKTIME` and `SYSTEM CLOCKTIME` accept 12-hour (`6:30 AM`, `11:00 PM`) or 24-hour (`14:30:00`) clock times and convert to elapsed simulation seconds modulo 24 hours relative to `[TIMES] Start ClockTime`.

## Acceptance benchmarks

| Test module | What it checks |
|-------------|----------------|
| `tests/test_inp_import_fidelity.py` | Patterns, demands, simple LINK controls |
| `tests/test_complex_topology_from_inp.py` | Pre-trip heads/flows vs wntr (±0.5 ft / ±0.5 GPM) |

## Fewer manual fixes checklist

After import, you should still verify:

1. **Transient duration** covers last control / pattern step.
2. **Stub length** (`stub_length_ft`) for fast valve closures (see README).
3. **PRV/PSV/PBV** setpoints are control heads, not user IC overrides.
4. **Pump trip** events not in INP → add `set_pump_schedule` or rules.
