// Native C++ tests for the pure solver core (no Python, no Emscripten).

#define DOCTEST_CONFIG_IMPLEMENT_WITH_MAIN
#include <doctest/doctest.h>

#include <cmath>
#include <stdexcept>

#include "moc_solver.hpp"

using namespace rthym;

namespace {

NodeInput make_pressure_boundary(const char* id, double head_ft) {
    NodeInput node;
    node.id = id;
    node.type = NodeType::PressureBoundary;
    node.head = head_ft;
    return node;
}

PipeInput make_pipe(const char* id,
                    const char* from_node,
                    const char* to_node,
                    double length_ft,
                    double flow_gpm) {
    PipeInput pipe;
    pipe.id = id;
    pipe.from_node = from_node;
    pipe.to_node = to_node;
    pipe.length = length_ft;
    pipe.diameter = 12.0;
    pipe.roughness = 130.0;
    pipe.flow_gpm = flow_gpm;
    return pipe;
}

MOCSolver make_two_tank_line() {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 500.0));
    solver.add_node(make_pressure_boundary("R2", 100.0));
    solver.add_pipe(make_pipe("P1", "R1", "R2", 1000.0, 200.0));
    solver.set_dt(0.01);
    return solver;
}

} // namespace

TEST_CASE("initGrid and stepMOC advance simulation time") {
    MOCSolver solver = make_two_tank_line();
    solver.initGrid();
    solver.stepMOC();
    const StepSnapshot snapshot = solver.capture_step_snapshot();
    CHECK(snapshot.time_s == doctest::Approx(0.01).epsilon(1e-9));
}

TEST_CASE("capture_step_snapshot returns node and link telemetry") {
    MOCSolver solver = make_two_tank_line();
    solver.initGrid();
    solver.stepMOC();
    const StepSnapshot snapshot = solver.capture_step_snapshot();

    REQUIRE(snapshot.nodes.size() == 2);
    REQUIRE(snapshot.links.size() == 1);
    CHECK(snapshot.links[0].id == "P1");
    CHECK(snapshot.links[0].flow_gpm > 0.0);
    CHECK(snapshot.links[0].headloss_ft >= 0.0);

    bool saw_r1 = false;
    for (const auto& node : snapshot.nodes) {
        if (node.id == "R1") {
            saw_r1 = true;
            CHECK(node.type == "PressureBoundary");
            CHECK(node.pressure_psi > 0.0);
        }
    }
    CHECK(saw_r1);
}

TEST_CASE("capture_step_snapshot reports check valve reverse-flow block") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 160.0));
    NodeInput cv = make_pressure_boundary("CV1", 150.0);
    cv.type = NodeType::CheckValve;
    cv.diameter = 12.0;
    solver.add_node(cv);
    solver.add_node(make_pressure_boundary("R2", 260.0));
    solver.add_pipe(make_pipe("P1", "R1", "CV1", 40.0, 500.0));
    solver.add_pipe(make_pipe("P2", "CV1", "R2", 40.0, 500.0));
    solver.set_dt(0.01);
    solver.initGrid();
    for (int i = 0; i < 50; ++i) {
        solver.stepMOC();
    }

    const StepSnapshot snapshot = solver.capture_step_snapshot();
    const NodeStepSnapshot* cv_snap = nullptr;
    for (const auto& node : snapshot.nodes) {
        if (node.id == "CV1") {
            cv_snap = &node;
            break;
        }
    }
    REQUIRE(cv_snap != nullptr);
    CHECK(cv_snap->type == "CheckValve");
    CHECK(cv_snap->reverse_flow_blocked);
    CHECK(cv_snap->downstream_head_ft > cv_snap->upstream_head_ft);
}

TEST_CASE("get_grid_report previews Courant adjustment without time integration") {
    MOCSolver solver = make_two_tank_line();
    const GridReport report = solver.get_grid_report(0.01);

    REQUIRE(report.pipe_num_segments.count("P1") == 1);
    CHECK(report.dt_s == doctest::Approx(0.01).epsilon(1e-9));
    CHECK(report.pipe_num_segments.at("P1") >= 1);
    CHECK(report.pipe_courant_number.at("P1") == doctest::Approx(1.0).epsilon(1e-6));
    CHECK(report.pipe_wave_speed_design_fps.at("P1") > 0.0);
    CHECK(report.pipe_wave_speed_adjusted_fps.at("P1") > 0.0);
    CHECK(report.distortion_limit_exceeded == false);
}

TEST_CASE("viscoelastic wall survives a time-step change mid-run") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 150.0));
    solver.add_node(make_pressure_boundary("R2", 100.0));
    PipeInput pipe = make_pipe("P1", "R1", "R2", 1000.0, 200.0);
    pipe.youngs_modulus = 400000.0;  // PVC
    pipe.wall_thickness = 0.5;
    pipe.add_creep_element(0.0848e-10, 0.05);
    pipe.add_creep_element(0.1136e-10, 0.5);
    solver.add_pipe(pipe);
    solver.set_dt(0.01);
    solver.initGrid();
    for (int k = 0; k < 50; ++k) solver.stepMOC();
    solver.set_node_head("R2", 140.0);  // a disturbance so the strain is not zero
    for (int k = 0; k < 50; ++k) solver.stepMOC();
    solver.set_dt(0.005);
    for (int k = 0; k < 100; ++k) solver.stepMOC();
    const StepSnapshot snapshot = solver.capture_step_snapshot();
    for (const auto& node : snapshot.nodes) {
        CHECK(std::isfinite(node.pressure_psi));
    }
    for (const auto& link : snapshot.links) {
        CHECK(std::isfinite(link.flow_gpm));
    }
}

TEST_CASE("creep lists of different lengths are refused") {
    MOCSolver solver = make_two_tank_line();
    solver.clear();
    solver.add_node(make_pressure_boundary("R1", 500.0));
    solver.add_node(make_pressure_boundary("R2", 100.0));
    PipeInput pipe = make_pipe("P1", "R1", "R2", 1000.0, 200.0);
    pipe.creep_compliance = {1e-10, 1e-10};
    pipe.retardation_times = {0.5};
    solver.add_pipe(pipe);
    solver.set_dt(0.01);
    solver.initGrid();
    CHECK_THROWS_AS(solver.stepMOC(), std::invalid_argument);
}

TEST_CASE("Joukowsky rapid closure matches analytical peak and trough within 1%") {
    constexpr double L = 2000.0;
    constexpr double H0 = 400.0;
    constexpr double V0 = 2.0;
    constexpr double D_ft = 1.0;
    const double area = M_PI_ * 0.25 * D_ft * D_ft;
    const double q0_gpm = (V0 * area) / GPM_TO_CFS;
    const double dh_jouk = 4000.0 * V0 / G_FT_S2;

    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", H0));
    NodeInput v1;
    v1.id = "V1";
    v1.type = NodeType::Valve;
    v1.head = H0;
    v1.diameter = 12.0;
    v1.current_setting = 100.0;
    solver.add_node(v1);

    PipeInput p1 = make_pipe("P1", "R1", "V1", L, q0_gpm);
    p1.roughness = 10000.0;
    solver.add_pipe(p1);
    solver.set_valve_schedule("V1", {{0.0, 100.0}, {0.01, 0.0}});

    const SimResults res = solver.run(2.5, 0.005, -14.0, 0.5, -1.0,
                                      CavitationModel::LegacyClamp, false, 1, false,
                                      TransientFrictionModel::Steady);
    const auto& h = res.node_head.at("V1");
    double h_peak = -1e9;
    double h_trough = 1e9;
    for (std::size_t k = 0; k < res.time.size(); ++k) {
        if (res.time[k] >= 0.05 && res.time[k] <= 0.95) h_peak = std::max(h_peak, h[k]);
        if (res.time[k] >= 1.05 && res.time[k] <= 1.95) h_trough = std::min(h_trough, h[k]);
    }
    CHECK(std::abs(h_peak - (H0 + dh_jouk)) / dh_jouk < 0.01);
    CHECK(std::abs(h_trough - (H0 - dh_jouk)) / dh_jouk < 0.01);
}

TEST_CASE("series pipe diameter transition matches analytical transmission coefficient T") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 200.0));
    NodeInput j1;
    j1.id = "J1";
    j1.type = NodeType::Junction;
    j1.head = 200.0;
    solver.add_node(j1);
    solver.add_node(make_pressure_boundary("R2", 200.0));

    PipeInput p1 = make_pipe("P1", "R1", "J1", 2000.0, 0.0);
    p1.diameter = 24.0;
    p1.roughness = 10000.0;
    PipeInput p2 = make_pipe("P2", "J1", "R2", 2000.0, 0.0);
    p2.diameter = 12.0;
    p2.roughness = 10000.0;
    solver.add_pipe(p1);
    solver.add_pipe(p2);
    solver.set_head_schedule("R1", {{0.0, 200.0}, {0.005, 220.0}, {2.0, 220.0}});

    const SimResults res = solver.run(1.2, 0.005, -14.0, 0.5, -1.0,
                                      CavitationModel::LegacyClamp, false, 1, false,
                                      TransientFrictionModel::Steady);
    // D1=24 in, D2=12 in, same a => Y1/Y2 = 4 => T = 2*4/(4+1) = 1.6 => dH_J1 = 32.0 ft
    const std::size_t idx = static_cast<std::size_t>(0.90 / 0.005);
    const double dh_sim = res.node_head.at("J1").at(idx) - 200.0;
    CHECK(std::abs(dh_sim - 32.0) / 32.0 < 0.003);
}

TEST_CASE("branched junction satisfies Kirchhoff mass conservation at every step") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 240.0));
    NodeInput j1;
    j1.id = "J1";
    j1.type = NodeType::Junction;
    j1.head = 230.0;
    j1.demand = 120.0;
    solver.add_node(j1);
    solver.add_node(make_pressure_boundary("R2", 200.0));
    solver.add_node(make_pressure_boundary("R3", 210.0));

    solver.add_pipe(make_pipe("P1", "R1", "J1", 400.0, 600.0));
    solver.add_pipe(make_pipe("P2", "J1", "R2", 400.0, 300.0));
    solver.add_pipe(make_pipe("P3", "J1", "R3", 400.0, 180.0));
    solver.set_head_schedule("R1", {{0.0, 240.0}, {0.1, 270.0}, {1.0, 270.0}});

    const SimResults res = solver.run(1.0, 0.01, -14.0, 0.5, -1.0,
                                      CavitationModel::LegacyClamp, true, 1, false,
                                      TransientFrictionModel::Steady);
    const double area = M_PI_ * 0.25;  // 12 in pipe -> 1 ft diameter
    const double q_dem_cfs = 120.0 * GPM_TO_CFS;
    const auto& v1 = res.pipe_profile_velocity_fps.at("P1");
    const auto& v2 = res.pipe_profile_velocity_fps.at("P2");
    const auto& v3 = res.pipe_profile_velocity_fps.at("P3");
    for (std::size_t k = 0; k < res.time.size(); ++k) {
        const double net_cfs = (v1[k].back() - v2[k].front() - v3[k].front()) * area;
        CHECK(std::abs(net_cfs - q_dem_cfs) < 1e-9);
    }
}

TEST_CASE("DVCM terminal valve opens vapor cavity and collapses with secondary spike") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 180.0));
    NodeInput v1;
    v1.id = "V1";
    v1.type = NodeType::Valve;
    v1.head = 175.0;
    v1.diameter = 12.0;
    v1.current_setting = 0.0;
    solver.add_node(v1);
    solver.add_pipe(make_pipe("P1", "R1", "V1", 1000.0, 2000.0));

    const SimResults res = solver.run(3.5, 0.001, -14.0, 0.5, -1.0,
                                      CavitationModel::DVCM, false, 1, false,
                                      TransientFrictionModel::Steady);
    const auto& vc = res.node_cavity_volume.at("V1");
    double max_vc = 0.0;
    for (double val : vc) {
        CHECK(val >= -1e-12);
        max_vc = std::max(max_vc, val);
    }
    CHECK(max_vc > 0.1);
    CHECK(res.node_cavity_collapse_count.at("V1").back() >= 1);
}

TEST_CASE("HydropneumaticTank gas_pressure_psi respects site altitude atmospheric head") {
    MOCSolver solver;
    solver.set_site_elevation(5000.0);
    solver.add_node(make_pressure_boundary("R1", 5150.0));
    NodeInput hpt;
    hpt.id = "HPT";
    hpt.type = NodeType::HydropneumaticTank;
    hpt.elevation = 5000.0;
    hpt.head = 5150.0;
    hpt.diameter = 6.0;
    hpt.gas_volume = 20.0;
    hpt.tank_volume = 60.0;
    solver.add_node(hpt);
    solver.add_pipe(make_pipe("P1", "R1", "HPT", 400.0, 0.0));
    solver.set_dt(0.01);
    solver.initGrid();
    for (int k = 0; k < 5; ++k) solver.stepMOC();

    const StepSnapshot snap = solver.capture_step_snapshot();
    const NodeStepSnapshot* hpt_snap = nullptr;
    for (const auto& nd : snap.nodes) {
        if (nd.id == "HPT") hpt_snap = &nd;
    }
    REQUIRE(hpt_snap != nullptr);
    REQUIRE(hpt_snap->gas_pressure_psi.has_value());
    CHECK(*hpt_snap->gas_pressure_psi == doctest::Approx(150.0 / PSI_TO_FT).epsilon(1e-4));
}

TEST_CASE("Standpipe reports live tank_flow_gpm matching A_s * dH/dt") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 150.0));
    NodeInput sp;
    sp.id = "SP1";
    sp.type = NodeType::Standpipe;
    sp.elevation = 0.0;
    sp.head = 150.0;
    sp.tank_area = 4.0;
    solver.add_node(sp);
    solver.add_pipe(make_pipe("P1", "R1", "SP1", 400.0, 0.0));
    solver.set_dt(0.01);
    solver.initGrid();
    solver.set_node_head("R1", 190.0);

    double prev_level = solver.get_standpipe_level("SP1");
    bool saw_positive_flow = false;
    for (int k = 0; k < 40; ++k) {
        solver.stepMOC();
        const double level = solver.get_standpipe_level("SP1");
        const double q_gpm = solver.get_node_tank_flow_gpm("SP1");
        const double expected_gpm = (4.0 * (level - prev_level) / 0.01) / GPM_TO_CFS;
        CHECK(q_gpm == doctest::Approx(expected_gpm).epsilon(1e-5));
        if (q_gpm > 50.0) saw_positive_flow = true;
        prev_level = level;
    }
    CHECK(saw_positive_flow);
}

TEST_CASE("wet-well source pump with rotational inertia coasts down smoothly on power loss") {
    auto run_wet_well = [](double wr2) {
        MOCSolver solver;
        NodeInput pmp;
        pmp.id = "PMP";
        pmp.type = NodeType::Pump;
        pmp.head = 180.0;
        pmp.design_head = 150.0;
        pmp.design_flow = 1000.0;
        pmp.current_speed = 100.0;
        pmp.has_power = false;
        pmp.inertia_wr2 = wr2;
        solver.add_node(pmp);
        solver.add_node(make_pressure_boundary("R2", 170.0));
        solver.add_pipe(make_pipe("P1", "PMP", "R2", 2000.0, 1000.0));
        return solver.run(2.0, 0.01);
    };

    const SimResults zero = run_wet_well(0.0);
    const SimResults inert = run_wet_well(100.0);
    CHECK(zero.pump_speed.at("PMP").front() == doctest::Approx(0.0));
    CHECK(inert.pump_speed.at("PMP").front() > 95.0);
    CHECK(inert.pump_speed.at("PMP").back() < inert.pump_speed.at("PMP").front() - 20.0);
    CHECK(inert.node_min_head_ft.at("PMP") > zero.node_min_head_ft.at("PMP"));
}

TEST_CASE("PSV active mode preserves upstream setpoint when downstream cavitates") {
    MOCSolver solver;
    solver.add_node(make_pressure_boundary("R1", 220.0));
    NodeInput psv;
    psv.id = "PSV1";
    psv.type = NodeType::PSV;
    psv.head = 170.0;
    psv.diameter = 12.0;
    psv.current_setting = 100.0;
    solver.add_node(psv);
    solver.add_node(make_pressure_boundary("R2", 140.0));
    solver.add_pipe(make_pipe("P1", "R1", "PSV1", 400.0, 800.0));
    solver.add_pipe(make_pipe("P2", "PSV1", "R2", 400.0, 800.0));
    solver.set_head_schedule("R2", {{0.0, 140.0}, {0.05, 140.0}, {0.06, -80.0}, {1.0, -80.0}});

    const SimResults res = solver.run(0.6, 0.005, -14.0, 0.5, -1.0,
                                      CavitationModel::DVCM, true, 1, false,
                                      TransientFrictionModel::VardyBrownIIR);
    double min_h_up = 1e9;
    double max_vc = 0.0;
    for (std::size_t k = 0; k < res.time.size(); ++k) {
        min_h_up = std::min(min_h_up, res.pipe_profile_head_ft.at("P1")[k].back());
        max_vc = std::max(max_vc, res.node_cavity_volume.at("PSV1")[k]);
    }
    CHECK(min_h_up >= 165.0);
    CHECK(max_vc > 0.0);
}

TEST_CASE("run with total_time == 0 initializes running head envelopes from initial state") {
    MOCSolver solver = make_two_tank_line();
    const SimResults res = solver.run(0.0, 0.01);
    CHECK(res.time.empty());
    CHECK(res.node_min_head_ft.at("R1") == doctest::Approx(500.0));
    CHECK(res.node_max_head_ft.at("R1") == doctest::Approx(500.0));
    CHECK(res.node_min_head_ft.at("R2") == doctest::Approx(100.0));
    CHECK(res.node_max_head_ft.at("R2") == doctest::Approx(100.0));
}

TEST_CASE("invalid solver inputs throw std::invalid_argument") {
    MOCSolver solver = make_two_tank_line();
    CHECK_THROWS_AS(solver.run(1.0, 0.0), std::invalid_argument);
    CHECK_THROWS_AS(solver.run(-1.0, 0.01), std::invalid_argument);
    CHECK_THROWS_AS(solver.run(1.0, 0.01, -14.0, 0.0), std::invalid_argument);
    CHECK_THROWS_AS(solver.set_head_schedule("R1", {{0.5, 100.0}, {0.5, 120.0}}), std::invalid_argument);
    CHECK_THROWS_AS(solver.set_max_segments_per_pipe(-1), std::invalid_argument);
}
