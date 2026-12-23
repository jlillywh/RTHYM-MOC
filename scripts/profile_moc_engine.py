"""Repeatable performance profiling harness for RTHYM-MOC (Milestone 5 / Item 14).

Benchmarks setup (initGrid), step-by-step core integration (stepMOC), and full
batch run() throughput (segment-steps/sec) across:
  - Friction models: Steady, QuasiSteady, VardyBrownIIR, Vitkovsky
  - Cavitation modes: LegacyClamp, DVCM, Interior DVCM
  - Optional features: interpolation_mode=True, viscoelastic Kelvin-Voigt wall
  - Scale profiles: small single-pipe, looped multi-device network, and 20-mile
    LP-PERF-01 long pipeline (N=2000 capped grid).

Usage:
    python scripts/profile_moc_engine.py [--repeats 3] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import rthym_moc as rm


@dataclass
class ProfileRow:
    case: str
    segments: int
    steps: int
    segment_steps: int
    init_ms: float
    step_loop_ms: float
    batch_run_ms: float
    mseg_steps_per_s_step: float
    mseg_steps_per_s_batch: float


def _make_node(node_id: str, node_type: str, **kwargs: object) -> rm.NodeInput:
    n = rm.NodeInput()
    n.id = node_id
    n.type = node_type
    for k, v in kwargs.items():
        setattr(n, k, v)
    return n


def _make_pipe(pipe_id: str, fn: str, tn: str, length: float, diameter: float, **kwargs: object) -> rm.PipeInput:
    p = rm.PipeInput()
    p.id = pipe_id
    p.from_node = fn
    p.to_node = tn
    p.length = length
    p.diameter = diameter
    for k, v in kwargs.items():
        setattr(p, k, v)
    return p


def _build_single_pipe(
    *,
    length_ft: float = 4000.0,
    max_segments: int = 0,
    friction_model: rm.TransientFrictionModel = rm.TransientFrictionModel.VardyBrownIIR,
    cavitation_model: rm.CavitationModel = rm.CavitationModel.LegacyClamp,
    enable_interior_dvcm: bool = False,
    interpolation_mode: bool = False,
    viscoelastic: bool = False,
) -> rm.MOCSolver:
    s = rm.MOCSolver()
    s.set_max_wave_speed_distortion(-1.0)
    s.set_friction_model(friction_model)
    s.set_cavitation_model(cavitation_model)
    s.set_enable_interior_dvcm(enable_interior_dvcm)
    s.set_interpolation_mode(interpolation_mode)
    if max_segments > 0:
        s.set_max_segments_per_pipe(max_segments)

    s.add_node(_make_node("R1", "PressureBoundary", elevation=0.0, head=220.0))
    s.add_node(_make_node("V1", "Valve", elevation=0.0, head=200.0, diameter=12.0, current_setting=100.0))
    p1 = _make_pipe("P1", "R1", "V1", length_ft, 12.0, roughness=120.0, flow_gpm=1200.0)
    if viscoelastic:
        p1.youngs_modulus = 207_400.0
        p1.wall_thickness = 0.8
        p1.add_creep_element(1.057e-10, 0.05)
        p1.add_creep_element(1.054e-10, 0.5)
        p1.add_creep_element(0.9051e-10, 1.5)
    s.add_pipe(p1)
    s.set_valve_schedule("V1", [(0.0, 100.0), (0.05, 0.0)])
    return s


def _build_multi_device_loop() -> rm.MOCSolver:
    s = rm.MOCSolver()
    s.set_max_wave_speed_distortion(-1.0)
    s.add_node(_make_node("R1", "PressureBoundary", elevation=0.0, head=60.0))
    s.add_node(_make_node("PMP", "Pump", elevation=0.0, head=210.0, design_head=150.0, design_flow=1200.0, inertia_wr2=40.0))
    s.add_node(_make_node("CV1", "CheckValve", elevation=0.0, head=210.0, diameter=12.0, check_valve_type=rm.CheckValveType.DualPlate))
    s.add_node(_make_node("HPT", "HydropneumaticTank", elevation=0.0, head=210.0, diameter=6.0, gas_volume=25.0, tank_volume=80.0))
    s.add_node(_make_node("J1", "Junction", elevation=20.0, head=195.0, demand=300.0))
    s.add_node(_make_node("AV1", "AirValve", elevation=60.0, head=185.0, diameter=4.0, air_release_diameter=0.25, air_polytropic_n=1.2))
    s.add_node(_make_node("J2", "Junction", elevation=10.0, head=180.0, demand=400.0))
    s.add_node(_make_node("R2", "PressureBoundary", elevation=0.0, head=175.0))

    for pid, a, b, L, q in [
        ("P_SUC", "R1", "PMP", 80.0, 1200.0),
        ("P_CV", "PMP", "CV1", 80.0, 1200.0),
        ("P_HPT", "CV1", "HPT", 80.0, 1200.0),
        ("P_M1", "HPT", "J1", 1200.0, 1200.0),
        ("P_L1", "J1", "AV1", 1600.0, 500.0),
        ("P_L2", "AV1", "J2", 1600.0, 500.0),
        ("P_L3", "J1", "J2", 2000.0, 400.0),
        ("P_OUT", "J2", "R2", 800.0, 500.0),
    ]:
        s.add_pipe(_make_pipe(pid, a, b, L, 12.0, roughness=120.0, flow_gpm=q))
    s.set_pump_schedule("PMP", [(0.0, 100.0), (0.10, 100.0), (0.20, 0.0)])
    return s


def _profile_case(
    name: str,
    builder,
    *,
    total_time: float,
    dt: float,
    repeats: int,
    enable_interior_dvcm: bool = False,
) -> ProfileRow:
    init_times: list[float] = []
    step_times: list[float] = []
    batch_times: list[float] = []
    n_steps = int(round(total_time / dt))
    total_segs = 0

    for _ in range(repeats):
        s_step = builder()
        s_step.set_dt(dt)
        t0 = time.perf_counter()
        s_step.initGrid()
        t1 = time.perf_counter()
        for _ in range(n_steps):
            s_step.stepMOC()
        t2 = time.perf_counter()
        init_times.append((t1 - t0) * 1e3)
        step_times.append((t2 - t1) * 1e3)

        s_batch = builder()
        t3 = time.perf_counter()
        res = s_batch.run(total_time=total_time, dt=dt, enable_interior_dvcm=enable_interior_dvcm)
        t4 = time.perf_counter()
        batch_times.append((t4 - t3) * 1e3)
        total_segs = sum(res["pipe_num_segments"].values())

    med_init = statistics.median(init_times)
    med_step = statistics.median(step_times)
    med_batch = statistics.median(batch_times)
    seg_steps = total_segs * n_steps
    return ProfileRow(
        case=name,
        segments=total_segs,
        steps=n_steps,
        segment_steps=seg_steps,
        init_ms=med_init,
        step_loop_ms=med_step,
        batch_run_ms=med_batch,
        mseg_steps_per_s_step=(seg_steps / (med_step * 1e-3)) / 1e6,
        mseg_steps_per_s_batch=(seg_steps / (med_batch * 1e-3)) / 1e6,
    )


def run_suite(repeats: int = 3) -> list[ProfileRow]:
    cases = [
        (
            "single_4000ft_Steady",
            lambda: _build_single_pipe(friction_model=rm.TransientFrictionModel.Steady),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_QuasiSteady",
            lambda: _build_single_pipe(friction_model=rm.TransientFrictionModel.QuasiSteady),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_VardyBrownIIR",
            lambda: _build_single_pipe(friction_model=rm.TransientFrictionModel.VardyBrownIIR),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_Vitkovsky",
            lambda: _build_single_pipe(friction_model=rm.TransientFrictionModel.Vitkovsky),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_DVCM",
            lambda: _build_single_pipe(cavitation_model=rm.CavitationModel.DVCM),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_InteriorDVCM",
            lambda: _build_single_pipe(cavitation_model=rm.CavitationModel.DVCM, enable_interior_dvcm=True),
            10.0,
            0.005,
            True,
        ),
        (
            "single_4000ft_InterpCr0.9",
            lambda: _build_single_pipe(interpolation_mode=True, max_segments=180),
            10.0,
            0.005,
            False,
        ),
        (
            "single_4000ft_Viscoelastic",
            lambda: _build_single_pipe(friction_model=rm.TransientFrictionModel.QuasiSteady, viscoelastic=True),
            10.0,
            0.005,
            False,
        ),
        (
            "loop_8pipe_multi_device",
            _build_multi_device_loop,
            10.0,
            0.005,
            False,
        ),
        (
            "LP_PERF_01_20mi_N2000",
            lambda: _build_single_pipe(length_ft=20.0 * 5280.0, max_segments=2000),
            10.0,
            0.001,
            False,
        ),
    ]
    rows: list[ProfileRow] = []
    for name, builder, t_end, dt, int_dvcm in cases:
        rows.append(
            _profile_case(
                name,
                builder,
                total_time=t_end,
                dt=dt,
                repeats=repeats,
                enable_interior_dvcm=int_dvcm,
            )
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Profile RTHYM-MOC solver throughput")
    parser.add_argument("--repeats", type=int, default=3, help="Number of timed repetitions per case")
    parser.add_argument("--json", type=Path, default=None, help="Optional JSON output path")
    args = parser.parse_args()

    rows = run_suite(repeats=args.repeats)
    print(f"RTHYM-MOC {rm.__version__} | {platform.system()} {platform.machine()} | Python {platform.python_version()}")
    print(
        f"{'Case':<28} {'Segs':>5} {'Steps':>6} {'Init(ms)':>9} {'Step(ms)':>9} {'Run(ms)':>9} {'Step Mss/s':>11} {'Run Mss/s':>10}"
    )
    print("-" * 96)
    for r in rows:
        print(
            f"{r.case:<28} {r.segments:>5d} {r.steps:>6d} {r.init_ms:>9.2f} {r.step_loop_ms:>9.2f} "
            f"{r.batch_run_ms:>9.2f} {r.mseg_steps_per_s_step:>11.2f} {r.mseg_steps_per_s_batch:>10.2f}"
        )

    if args.json is not None:
        args.json.write_text(
            json.dumps(
                {
                    "version": rm.__version__,
                    "platform": platform.platform(),
                    "python": platform.python_version(),
                    "repeats": args.repeats,
                    "rows": [asdict(r) for r in rows],
                },
                indent=2,
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
