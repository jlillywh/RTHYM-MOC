// wasm_bindings.cpp
// Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
// SPDX-License-Identifier: MIT
// Author: Jason Lillywhite <jason@lillywhitewater.com>
// Emscripten bindings for the rthym MOC solver.
//

#include <emscripten/bind.h>
#include <emscripten/val.h>
#include "moc_solver.hpp"
#include <cmath>
#include <limits>
#include <string>
#include <utility>
#include <vector>

using namespace emscripten;
using namespace rthym;

namespace {

void set_optional_bool(emscripten::val& obj, const char* key, const std::optional<bool>& value) {
    if (value.has_value()) {
        obj.set(key, *value);
    } else {
        obj.set(key, emscripten::val::undefined());
    }
}

void set_optional_double(emscripten::val& obj, const char* key, const std::optional<double>& value) {
    if (value.has_value()) {
        obj.set(key, *value);
    } else {
        obj.set(key, emscripten::val::undefined());
    }
}

} // namespace

emscripten::val convert_snapshot_to_val(const StepSnapshot& snapshot) {
    emscripten::val nodes_obj = emscripten::val::object();
    emscripten::val links_obj = emscripten::val::object();

    for (const auto& node : snapshot.nodes) {
        emscripten::val node_res = emscripten::val::object();
        node_res.set("type", node.type);
        node_res.set("pressure", node.pressure_psi);
        node_res.set("upstreamPressure", node.upstream_pressure_psi);
        node_res.set("downstreamPressure", node.downstream_pressure_psi);
        node_res.set("upstreamHead", node.upstream_head_ft);
        node_res.set("downstreamHead", node.downstream_head_ft);
        node_res.set("flowGPM", node.flow_gpm);
        node_res.set("actualDemandGPM", node.actual_demand_gpm);
        node_res.set("reverseFlowBlocked", node.reverse_flow_blocked);
        node_res.set("cavitation", node.cavitation);
        node_res.set("cavityActive", node.cavity_active);
        node_res.set("cavityVolume", node.cavity_volume_ft3);
        node_res.set("cavityCollapseFlag", node.cavity_collapse_flag);
        node_res.set("cavityCollapseCount", node.cavity_collapse_count);
        node_res.set("currentSpeed", node.current_speed);
        node_res.set("currentSetting", node.current_setting);
        set_optional_bool(node_res, "hasPower", node.has_power);
        set_optional_double(node_res, "surgeLevel", node.surge_level_ft);
        set_optional_double(node_res, "liveGasVol", node.gas_volume_ft3);
        set_optional_double(node_res, "gasPressure", node.gas_pressure_psi);
        set_optional_double(node_res, "lossRate", node.air_loss_rate_gpm);
        set_optional_double(node_res, "cumulativeLoss", node.air_cumulative_loss_gal);
        set_optional_double(node_res, "tankFlowGPM", node.tank_flow_gpm);
        set_optional_double(node_res, "valvePosition", node.valve_position);
        node_res.set("minHeadFt", node.min_head_ft);
        node_res.set("maxHeadFt", node.max_head_ft);
        node_res.set("minPressurePsi", node.min_pressure_psi);
        node_res.set("maxPressurePsi", node.max_pressure_psi);
        node_res.set("minHeadTimeS", node.min_head_time_s);
        node_res.set("maxHeadTimeS", node.max_head_time_s);
        nodes_obj.set(node.id, node_res);
    }

    for (const auto& link : snapshot.links) {
        emscripten::val pipe_res = emscripten::val::object();
        pipe_res.set("flowGPM", link.flow_gpm);
        pipe_res.set("headloss", link.headloss_ft);
        links_obj.set(link.id, pipe_res);
    }

    emscripten::val res = emscripten::val::object();
    res.set("nodes", nodes_obj);
    res.set("links", links_obj);
    return res;
}

// Zero-FFI flat Float64Array snapshot view in registration order:
//   [0] = num_nodes, [1] = num_links
//   followed by num_nodes * 23 doubles, then num_links * 2 doubles.
// Per-pipe grid from the last initGrid(): one object per pipe so the UI can warn
// when the solver had to change a pipe's wave speed (too short for dt, or capped).
emscripten::val string_vec_to_val(const std::vector<std::string>& items) {
    emscripten::val out = emscripten::val::array();
    for (const auto& s : items) {
        out.call<void>("push", s);
    }
    return out;
}

emscripten::val get_pipe_grid_view(const MOCSolver& solver) {
    const GridReport rep = solver.current_grid_report();
    emscripten::val out = emscripten::val::array();
    for (const auto& kv : rep.pipe_num_segments) {
        const std::string& id = kv.first;
        emscripten::val o = emscripten::val::object();
        o.set("id", id);
        o.set("lengthFt", rep.pipe_length_ft.at(id));
        o.set("designWaveSpeedFps", rep.pipe_wave_speed_design_fps.at(id));
        o.set("adjustedWaveSpeedFps", rep.pipe_wave_speed_adjusted_fps.at(id));
        o.set("distortionPct", rep.pipe_distortion_pct.at(id));
        o.set("segments", kv.second);
        o.set("courant", rep.pipe_courant_number.at(id));
        out.call<void>("push", o);
    }
    return out;
}

// A Float32Array that owns its data, so it can be transferred from a worker.
emscripten::val get_pipe_profile_view(const MOCSolver& solver, const emscripten::val& pipe_ids, bool envelope) {
    const std::vector<float> packed =
        solver.capture_pipe_profile(emscripten::vecFromJSArray<std::string>(pipe_ids), envelope);
    return emscripten::val::global("Float32Array").new_(
        emscripten::val(emscripten::typed_memory_view(packed.size(), packed.data())));
}

emscripten::val get_packed_step_snapshot_view(const MOCSolver& solver) {
    static std::vector<double> packed;
    const StepSnapshot snap = solver.capture_step_snapshot();
    const size_t n_nodes = snap.nodes.size();
    const size_t n_links = snap.links.size();
    constexpr size_t NODE_STRIDE = 23;
    constexpr size_t LINK_STRIDE = 2;
    packed.resize(2 + n_nodes * NODE_STRIDE + n_links * LINK_STRIDE);
    packed[0] = static_cast<double>(n_nodes);
    packed[1] = static_cast<double>(n_links);

    const double qnan = std::numeric_limits<double>::quiet_NaN();
    size_t off = 2;
    for (size_t i = 0; i < n_nodes; ++i) {
        const auto& nd = snap.nodes[i];
        packed[off + 0]  = nd.pressure_psi;
        packed[off + 1]  = nd.upstream_pressure_psi;
        packed[off + 2]  = nd.downstream_pressure_psi;
        packed[off + 3]  = nd.upstream_head_ft;
        packed[off + 4]  = nd.downstream_head_ft;
        packed[off + 5]  = nd.flow_gpm;
        packed[off + 6]  = nd.actual_demand_gpm;
        packed[off + 7]  = nd.reverse_flow_blocked ? 1.0 : 0.0;
        packed[off + 8]  = nd.cavitation ? 1.0 : 0.0;
        packed[off + 9]  = nd.cavity_active ? 1.0 : 0.0;
        packed[off + 10] = nd.cavity_volume_ft3;
        packed[off + 11] = nd.cavity_collapse_flag ? 1.0 : 0.0;
        packed[off + 12] = static_cast<double>(nd.cavity_collapse_count);
        packed[off + 13] = nd.current_speed;
        packed[off + 14] = nd.current_setting;
        packed[off + 15] = nd.has_power.has_value() ? (*nd.has_power ? 1.0 : 0.0) : qnan;
        packed[off + 16] = nd.surge_level_ft.value_or(qnan);
        packed[off + 17] = nd.gas_volume_ft3.value_or(qnan);
        packed[off + 18] = nd.gas_pressure_psi.value_or(qnan);
        packed[off + 19] = nd.air_loss_rate_gpm.value_or(qnan);
        packed[off + 20] = nd.air_cumulative_loss_gal.value_or(qnan);
        packed[off + 21] = nd.tank_flow_gpm.value_or(qnan);
        packed[off + 22] = nd.valve_position.value_or(qnan);
        off += NODE_STRIDE;
    }
    for (size_t j = 0; j < n_links; ++j) {
        const auto& lk = snap.links[j];
        packed[off + 0] = lk.flow_gpm;
        packed[off + 1] = lk.headloss_ft;
        off += LINK_STRIDE;
    }
    return emscripten::val(emscripten::typed_memory_view(packed.size(), packed.data()));
}

EMSCRIPTEN_BINDINGS(rthym_moc) {
    enum_<ValveCurve>("ValveCurve")
        .value("Linear", ValveCurve::Linear)
        .value("Gate", ValveCurve::Gate)
        .value("Butterfly", ValveCurve::Butterfly)
        .value("Globe", ValveCurve::Globe)
        .value("PowerLaw", ValveCurve::PowerLaw)
        .value("Custom", ValveCurve::Custom);

    enum_<CheckValveType>("CheckValveType")
        .value("Ideal", CheckValveType::Ideal)
        .value("Swing", CheckValveType::Swing)
        .value("TiltingDisc", CheckValveType::TiltingDisc)
        .value("DualPlate", CheckValveType::DualPlate)
        .value("Nozzle", CheckValveType::Nozzle)
        .value("Custom", CheckValveType::Custom);

    class_<NodeInput>("NodeInput")
        .constructor<>()
        .property("id", &NodeInput::id)
        .property("type", 
            std::function<std::string(const NodeInput&)>([](const NodeInput& self) {
                return nodeTypeToStr(self.type);
            }),
            std::function<void(NodeInput&, const std::string&)>([](NodeInput& self, const std::string& s) {
                self.type = parseNodeType(s);
            })
        )
        .property("elevation", &NodeInput::elevation)
        .property("head", &NodeInput::head)
        .property("level", &NodeInput::level)
        .property("max_level", &NodeInput::max_level)
        .property("demand", &NodeInput::demand)
        .property("pressure_dependent_demand", &NodeInput::pressure_dependent_demand)
        .property("current_speed", &NodeInput::current_speed)
        .property("has_power", &NodeInput::has_power)
        .property("current_setting", &NodeInput::current_setting)
        .property("design_head", &NodeInput::design_head)
        .property("design_flow", &NodeInput::design_flow)
        .property("k_open", &NodeInput::k_open)
        .property("valve_curve", &NodeInput::valve_curve)
        .property("valve_curve_exponent", &NodeInput::valve_curve_exponent)
        .property("set_head", &NodeInput::set_head)
        .property("low_set_head", &NodeInput::low_set_head)
        .property("sav_hold_time", &NodeInput::sav_hold_time)
        .property("opening_time", &NodeInput::opening_time)
        .property("closing_time", &NodeInput::closing_time)
        .property("tailwater_depth", &NodeInput::tailwater_depth)
        .property("diameter", &NodeInput::diameter)
        .property("air_release_head", &NodeInput::air_release_head)
        .property("air_release_diameter", &NodeInput::air_release_diameter)
        .property("air_polytropic_n", &NodeInput::air_polytropic_n)
        .property("air_anti_slam_diameter", &NodeInput::air_anti_slam_diameter)
        .property("air_float_switch_psi", &NodeInput::air_float_switch_psi)
        .property("design_velocity", &NodeInput::design_velocity)
        .property("tank_area", &NodeInput::tank_area)
        .property("overflow_elevation", &NodeInput::overflow_elevation)
        .property("gas_volume", &NodeInput::gas_volume)
        .property("tank_volume", &NodeInput::tank_volume)
        .property("polytropic_n", &NodeInput::polytropic_n)
        .property("loss_coeff_in",    &NodeInput::loss_coeff_in)
        .property("loss_coeff_out",   &NodeInput::loss_coeff_out)
        .property("closure_time",     &NodeInput::closure_time)
        .property("flipped",          &NodeInput::flipped)
        .property("check_valve_type", &NodeInput::check_valve_type)
        .property("check_valve_thorley_coeff", &NodeInput::check_valve_thorley_coeff)
        .property("check_valve_thorley_exp", &NodeInput::check_valve_thorley_exp)
        .property("upstream_pipe",    &NodeInput::upstream_pipe)
        .property("inertia_wr2",      &NodeInput::inertia_wr2)
        .property("speed_rpm",        &NodeInput::speed_rpm)
        .property("efficiency",       &NodeInput::efficiency)
        .property("ramp_time",        &NodeInput::ramp_time)
        .property("specific_speed",   &NodeInput::specific_speed);

    enum_<FrictionFormula>("FrictionFormula")
        .value("HazenWilliams", FrictionFormula::HazenWilliams)
        .value("DarcyWeisbach", FrictionFormula::DarcyWeisbach)
        .value("ChezyManning", FrictionFormula::ChezyManning);

    class_<PipeInput>("PipeInput")
        .constructor<>()
        .property("id", &PipeInput::id)
        .property("from_node", &PipeInput::from_node)
        .property("to_node", &PipeInput::to_node)
        .property("length", &PipeInput::length)
        .property("diameter", &PipeInput::diameter)
        .property("roughness", &PipeInput::roughness)
        .property("friction_formula", &PipeInput::friction_formula)
        .property("minor_loss", &PipeInput::minor_loss)
        .property("flow_gpm", &PipeInput::flow_gpm)
        .property("wall_thickness", &PipeInput::wall_thickness)
        .property("youngs_modulus", &PipeInput::youngs_modulus)
        .property("poissons_ratio", &PipeInput::poissons_ratio)
        .function("add_creep_element", &PipeInput::add_creep_element)
        .function("clear_creep", &PipeInput::clear_creep);

    enum_<ControlType>("ControlType")
        .value("Threshold", ControlType::Threshold)
        .value("Deadband", ControlType::Deadband)
        .value("PID", ControlType::PID)
        .value("PCV", ControlType::PCV);

    enum_<CavitationModel>("CavitationModel")
        .value("LegacyClamp", CavitationModel::LegacyClamp)
        .value("DVCM", CavitationModel::DVCM);

    enum_<TransientFrictionModel>("TransientFrictionModel")
        .value("Steady", TransientFrictionModel::Steady)
        .value("QuasiSteady", TransientFrictionModel::QuasiSteady)
        .value("BrunoneIIR", TransientFrictionModel::BrunoneIIR)
        .value("Vitkovsky", TransientFrictionModel::Vitkovsky)
        .value("VardyBrownIIR", TransientFrictionModel::VardyBrownIIR)
        .value("VitkovskyCorrected", TransientFrictionModel::VitkovskyCorrected);

    class_<ControlRuleInput>("ControlRuleInput")
        .constructor<>()
        .property("id", &ControlRuleInput::id)
        .property("type", &ControlRuleInput::type)
        .property("monitored_node", &ControlRuleInput::monitored_node)
        .property("controlled_node", &ControlRuleInput::controlled_node)
        .property("monitored_quantity", &ControlRuleInput::monitored_quantity)
        .property("monitored_pipe", &ControlRuleInput::monitored_pipe)
        .property("condition", &ControlRuleInput::condition)
        .property("threshold", &ControlRuleInput::threshold)
        .property("target", &ControlRuleInput::target)
        .property("deadband", &ControlRuleInput::deadband)
        .property("action", &ControlRuleInput::action)
        .property("kp", &ControlRuleInput::kp)
        .property("ki", &ControlRuleInput::ki)
        .property("kd", &ControlRuleInput::kd);

    class_<MOCSolver>("MOCSolver")
        .constructor<>()
        .function("add_node", &MOCSolver::add_node)
        .function("add_pipe", &MOCSolver::add_pipe)
        .function("clear", &MOCSolver::clear)
        .function("add_control_rule", &MOCSolver::add_control_rule)
        .function("clear_control_rules", &MOCSolver::clear_control_rules)
        .function("set_valve_setting", &MOCSolver::set_valve_setting)
        .function("set_pump_speed", &MOCSolver::set_pump_speed)
        .function("set_pump_command_speed", &MOCSolver::set_pump_command_speed)
        .function("set_pump_power", &MOCSolver::set_pump_power)
        .function("clear_pump_curve", &MOCSolver::clear_pump_curve)
        .function("add_pump_curve_point", &MOCSolver::add_pump_curve_point)
        .function("set_generator_connected", &MOCSolver::set_pump_power)
        .function("set_node_demand", &MOCSolver::set_node_demand)
        .function("set_node_head", &MOCSolver::set_node_head)
        .function("set_node_type", &MOCSolver::set_node_type)
        .function("initGrid", &MOCSolver::initGrid)
        .function("stepMOC", &MOCSolver::stepMOC)
        .function("set_dt", &MOCSolver::set_dt)
        .function("get_dt", &MOCSolver::get_dt)
        .function("set_psi_to_ft", &MOCSolver::set_psi_to_ft)
        .function("get_psi_to_ft", &MOCSolver::get_psi_to_ft)
        .function("set_p_vapor_psi", &MOCSolver::set_p_vapor_psi)
        .function("set_pressure_dependent_demand", &MOCSolver::set_pressure_dependent_demand)
        .function("get_pressure_dependent_demand", &MOCSolver::get_pressure_dependent_demand)
        .function("set_usf_tau", &MOCSolver::set_usf_tau)
        .function("set_k_bru", &MOCSolver::set_k_bru)
        .function("set_friction_model", &MOCSolver::set_friction_model)
        .function("get_friction_model", &MOCSolver::get_friction_model)
        .function("set_cavitation_model", &MOCSolver::set_cavitation_model)
        .function("get_cavitation_model", &MOCSolver::get_cavitation_model)
        .function("set_max_segments_per_pipe", &MOCSolver::set_max_segments_per_pipe)
        .function("get_max_segments_per_pipe", &MOCSolver::get_max_segments_per_pipe)
        .function("set_interpolation_mode", &MOCSolver::set_interpolation_mode)
        .function("get_interpolation_mode", &MOCSolver::get_interpolation_mode)
        .function("set_site_elevation", &MOCSolver::set_site_elevation)
        .function("get_atmospheric_head_ft", &MOCSolver::get_atmospheric_head_ft)
        .function("get_standpipe_level", &MOCSolver::get_standpipe_level)
        .function("get_standpipe_warnings", +[](const MOCSolver& solver) {
            return string_vec_to_val(solver.get_standpipe_warnings());
        })
        .function("get_steady_head_warnings", +[](const MOCSolver& solver) {
            return string_vec_to_val(solver.get_steady_head_warnings());
        })
        .class_function("atmospheric_head_ft_at_elevation", &MOCSolver::atmospheric_head_ft_at_elevation)
        .class_function("vapor_pressure_psig_at_elevation", +[](double elev_ft, double temp_f) {
            return MOCSolver::vapor_pressure_psig_at_elevation(elev_ft, temp_f);
        })
        .function("get_step_results", +[](const MOCSolver& solver) {
            return convert_snapshot_to_val(solver.capture_step_snapshot());
        })
        .function("get_packed_step_snapshot", &get_packed_step_snapshot_view)
        .function("get_pipe_grid", &get_pipe_grid_view)
        .function("get_pipe_profile", &get_pipe_profile_view);
}
