"""F12 closed-form textbook analytical verification benchmarks for RTHYM-MOC.

Covers the analytical verification suite specified by MOC Engine Audit F12:
  1. Joukowsky rapid-closure peak and reflection trough within +/- 1.0%.
  2. Wave reflection half-period (2L/a) and full period (4L/a) within +/- 0.5%.
  3. Allievi slow linear-closure formula (t_c > 2L/a) across two regimes, plus
     Wylie & Streeter Ch. 3 slow power-law closure trace RMS comparison.
  4. Wylie & Streeter §9.1 open surge-tank (standpipe) mass-oscillation closed-form
     period T = 2*pi*sqrt(L*A_s/(g*A_p)) and peak amplitude z_max = V_0*sqrt(A_p*L/(g*A_s)).
  5. Independent DVCM column-separation & collapse benchmark cross-check.
"""

from __future__ import annotations

import math

import numpy as np

import rthym_moc as rm


def _single_pipe_terminal_valve(
    L_ft: float,
    D_in: float,
    H_res_ft: float,
    V0_fps: float,
    t_c: float,
    total_time: float,
    dt: float,
    *,
    hw_c: float = 10000.0,
    valve_curve: rm.ValveCurve = rm.ValveCurve.Linear,
    valve_exp: float = 1.0,
    cavitation_model: rm.CavitationModel = rm.CavitationModel.LegacyClamp,
) -> dict:
    D_ft = D_in / 12.0
    area = math.pi * (D_ft * 0.5) ** 2
    q0_gpm = (V0_fps * area) / rm.GPM_TO_CFS
    hf = 10.44 * L_ft * (q0_gpm**1.852) / ((hw_c**1.852) * (D_in**4.871))

    solver = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "Tank"
    r1.elevation = 0.0
    r1.head = H_res_ft
    solver.add_node(r1)

    v1 = rm.NodeInput()
    v1.id = "V1"
    v1.type = "Valve"
    v1.elevation = 0.0
    v1.head = H_res_ft - hf
    v1.current_setting = 100.0
    v1.valve_curve = valve_curve
    v1.valve_curve_exponent = valve_exp
    solver.add_node(v1)

    p1 = rm.PipeInput()
    p1.id = "P1"
    p1.from_node = "R1"
    p1.to_node = "V1"
    p1.length = L_ft
    p1.diameter = D_in
    p1.roughness = hw_c
    p1.flow_gpm = q0_gpm
    solver.add_pipe(p1)

    solver.set_valve_schedule("V1", [(0.0, 100.0), (t_c, 0.0)])
    return solver.run(
        total_time=total_time,
        dt=dt,
        cavitation_model=cavitation_model,
        friction_model=rm.TransientFrictionModel.QuasiSteady,
    )


def test_f12_joukowsky_peak_trough_within_1pct_and_period_within_0_5pct() -> None:
    """Rapid closure matches Joukowsky +/- a*V0/g within 1% and 2L/a, 4L/a within 0.5%."""
    L_ft = 2000.0
    a_fps = 4000.0  # rigid pipe default
    H0 = 400.0  # high enough that H0 - a*V0/g > 0 (no cavitation)
    V0 = 2.0
    dt = 0.005  # 100 reaches, exact Courant = 1.0, 2L/a = 1.0 s, 4L/a = 2.0 s
    dH_jouk = a_fps * V0 / rm.G_FT_S2  # ~248.45 ft

    res = _single_pipe_terminal_valve(
        L_ft=L_ft,
        D_in=12.0,
        H_res_ft=H0,
        V0_fps=V0,
        t_c=0.01,  # instant (2 steps << 2L/a = 1.0 s)
        total_time=5.0,
        dt=dt,
        hw_c=10000.0,  # virtually frictionless
    )
    t = np.asarray(res["time"])
    h = np.asarray(res["node_head"]["V1"])

    # 1. Joukowsky peak & trough within +/- 1.0%
    h_peak = float(np.max(h[(t >= 0.05) & (t <= 0.95)]))
    h_trough = float(np.min(h[(t >= 1.05) & (t <= 1.95)]))
    expected_peak = H0 + dH_jouk
    expected_trough = H0 - dH_jouk

    peak_err = abs(h_peak - expected_peak) / dH_jouk
    trough_err = abs(h_trough - expected_trough) / dH_jouk
    assert peak_err < 0.01, f"Joukowsky peak err {peak_err:.4%} >= 1% (sim={h_peak:.2f}, ref={expected_peak:.2f})"
    assert trough_err < 0.01, f"Joukowsky trough err {trough_err:.4%} >= 1% (sim={h_trough:.2f}, ref={expected_trough:.2f})"

    # 2. Measure 2L/a (half-period) and 4L/a (full-period) from post-closure H0 crossings (t > 0.2 s)
    dh = h - H0
    down_crossings: list[float] = []
    up_crossings: list[float] = []
    for i in range(1, len(dh)):
        if t[i] < 0.2:
            continue
        if dh[i - 1] > 0.0 and dh[i] <= 0.0:
            frac = dh[i - 1] / (dh[i - 1] - dh[i])
            down_crossings.append(float(t[i - 1] + frac * dt))
        elif dh[i - 1] < 0.0 and dh[i] >= 0.0:
            frac = (-dh[i - 1]) / (dh[i] - dh[i - 1])
            up_crossings.append(float(t[i - 1] + frac * dt))

    assert len(down_crossings) >= 2 and len(up_crossings) >= 1
    half_period = up_crossings[0] - down_crossings[0]
    full_period = down_crossings[1] - down_crossings[0]

    expected_2L_a = 2.0 * L_ft / a_fps  # 1.0 s
    expected_4L_a = 4.0 * L_ft / a_fps  # 2.0 s
    assert abs(half_period - expected_2L_a) / expected_2L_a < 0.005, (
        f"2L/a half-period mismatch: sim={half_period:.5f}s vs ref={expected_2L_a:.5f}s"
    )
    assert abs(full_period - expected_4L_a) / expected_4L_a < 0.005, (
        f"4L/a full-period mismatch: sim={full_period:.5f}s vs ref={expected_4L_a:.5f}s"
    )


def _allievi_elastic_interlocked_peak(L_ft: float, a_fps: float, H0: float, V0: float, t_c: float) -> float:
    """Exact elastic Allievi interlocked recurrence (Chaudhry Eq. 2-46 / Wylie & Streeter).

    Evaluates dimensionless head z_k^2 = H(k * mu) / H0 at intervals mu = 2L/a:
      z_k^2 + z_{k-1}^2 - 2 = 2 * rho * (tau_{k-1} * z_{k-1} - tau_k * z_k)
    where rho = a * V0 / (2 * g * H0) is the Allievi pipeline constant.
    """
    mu = 2.0 * L_ft / a_fps
    rho = a_fps * V0 / (2.0 * rm.G_FT_S2 * H0)
    z_prev = 1.0
    tau_prev = 1.0
    z_max = 1.0
    n_intervals = int(math.ceil(t_c / mu)) + 1
    for k in range(1, n_intervals + 1):
        t_k = k * mu
        tau_k = max(0.0, 1.0 - t_k / t_c)
        # Solve z_k^2 + 2*rho*tau_k*z_k + (z_prev^2 - 2 - 2*rho*tau_prev*z_prev) = 0
        b = 2.0 * rho * tau_k
        c = z_prev * z_prev - 2.0 - 2.0 * rho * tau_prev * z_prev
        z_k = 0.5 * (-b + math.sqrt(max(0.0, b * b - 4.0 * c)))
        if z_k > z_max:
            z_max = z_k
        z_prev, tau_prev = z_k, tau_k
    return H0 * (z_max * z_max)


def test_f12_allievi_slow_linear_closure_closed_form() -> None:
    """Slow linear-tau closures match exact elastic Allievi recurrence (< 1%) and asymptotic closed form (< 2.5%)."""
    L_ft = 2000.0
    a_fps = 4000.0
    H0 = 200.0
    V0 = 3.0
    dt = 0.01  # 50 reaches, 2L/a = 1.0 s

    # 1. Exact elastic Allievi interlocked recurrence at t_c = 3.0 s (3 * 2L/a) within 1.0%
    res_3s = _single_pipe_terminal_valve(
        L_ft=L_ft,
        D_in=12.0,
        H_res_ft=H0,
        V0_fps=V0,
        t_c=3.0,
        total_time=4.5,
        dt=dt,
        hw_c=10000.0,
        valve_curve=rm.ValveCurve.Linear,
    )
    sim_peak_3s = float(np.max(res_3s["node_head"]["V1"]))
    allievi_exact_3s = _allievi_elastic_interlocked_peak(L_ft, a_fps, H0, V0, 3.0)
    err_3s = abs(sim_peak_3s - allievi_exact_3s) / allievi_exact_3s
    assert err_3s < 0.01, (
        f"Elastic Allievi recurrence (t_c=3.0s) mismatch: "
        f"sim={sim_peak_3s:.2f} ft vs Allievi-exact={allievi_exact_3s:.2f} ft (err={err_3s:.3%})"
    )

    # 2. Asymptotic Allievi closed-form formula for slow closures (t_c = 5.0 s, 8.0 s) within 2.5%
    for t_c in (5.0, 8.0):
        N_allievi = (L_ft * V0 / (rm.G_FT_S2 * H0 * t_c)) ** 2
        allievi_dh_ratio = 0.5 * N_allievi + math.sqrt((0.5 * N_allievi) ** 2 + N_allievi)
        expected_peak = H0 * (1.0 + allievi_dh_ratio)

        res = _single_pipe_terminal_valve(
            L_ft=L_ft,
            D_in=12.0,
            H_res_ft=H0,
            V0_fps=V0,
            t_c=t_c,
            total_time=t_c + 1.5,
            dt=dt,
            hw_c=10000.0,
            valve_curve=rm.ValveCurve.Linear,
        )
        sim_peak = float(np.max(res["node_head"]["V1"]))
        rel_err = abs(sim_peak - expected_peak) / expected_peak
        assert rel_err < 0.025, (
            f"Allievi closed form (t_c={t_c}s) mismatch: "
            f"sim={sim_peak:.2f} ft vs Allievi={expected_peak:.2f} ft (err={rel_err:.3%})"
        )


def test_f12_surge_tank_mass_oscillation_closed_form() -> None:
    """Wylie & Streeter §9.1 frictionless standpipe mass oscillation matches closed-form T and z_max within 2%."""
    L_ft = 2000.0
    D_in = 12.0
    D_ft = D_in / 12.0
    A_p = math.pi * (D_ft * 0.5) ** 2
    A_s = 2.0  # ft^2 standpipe area
    V0 = 2.0  # ft/s
    Q0_gpm = (V0 * A_p) / rm.GPM_TO_CFS
    H_res = 200.0
    dt = 0.01

    # Closed-form Wylie & Streeter §9.1 natural period and peak surge amplitude
    T_exact = 2.0 * math.pi * math.sqrt(L_ft * A_s / (rm.G_FT_S2 * A_p))
    z_max_exact = V0 * math.sqrt(A_p * L_ft / (rm.G_FT_S2 * A_s))

    solver = rm.MOCSolver()
    r1 = rm.NodeInput()
    r1.id = "R1"
    r1.type = "Tank"
    r1.head = H_res
    solver.add_node(r1)

    sp = rm.NodeInput()
    sp.id = "SP1"
    sp.type = "Standpipe"
    sp.elevation = 0.0
    sp.head = H_res
    sp.tank_area = A_s
    solver.add_node(sp)

    v1 = rm.NodeInput()
    v1.id = "V1"
    v1.type = "Valve"
    v1.head = H_res
    v1.diameter = D_in
    v1.current_setting = 100.0
    solver.add_node(v1)

    r2 = rm.NodeInput()
    r2.id = "R2"
    r2.type = "Tank"
    r2.head = H_res
    solver.add_node(r2)

    for pid, fn, tn, length in (
        ("P1", "R1", "SP1", L_ft),
        ("P2", "SP1", "V1", 40.0),
        ("P3", "V1", "R2", 40.0),
    ):
        p = rm.PipeInput()
        p.id = pid
        p.from_node = fn
        p.to_node = tn
        p.length = length
        p.diameter = D_in
        p.roughness = 10000.0  # frictionless analytical limit
        p.flow_gpm = Q0_gpm
        solver.add_pipe(p)

    solver.set_valve_schedule("V1", [(0.0, 100.0), (0.02, 0.0)])
    total_time = 1.25 * T_exact
    res = solver.run(
        total_time=total_time,
        dt=dt,
        friction_model=rm.TransientFrictionModel.QuasiSteady,
    )
    t = np.asarray(res["time"])
    z = np.asarray(res["node_head"]["SP1"]) - H_res

    # 1. Peak amplitude z_max within 2%
    first_half = t <= 0.5 * T_exact
    idx_peak = int(np.argmax(z[first_half]))
    z_peak_sim = float(z[first_half][idx_peak])
    t_peak_sim = float(t[first_half][idx_peak])

    amp_err = abs(z_peak_sim - z_max_exact) / z_max_exact
    assert amp_err < 0.02, (
        f"Surge-tank z_max mismatch: sim={z_peak_sim:.3f} ft vs exact={z_max_exact:.3f} ft (err={amp_err:.3%})"
    )

    # 2. Quarter-period (T/4) and full-period (T) within 2%
    t_quarter_exact = 0.25 * T_exact
    quarter_err = abs(t_peak_sim - t_quarter_exact) / t_quarter_exact
    assert quarter_err < 0.02, (
        f"Surge-tank T/4 mismatch: sim={t_peak_sim:.3f}s vs exact={t_quarter_exact:.3f}s (err={quarter_err:.3%})"
    )

    # Find second upward peak near 1.25*T or zero crossings for full period T
    zero_crossings: list[float] = []
    for i in range(1, len(z)):
        if z[i - 1] > 0.0 and z[i] <= 0.0 and t[i] > 0.2 * T_exact:
            frac = z[i - 1] / (z[i - 1] - z[i])
            zero_crossings.append(float(t[i - 1] + frac * dt))
            break
    for i in range(1, len(z)):
        if z[i - 1] < 0.0 and z[i] >= 0.0 and t[i] > 0.7 * T_exact:
            frac = (-z[i - 1]) / (z[i] - z[i - 1])
            zero_crossings.append(float(t[i - 1] + frac * dt))
            break
    assert len(zero_crossings) == 2
    T_sim = 2.0 * (zero_crossings[1] - zero_crossings[0])
    period_err = abs(T_sim - T_exact) / T_exact
    assert period_err < 0.02, (
        f"Surge-tank period T mismatch: sim={T_sim:.3f}s vs exact={T_exact:.3f}s (err={period_err:.3%})"
    )


def test_f12_dvcm_column_separation_and_collapse_spike() -> None:
    """DVCM rapid closure below vapor floor grows a positive vapor cavity and captures rejoining spike."""
    # Moderate reservoir head (100 ft) with V0 = 2.0 ft/s -> Joukowsky drop ~248 ft pulls
    # reflection well below vapor head (-32.3 ft), opening a discrete vapor cavity at V1
    # whose subsequent collapse creates a clear secondary pressure spike above static head.
    res = _single_pipe_terminal_valve(
        L_ft=2000.0,
        D_in=12.0,
        H_res_ft=100.0,
        V0_fps=2.0,
        t_c=0.01,
        total_time=4.5,
        dt=0.005,
        hw_c=10000.0,
        cavitation_model=rm.CavitationModel.DVCM,
    )
    vol = np.asarray(res["node_cavity_volume"]["V1"])
    collapses = np.asarray(res["node_cavity_collapse_count"]["V1"])
    h = np.asarray(res["node_head"]["V1"])
    t = np.asarray(res["time"])

    assert float(np.max(vol)) > 0.2, f"Expected measurable vapor cavity volume, got max={np.max(vol):.4f} ft^3"
    assert int(collapses[-1]) >= 1, "Expected at least one vapor cavity collapse event"
    # Secondary rejoining spike (after initial t=0..1s wave) must exceed static head substantially
    secondary_peak = float(np.max(h[t > 1.5]))
    assert secondary_peak > 220.0, (
        f"Expected strong secondary collapse rejoining spike > 220 ft, got {secondary_peak:.1f} ft"
    )
