// moc_solver.cpp
// Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
// SPDX-License-Identifier: MIT
// Author: Jason Lillywhite <jason@lillywhitewater.com>
// Pure C++ implementation of a 1-D Method of Characteristics (MOC) transient
// hydraulic solver.
//
// Unit system  (internal, all quantities in US customary):
//   Length  : ft
//   Head    : ft  (piezometric)
//   Velocity: ft/s
//   Flow    : ft³/s  (CFS) internally; GPM on API boundary
//   Pressure: ft HGL internally; psi on API boundary
//   g       : 32.2 ft/s²
//
// Key references:
//   Wylie & Streeter, "Fluid Transients in Systems" (1993)
//   Trikha (1975) – O(N) unsteady-friction approximation

#include "moc_solver.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <numeric>
#include <stdexcept>
#include <sstream>
#include <iostream>

namespace rthym {

// ── String ↔ NodeType helpers ─────────────────────────────────────────────────

NodeType parseNodeType(const std::string& s) {
    if (s == "Tank")                return NodeType::Tank;
    if (s == "PressureBoundary")    return NodeType::PressureBoundary;
    if (s == "AirValve")            return NodeType::AirValve;
    if (s == "CheckValve")          return NodeType::CheckValve;
    if (s == "PRV")                 return NodeType::PRV;
    if (s == "PSV")                 return NodeType::PSV;
    if (s == "PBV")                 return NodeType::PBV;
    if (s == "Valve")               return NodeType::Valve;
    if (s == "Turbine")             return NodeType::Turbine;
    if (s == "Pump")                return NodeType::Pump;
    if (s == "Standpipe")           return NodeType::Standpipe;
    if (s == "HydropneumaticTank")  return NodeType::HydropneumaticTank;
    if (s == "InflowNode")          return NodeType::InflowNode;
    if (s == "OutflowNode")         return NodeType::OutflowNode;
    if (s == "SurgeReliefValve" || s == "SRV") return NodeType::SurgeReliefValve;
    if (s == "SurgeAnticipationValve" || s == "SAV") return NodeType::SurgeAnticipationValve;
    return NodeType::Junction;
}

std::string nodeTypeToStr(NodeType t) {
    switch (t) {
        case NodeType::Tank:                return "Tank";
        case NodeType::PressureBoundary:    return "PressureBoundary";
        case NodeType::AirValve:            return "AirValve";
        case NodeType::CheckValve:          return "CheckValve";
        case NodeType::PRV:                 return "PRV";
        case NodeType::PSV:                 return "PSV";
        case NodeType::PBV:                 return "PBV";
        case NodeType::Valve:               return "Valve";
        case NodeType::Turbine:             return "Turbine";
        case NodeType::Pump:                return "Pump";
        case NodeType::Standpipe:           return "Standpipe";
        case NodeType::HydropneumaticTank:  return "HydropneumaticTank";
        case NodeType::InflowNode:          return "InflowNode";
        case NodeType::OutflowNode:         return "OutflowNode";
        case NodeType::SurgeReliefValve:    return "SurgeReliefValve";
        case NodeType::SurgeAnticipationValve: return "SurgeAnticipationValve";
        default:                            return "Junction";
    }
}

namespace {

NodeInput* findNodeInput(std::vector<NodeInput>& node_inputs, const std::string& id) {
    for (auto& node_input : node_inputs) {
        if (node_input.id == id)
            return &node_input;
    }
    return nullptr;
}

const NodeInput& requireNodeInput(std::vector<NodeInput>& node_inputs,
                                  const std::string& id,
                                  const char* operation) {
    auto* node_input = findNodeInput(node_inputs, id);
    if (node_input == nullptr) {
        throw std::invalid_argument(std::string(operation) + " requires an existing node id, got '" + id + "'");
    }
    return *node_input;
}

NodeInput& requireNodeInputMutable(std::vector<NodeInput>& node_inputs,
                                   const std::string& id,
                                   const char* operation) {
    return const_cast<NodeInput&>(requireNodeInput(node_inputs, id, operation));
}

bool nodeTypeMatchesAny(NodeType type, std::initializer_list<NodeType> allowed_types) {
    return std::find(allowed_types.begin(), allowed_types.end(), type) != allowed_types.end();
}

void requireNodeType(const NodeInput& node_input,
                     const std::string& id,
                     const char* operation,
                     std::initializer_list<NodeType> allowed_types,
                     const char* expected_types) {
    if (!nodeTypeMatchesAny(node_input.type, allowed_types)) {
        throw std::invalid_argument(
            std::string(operation) + " requires a " + expected_types + " node, got '" + id + "' of type '" +
            nodeTypeToStr(node_input.type) + "'");
    }
}

void validateSchedule(const std::vector<std::pair<double,double>>& schedule,
                      const char* operation) {
    if (schedule.empty()) {
        throw std::invalid_argument(std::string(operation) + " requires at least one schedule point");
    }

    for (std::size_t index = 1; index < schedule.size(); ++index) {
        if (!(schedule[index - 1].first < schedule[index].first)) {
            std::ostringstream message;
            message << operation << " requires strictly increasing schedule times, but entries "
                    << (index - 1) << " and " << index << " are "
                    << schedule[index - 1].first << " and " << schedule[index].first;
            throw std::invalid_argument(message.str());
        }
    }
}

constexpr double R_AIR = 1716.0; // ft-lb/(slug-R)
constexpr double T_ATM_R = 529.67; // Rankine (~70 F)
constexpr double RHO_WATER_G = 62.4; // lb/ft^3

struct SuterTable {
    double wh[24];
    double wb[24];
};

// Four-quadrant pump Suter characteristic tables (WH(theta), WB(theta)):
//   theta = atan2(v, alpha) in [0, 2*pi) sampled at 15 deg intervals (24 points):
//     idx  0 =   0 deg (normal shutoff: alpha=1, v=0)
//     idx  3 =  45 deg (rated BEP:      alpha=1, v=1 -> WH=0.50, WB=0.50)
//     idx  6 =  90 deg (locked rotor:   alpha=0, v=1 -> positive-flow head loss WH < 0)
//     idx 12 = 180 deg (reverse pump:   alpha=-1, v=0)
//     idx 15 = 225 deg (turbine zone:   alpha=-1, v=-1)
//
// Literature lineage (F12):
//   Modeled after the classic three-specific-speed Suter representation in:
//     - Wylie & Streeter, "Fluid Transients in Systems" (1993), Table 7-1
//       (Ns = 1800, 7600, 13500 US [RPM-GPM^0.5-ft^-0.75] == 35, 147, 261 SI),
//     - Chaudhry, "Applied Hydraulic Transients" (3rd ed., 2014), Appendix B
//       (Ns = 25, 147, 261 SI), and
//     - Thorley, "Fluid Transients in Pipeline Systems" (2nd ed., 2004), Ch. 4.
//   Values below are smooth 24-point representative curves normalized to BEP
//   (WH = 0.50, WB = 0.50 at 45 deg) with representative shutoff ratios
//   (1.35 radial, 1.65 mixed, 2.20 axial) and locked-rotor dissipation
//   WH(90 deg) = -0.25 / -0.20 / -0.15; for project-specific pumps, supply
//   NodeInput::pump_curve to override the rated normal-zone head curve.
//
// Radial Flow Pump (Ns ~ 1800 US / ~35 SI) Suter curves
const SuterTable SUTER_RADIAL = {
    // WH
    { 1.35, 1.15, 0.85, 0.50, 0.20, -0.05, -0.25, -0.50, -0.80, -1.20, -1.60, -2.00,
      -2.35, -1.80, -1.25, -0.50, -0.20, -0.05, 0.15, 0.35, 0.60, 0.85, 1.10, 1.25 },
    // WB
    { 0.35, 0.40, 0.46, 0.50, 0.50, 0.40, 0.20, -0.05, -0.30, -0.60, -0.90, -1.15,
      -1.35, -1.15, -0.90, -0.50, -0.25, -0.05, 0.10, 0.20, 0.25, 0.30, 0.32, 0.34 }
};

// Mixed Flow Pump (Ns ~ 3600 US / ~70 SI) Suter curves
const SuterTable SUTER_MIXED = {
    // WH
    { 1.65, 1.40, 1.00, 0.50, 0.20, -0.05, -0.20, -0.45, -0.75, -1.10, -1.45, -1.80,
      -2.15, -1.65, -1.15, -0.50, -0.20, -0.05, 0.18, 0.40, 0.68, 0.98, 1.30, 1.50 },
    // WB
    { 0.55, 0.52, 0.50, 0.50, 0.48, 0.38, 0.22, -0.02, -0.25, -0.50, -0.80, -1.05,
      -1.25, -1.05, -0.80, -0.50, -0.25, -0.05, 0.12, 0.25, 0.35, 0.42, 0.48, 0.52 }
};

// Axial Flow Pump (Ns ~ 7500 US / ~145 SI) Suter curves
const SuterTable SUTER_AXIAL = {
    // WH
    { 2.20, 1.80, 1.20, 0.50, 0.15, -0.05, -0.15, -0.35, -0.65, -0.95, -1.25, -1.55,
      -1.85, -1.45, -1.00, -0.50, -0.20, -0.05, 0.20, 0.45, 0.75, 1.10, 1.50, 1.90 },
    // WB
    { 0.85, 0.75, 0.60, 0.50, 0.42, 0.35, 0.25, 0.05, -0.15, -0.40, -0.65, -0.85,
      -1.05, -0.85, -0.65, -0.50, -0.25, -0.05, 0.15, 0.30, 0.45, 0.58, 0.70, 0.80 }
};

double computeCompressibleAirFlow(double Cd, double Area, double p1, double pr, double T1) {
    if (Cd <= 0.0 || Area <= 0.0 || p1 <= 0.0) return 0.0;
    
    constexpr double k = 1.4;
    constexpr double R = 1716.0;
    constexpr double pr_crit = 0.52828;
    
    double m_dot = 0.0;
    if (pr <= pr_crit) {
        // Sonic / Choked flow
        double factor = std::sqrt((k / R) * std::pow(2.0 / (k + 1.0), (k + 1.0) / (k - 1.0)));
        m_dot = Cd * Area * (p1 / std::sqrt(T1)) * factor;
    } else {
        // Subsonic flow
        double term = std::max(0.0, std::pow(pr, 2.0 / k) - std::pow(pr, (k + 1.0) / k));
        double factor = std::sqrt((2.0 * k) / (R * (k - 1.0))) * std::sqrt(term);
        m_dot = Cd * Area * (p1 / std::sqrt(T1)) * factor;
    }
    return m_dot;
}

} // namespace

// ── Public input API ──────────────────────────────────────────────────────────

void MOCSolver::add_node(const NodeInput& n)  { node_inputs_.push_back(n); }
void MOCSolver::add_pipe(const PipeInput& p)  { pipe_inputs_.push_back(p); }

void MOCSolver::clear() {
    node_inputs_.clear();
    pipe_inputs_.clear();
    valve_schedules_.clear();
    pump_schedules_.clear();
    demand_schedules_.clear();
    head_schedules_.clear();
    control_rules_.clear();
    control_rule_states_.clear();
}

void MOCSolver::add_control_rule(const ControlRuleInput& rule) {
    control_rules_.push_back(rule);
}

void MOCSolver::clear_control_rules() {
    control_rules_.clear();
    control_rule_states_.clear();
}

void MOCSolver::set_max_segments_per_pipe(int max_segments) {
    if (max_segments < 0) {
        throw std::invalid_argument("max_segments_per_pipe must be >= 0 (0 = uncapped)");
    }
    max_segments_per_pipe_ = max_segments;
}

void MOCSolver::set_max_wave_speed_distortion(double max_fraction) {
    if (max_fraction < 0.0) {
        max_wave_speed_distortion_ = -1.0;
        return;
    }
    if (max_fraction > 1.0) {
        throw std::invalid_argument(
            "max_wave_speed_distortion must be in [0, 1] as a fraction, or negative to disable");
    }
    max_wave_speed_distortion_ = max_fraction;
}

void MOCSolver::set_wave_speed_distortion_action(WaveSpeedDistortionAction action) {
    wave_speed_distortion_action_ = action;
}

void MOCSolver::enforceWaveSpeedDistortionPolicy() {
    grid_distortion_warning_.clear();
    if (max_wave_speed_distortion_ < 0.0) {
        return;
    }

    std::ostringstream msg;
    bool any = false;
    for (const auto& pi : pipe_inputs_) {
        auto pit = pipe_idx_map_.find(pi.id);
        if (pit == pipe_idx_map_.end()) continue;
        const PipeState& ps = pipes_[pit->second];
        const double a_design = ps.a_wave_design;
        const double a_adj = ps.a_wave;
        const double distortion_frac = (a_design > 1e-9)
            ? std::abs(a_adj - a_design) / a_design
            : 0.0;
        if (distortion_frac <= max_wave_speed_distortion_ + 1e-12) {
            continue;
        }
        if (any) {
            msg << "; ";
        }
        any = true;
        msg << "pipe '" << pi.id << "' wave-speed distortion "
            << (distortion_frac * 100.0) << "% exceeds limit "
            << (max_wave_speed_distortion_ * 100.0) << "% "
            << "(design=" << a_design << " ft/s, adjusted=" << a_adj << " ft/s)";
    }
    if (!any) {
        return;
    }

    const std::string text = "Wave-speed distortion limit exceeded: " + msg.str();
    if (wave_speed_distortion_action_ == WaveSpeedDistortionAction::Error) {
        throw std::runtime_error(text);
    }
    grid_distortion_warning_ = text;
}

GridReport MOCSolver::buildGridReport() const {
    GridReport report;
    report.dt_s = dt_;
    for (const auto& pi : pipe_inputs_) {
        auto pit = pipe_idx_map_.find(pi.id);
        if (pit == pipe_idx_map_.end()) {
            continue;
        }
        const PipeState& ps = pipes_[pit->second];
        const double a_design = ps.a_wave_design;
        const double a_adj = ps.a_wave;
        const double distortion = (a_design > 1e-9)
            ? std::abs(a_adj - a_design) / a_design * 100.0
            : 0.0;
        const int num_segments = ps.num_nodes - 1;
        const double dx = (num_segments > 0) ? ps.L / static_cast<double>(num_segments) : ps.L;
        const double courant = (dx > 1e-12) ? (a_adj * dt_) / dx : 0.0;

        report.pipe_length_ft[pi.id] = pi.length;
        report.pipe_wave_speed_design_fps[pi.id] = a_design;
        report.pipe_wave_speed_adjusted_fps[pi.id] = a_adj;
        report.pipe_distortion_pct[pi.id] = distortion;
        report.pipe_num_segments[pi.id] = num_segments;
        report.pipe_dx_ft[pi.id] = dx;
        report.pipe_courant_number[pi.id] = courant;
        if (!ps.interior_dvcm_indices.empty()) {
            report.pipe_interior_dvcm_grid_indices[pi.id] = ps.interior_dvcm_indices;
        }
    }
    return report;
}

void MOCSolver::populateGridScaling(SimResults& results) const {
    const GridReport report = buildGridReport();
    results.pipe_wave_speed_design_fps = report.pipe_wave_speed_design_fps;
    results.pipe_wave_speed_adjusted_fps = report.pipe_wave_speed_adjusted_fps;
    results.pipe_distortion_pct = report.pipe_distortion_pct;
    results.pipe_courant_number = report.pipe_courant_number;
    results.pipe_num_segments = report.pipe_num_segments;
    results.pipe_interior_dvcm_grid_indices = report.pipe_interior_dvcm_grid_indices;
}

GridReport MOCSolver::get_grid_report(double dt) {
    if (dt <= 0.0) {
        throw std::invalid_argument("dt must be positive");
    }
    dt_ = dt;
    grid_distortion_warning_.clear();
    standpipe_warnings_.clear();
    steady_head_warnings_.clear();
    initGrid();
    GridReport report = buildGridReport();
    enforceWaveSpeedDistortionPolicy();
    report.distortion_warning = grid_distortion_warning_;
    report.distortion_limit_exceeded = !grid_distortion_warning_.empty();
    return report;
}

double MOCSolver::atmospheric_head_ft_at_elevation(double elev_ft) {
    // US Standard Atmosphere barometric formula: sea level = 33.90 ft, 5,000 ft = 28.21 ft.
    const double term = std::clamp(1.0 - 6.8756e-6 * elev_ft, 0.1, 1.5);
    return 33.90 * std::pow(term, 5.2559);
}

double MOCSolver::vapor_pressure_psig_at_elevation(double elev_ft, double temp_f) {
    const double temp_c = (temp_f - 32.0) * (5.0 / 9.0);
    const double p_vap_mmhg = std::pow(10.0, 8.07131 - 1730.63 / (233.426 + temp_c));
    const double p_vap_psia = p_vap_mmhg * 0.0193368;
    const double p_atm_psia = atmospheric_head_ft_at_elevation(elev_ft) / PSI_TO_FT_EXACT;
    return p_vap_psia - p_atm_psia;
}

void MOCSolver::set_site_elevation(double elev_ft) {
    site_elevation_ft_ = elev_ft;
    atmospheric_head_ft_ = atmospheric_head_ft_at_elevation(elev_ft);
}

double MOCSolver::get_pipe_friction_factor(const std::string& pipe_id) const {
    auto it = pipe_idx_map_.find(pipe_id);
    if (it == pipe_idx_map_.end()) {
        throw std::invalid_argument("Unknown pipe id '" + pipe_id + "'");
    }
    return pipes_[it->second].f;
}

double MOCSolver::get_pipe_vb_b_star(const std::string& pipe_id) const {
    auto it = pipe_idx_map_.find(pipe_id);
    if (it == pipe_idx_map_.end()) {
        throw std::invalid_argument("Unknown pipe id '" + pipe_id + "'");
    }
    return pipes_[it->second].vb_b_star;
}

double MOCSolver::get_standpipe_level(const std::string& id) const {
    auto it = node_idx_map_.find(id);
    if (it == node_idx_map_.end()) {
        throw std::invalid_argument("Unknown node id '" + id + "'");
    }
    return nodes_[it->second].surge_level_ft;
}

double MOCSolver::portHeadFt(const DevicePort& dp) const {
    const auto& ps = pipes_[dp.pipe_idx];
    return dp.is_pipe_end ? ps.H.back() : ps.H.front();
}

double MOCSolver::get_node_head(const std::string& id) const {
    auto it = node_idx_map_.find(id);
    if (it == node_idx_map_.end()) {
        throw std::invalid_argument("Node not found: " + id);
    }
    return get_node_head_by_idx(it->second);
}

double MOCSolver::get_node_pressure(const std::string& id) const {
    auto it = node_idx_map_.find(id);
    if (it == node_idx_map_.end()) {
        throw std::invalid_argument("Node not found: " + id);
    }
    const auto& ns = nodes_[it->second];
    return (get_node_head_by_idx(it->second) - ns.input.elevation) / psi_to_ft_;
}

double MOCSolver::get_node_head_by_idx(int idx) const {
    const auto& ns = nodes_[idx];
    const auto& n = ns.input;
    if (ns.has_resolved_ports && ns.up_port.pipe_idx >= 0) {
        if ((n.type == NodeType::PRV || n.type == NodeType::PBV) && ns.dn_port.pipe_idx >= 0) {
            return portHeadFt(ns.dn_port);
        }
        return portHeadFt(ns.up_port);
    }
    if (!ns.inflow_pipes.empty()) {
        return pipes_[ns.inflow_pipes[0]].H.back();
    } else if (!ns.outflow_pipes.empty()) {
        return pipes_[ns.outflow_pipes[0]].H.front();
    }
    return getInitialHead(ns);
}

double MOCSolver::get_node_pressure_by_idx(int idx) const {
    const auto& ns = nodes_[idx];
    return (get_node_head_by_idx(idx) - ns.input.elevation) / psi_to_ft_;
}

double MOCSolver::get_node_gas_volume(const std::string& id) const {
    auto it = node_idx_map_.find(id);
    if (it == node_idx_map_.end()) {
        throw std::invalid_argument("Node not found: " + id);
    }
    return nodes_[it->second].gas_volume_ft3;
}

double MOCSolver::get_node_tank_flow_gpm(const std::string& id) const {
    auto it = node_idx_map_.find(id);
    if (it == node_idx_map_.end()) {
        throw std::invalid_argument("Node not found: " + id);
    }
    return nodes_[it->second].tank_flow_gpm;
}

void MOCSolver::set_valve_setting(const std::string& id, double pct) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_valve_setting()");
    requireNodeType(node_input, id, "set_valve_setting()", {NodeType::Valve, NodeType::Turbine, NodeType::PRV, NodeType::PSV, NodeType::PBV}, "Valve, Turbine, PRV, PSV, or PBV");
    node_input.current_setting = pct;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.current_setting = pct;
}

void MOCSolver::set_node_type(const std::string& id, const std::string& type_str) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_node_type()");
    NodeType new_type = parseNodeType(type_str);
    node_input.type = new_type;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end()) {
        nodes_[it->second].input.type = new_type;
    }
}

void MOCSolver::set_pump_speed(const std::string& id, double pct) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_pump_speed()");
    requireNodeType(node_input, id, "set_pump_speed()", {NodeType::Pump}, "Pump");
    node_input.current_speed = pct;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end()) {
        nodes_[it->second].input.current_speed = pct;
        nodes_[it->second].command_speed = pct;
    }
}

void MOCSolver::set_pump_command_speed(const std::string& id, double pct) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_pump_command_speed()");
    requireNodeType(node_input, id, "set_pump_command_speed()", {NodeType::Pump}, "Pump");
    node_input.current_speed = pct;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end()) {
        nodes_[it->second].command_speed = pct;
    }
}

void MOCSolver::set_pump_power(const std::string& id, bool has_power) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_pump_power()");
    requireNodeType(node_input, id, "set_pump_power()", {NodeType::Pump, NodeType::Turbine}, "Pump or Turbine");
    node_input.has_power = has_power;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.has_power = has_power;
}

void MOCSolver::set_pump_curve(const std::string& id, const std::vector<std::pair<double, double>>& curve) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_pump_curve()");
    requireNodeType(node_input, id, "set_pump_curve()", {NodeType::Pump}, "Pump");
    node_input.pump_curve = curve;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.pump_curve = curve;
}

void MOCSolver::clear_pump_curve(const std::string& id) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "clear_pump_curve()");
    requireNodeType(node_input, id, "clear_pump_curve()", {NodeType::Pump}, "Pump");
    node_input.pump_curve.clear();
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end()) {
        nodes_[it->second].input.pump_curve.clear();
        nodes_[it->second].has_custom_pump_curve = false;
    }
}

void MOCSolver::add_pump_curve_point(const std::string& id, double flow_gpm, double head_ft) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "add_pump_curve_point()");
    requireNodeType(node_input, id, "add_pump_curve_point()", {NodeType::Pump}, "Pump");
    node_input.pump_curve.emplace_back(flow_gpm, head_ft);
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.pump_curve.emplace_back(flow_gpm, head_ft);
}

void MOCSolver::set_node_demand(const std::string& id, double demand_gpm) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_node_demand()");
    requireNodeType(
        node_input,
        id,
        "set_node_demand()",
        {NodeType::Junction, NodeType::InflowNode, NodeType::OutflowNode},
        "Junction, InflowNode, or OutflowNode");
    node_input.demand = demand_gpm;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.demand = demand_gpm;
}

void MOCSolver::set_node_head(const std::string& id, double head_ft) {
    auto& node_input = requireNodeInputMutable(node_inputs_, id, "set_node_head()");
    requireNodeType(node_input, id, "set_node_head()", {NodeType::Tank, NodeType::PressureBoundary}, "Tank or PressureBoundary");
    node_input.head = head_ft;
    auto it = node_idx_map_.find(id);
    if (it != node_idx_map_.end())
        nodes_[it->second].input.head = head_ft;
}

void MOCSolver::set_valve_schedule(const std::string& id,
                                   const std::vector<std::pair<double,double>>& schedule) {
    const auto& node_input = requireNodeInput(node_inputs_, id, "set_valve_schedule()");
    requireNodeType(node_input, id, "set_valve_schedule()", {NodeType::Valve, NodeType::Turbine}, "Valve or Turbine");
    validateSchedule(schedule, "set_valve_schedule()");
    valve_schedules_[id] = schedule;
}

void MOCSolver::set_pump_schedule(const std::string& id,
                                  const std::vector<std::pair<double,double>>& schedule) {
    const auto& node_input = requireNodeInput(node_inputs_, id, "set_pump_schedule()");
    requireNodeType(node_input, id, "set_pump_schedule()", {NodeType::Pump}, "Pump");
    validateSchedule(schedule, "set_pump_schedule()");
    pump_schedules_[id] = schedule;
}

void MOCSolver::set_demand_schedule(const std::string& id,
                                    const std::vector<std::pair<double,double>>& schedule) {
    const auto& node_input = requireNodeInput(node_inputs_, id, "set_demand_schedule()");
    requireNodeType(
        node_input,
        id,
        "set_demand_schedule()",
        {NodeType::Junction, NodeType::InflowNode, NodeType::OutflowNode},
        "Junction, InflowNode, or OutflowNode");
    validateSchedule(schedule, "set_demand_schedule()");
    demand_schedules_[id] = schedule;
}

void MOCSolver::set_head_schedule(const std::string& id,
                                  const std::vector<std::pair<double,double>>& schedule) {
    const auto& node_input = requireNodeInput(node_inputs_, id, "set_head_schedule()");
    requireNodeType(node_input, id, "set_head_schedule()", {NodeType::Tank, NodeType::PressureBoundary}, "Tank or PressureBoundary");
    validateSchedule(schedule, "set_head_schedule()");
    head_schedules_[id] = schedule;
}

// Linear interpolation helper for a (time, pct_open) schedule.
static double interpSchedule(
        const std::vector<std::pair<double,double>>& sched, double t) {
    if (sched.empty())              return 100.0;
    if (t <= sched.front().first)   return sched.front().second;
    if (t >= sched.back().first)    return sched.back().second;
    // Binary search for the bracketing interval.
    auto it = std::lower_bound(sched.begin(), sched.end(), t,
        [](const std::pair<double,double>& p, double v) { return p.first < v; });
    auto prev = std::prev(it);
    const double t0 = prev->first, t1 = it->first;
    const double frac = (t1 > t0) ? (t - t0) / (t1 - t0) : 1.0;
    return prev->second + (it->second - prev->second) * frac;
}

// ── Initial head for fixed-head / free-surface nodes ─────────────────────────

double MOCSolver::getInitialHead(const NodeState& ns) const {
    const auto& n = ns.input;
    switch (n.type) {
        case NodeType::Tank:
            // Use the imported piezometric head directly. EPANET loaders seed
            // Tank::head to elevation + initial level, while NodeInput::level
            // remains a legacy percentage field that may not reflect the
            // actual operating point.
            return n.head;
        case NodeType::PressureBoundary:
            return n.head;
        case NodeType::AirValve:
            // Closed at steady state; use the imported/assigned pipeline head.
            return n.head;
        case NodeType::Standpipe:
            return ns.surge_level_ft;
        case NodeType::HydropneumaticTank:
            // During initGrid the pipeline head at the connection == n.head
            // (steady state: no orifice pressure drop).
            return n.head;
        case NodeType::SurgeReliefValve:
        case NodeType::SurgeAnticipationValve:
            return n.head;
        default:
            // For Junction / InflowNode / OutflowNode the user supplies the
            // initial piezometric head via NodeInput::head (ft HGL, not psi).
            // Default is 100 ft; for accurate ICs supply the EPANET value.
            return n.head;
    }
}

// ── Grid initialization ───────────────────────────────────────────────────────

void MOCSolver::initGrid() {
    pipes_.clear();
    nodes_.clear();
    node_idx_map_.clear();
    pipe_idx_map_.clear();
    node_inflow_pipes_.clear();
    node_outflow_pipes_.clear();

    for (const auto& ni : node_inputs_) {
        node_inflow_pipes_ .emplace(ni.id, std::vector<int>{});
        node_outflow_pipes_.emplace(ni.id, std::vector<int>{});
    }

    // Build node state vector and lookup map
    nodes_.reserve(node_inputs_.size());
    for (int i = 0; i < static_cast<int>(node_inputs_.size()); ++i) {
        NodeState ns;
        ns.input = node_inputs_[i];
        const bool is_pipe_sized_device =
            ns.input.type == NodeType::Valve || ns.input.type == NodeType::PRV ||
            ns.input.type == NodeType::PSV || ns.input.type == NodeType::PBV;
        if (ns.input.diameter == 0.0) {
            // Unspecified diameter: non-pipe-sized devices default to 8.0 in;
            // pipe-sized valves/turbines inherit connected pipe diameter in resolveDevicePorts() (F9).
            if (!is_pipe_sized_device) {
                ns.input.diameter = 8.0;
            }
        } else if (ns.input.diameter < 0.0) {
            ns.input.diameter = 1e-2;
        }
        if (ns.input.air_release_diameter <= 0.0) {
            ns.input.air_release_diameter = 1e-2;
        }
        if (ns.input.type == NodeType::Pump || ns.input.type == NodeType::Turbine) {
            if (ns.input.design_head <= 0.0) ns.input.design_head = 50.0;
            if (ns.input.design_flow <= 0.0) ns.input.design_flow = 100.0;
        }
        ns.air_loss_rate_gpm = 0.0;
        ns.air_cumulative_loss_gal = 0.0;
        ns.gas_pressure_psi = 0.0;
        ns.tank_flow_gpm = 0.0;
        if (ns.input.type == NodeType::Pump || ns.input.type == NodeType::Turbine)
            ns.command_speed = ns.input.current_speed;
        if (ns.input.type == NodeType::Standpipe) {
            ns.surge_level_ft = std::max(ns.input.elevation, ns.input.head);
            ns.standpipe_drained = false;
            ns.standpipe_overflowed = false;
            if (ns.input.tank_area <= 0.0) {
                ns.input.tank_area = 1e-4;
            }
        }
        if (ns.input.type == NodeType::HydropneumaticTank) {
            // Compute and store the polytropic gas constant:
            //   C = H_g_abs * V_g^n
            // At steady state there is no orifice flow, so H_P = H_tank:
            //   H_g_abs = (H_P_0 - elevation) + H_atm
            const double H_ATM_FT = atmospheric_head_ft_;
            ns.gas_volume_ft3 = ns.input.gas_volume;
            const double H_g_abs0 = (ns.input.head - ns.input.elevation) + H_ATM_FT;
            ns.gas_constant = H_g_abs0 *
                std::pow(std::max(ns.gas_volume_ft3, 1e-9), ns.input.polytropic_n);
        }
        if (ns.input.type == NodeType::AirValve) {
            // Air valves start closed in the loaded steady-state operating
            // point when head is at or above the vent back pressure. A
            // pre-existing pocket is active at t=0 only if the initial head
            // is below that, where the vent cannot let it out.
            const double H_ATM_FT = atmospheric_head_ft_;
            const double H_vent = ns.input.elevation + std::max(0.0, ns.input.air_release_head);
            if (ns.input.head < H_vent - 1e-6 && ns.input.gas_volume > 1e-6) {
                ns.gas_volume_ft3 = ns.input.gas_volume;
                // Below the valve's elevation: open air. Above it (back pressure only): the initial head.
                const double p0 = RHO_WATER_G * H_ATM_FT;
                ns.gas_constant = (p0 * ns.gas_volume_ft3) / (R_AIR * T_ATM_R);
                const double gauge_ft = ns.input.head - ns.input.elevation;
                if (gauge_ft > 0.0) {
                    ns.gas_constant *= std::pow((H_ATM_FT + gauge_ft) / H_ATM_FT,
                                                1.0 / std::max(1.0, ns.input.air_polytropic_n));
                }
            } else {
                ns.gas_volume_ft3 = 0.0;
                ns.gas_constant = 0.0;
            }
        }
        if (ns.input.type == NodeType::SurgeReliefValve ||
            ns.input.type == NodeType::SurgeAnticipationValve) {
            ns.valve_position = 0.0; // Starts closed
            ns.sav_hold_remaining_s = 0.0;
            ns.sav_low_latched = false;
        }
        ns.pdd_ref_head_drop_ft = std::max(0.0, getInitialHead(ns) - ns.input.elevation);
        if (ns.input.type == NodeType::Pump) {
            if (ns.input.pump_curve.size() >= 2) {
                std::vector<std::pair<double, double>> pts = ns.input.pump_curve;
                std::sort(pts.begin(), pts.end(), [](const auto& a, const auto& b) {
                    return a.first < b.first;
                });
                std::vector<std::pair<double, double>> dedup;
                dedup.reserve(pts.size());
                for (const auto& pt : pts) {
                    if (pt.first < -1e-9 || !std::isfinite(pt.first) || !std::isfinite(pt.second)) {
                        continue;
                    }
                    const double q_clean = std::max(0.0, pt.first);
                    if (!dedup.empty() && std::abs(dedup.back().first - q_clean) <= 1e-6) {
                        dedup.back().second = pt.second;
                    } else {
                        dedup.emplace_back(q_clean, pt.second);
                    }
                }
                if (dedup.size() >= 2 && dedup.front().second > 1e-6) {
                    ns.sorted_pump_curve = dedup;
                    ns.has_custom_pump_curve = true;
                    const auto& mid_pt = dedup[dedup.size() / 2];
                    if (ns.input.design_flow <= 0.0 || ns.input.design_head <= 0.0) {
                        ns.input.design_flow = std::max(1.0, mid_pt.first);
                        ns.input.design_head = std::max(1.0, mid_pt.second);
                    }
                    const double Q_D = std::max(1.0, ns.input.design_flow);

                    // EPANET 3-point power-law curve: H(Q) = A - B * Q^C when Q0 == 0 and H0 > H1 > H2 >= 0
                    if (dedup.size() == 3 &&
                        dedup[0].first <= 1e-6 &&
                        dedup[1].first > 1e-6 &&
                        dedup[2].first > dedup[1].first + 1e-6 &&
                        dedup[0].second > dedup[1].second + 1e-6 &&
                        dedup[1].second > dedup[2].second + 1e-6 &&
                        dedup[2].second >= 0.0) {
                        const double A = dedup[0].second;
                        const double ratio_h = (A - dedup[2].second) / (A - dedup[1].second);
                        const double ratio_q = dedup[2].first / dedup[1].first;
                        const double C = std::clamp(std::log(ratio_h) / std::log(ratio_q), 0.05, 10.0);
                        const double B = (A - dedup[1].second) / std::pow(dedup[1].first, C);
                        ns.custom_pump_power_law = true;
                        ns.pump_curve_a = A;
                        ns.pump_curve_b = B;
                        ns.pump_curve_c = C;
                        ns.pump_runout_q_gpm = (B > 1e-12) ? std::pow(A / B, 1.0 / C) : (2.0 * dedup[2].first);
                    } else {
                        ns.custom_pump_power_law = false;
                        // Shutoff head at Q = 0
                        if (dedup[0].first <= 1e-6) {
                            ns.pump_curve_a = dedup[0].second;
                        } else {
                            const double dq = dedup[1].first - dedup[0].first;
                            const double slope0 = (dq > 1e-9) ? (dedup[1].second - dedup[0].second) / dq : 0.0;
                            ns.pump_curve_a = std::max(dedup[0].second, dedup[0].second - slope0 * dedup[0].first);
                        }
                        // Runout flow where H_rated(Q) = 0
                        double q_runout = 2.0 * dedup.back().first;
                        bool found_zero = false;
                        for (std::size_t k = 1; k < dedup.size(); ++k) {
                            if (dedup[k].second <= 0.0 && dedup[k - 1].second > 0.0) {
                                const double dh = dedup[k - 1].second - dedup[k].second;
                                const double frac = (dh > 1e-12) ? (dedup[k - 1].second / dh) : 1.0;
                                q_runout = dedup[k - 1].first + frac * (dedup[k].first - dedup[k - 1].first);
                                found_zero = true;
                                break;
                            }
                        }
                        if (!found_zero) {
                            const std::size_t m_sz = dedup.size();
                            const double dq_last = dedup[m_sz - 1].first - dedup[m_sz - 2].first;
                            const double dh_last = dedup[m_sz - 2].second - dedup[m_sz - 1].second;
                            if (dq_last > 1e-9 && dh_last > 1e-9) {
                                q_runout = dedup[m_sz - 1].first + dedup[m_sz - 1].second * (dq_last / dh_last);
                            } else {
                                q_runout = std::max(dedup.back().first * 1.5, 2.0 * Q_D);
                            }
                        }
                        ns.pump_runout_q_gpm = std::max(dedup[0].first + 1e-3, q_runout);
                    }
                    ns.pump_theta_runout = std::clamp(
                        std::atan2(ns.pump_runout_q_gpm / Q_D, 1.0),
                        0.05,
                        (M_PI_ / 2.0) - 1e-4);
                }
            }
            double q_d = ns.input.design_flow;
            double h_d = ns.input.design_head;
            double eff = std::max(0.01, ns.input.efficiency);
            double rpm = std::max(1.0, ns.input.speed_rpm);
            double bhp_d = (q_d * h_d) / (3960.0 * eff);
            ns.rated_torque_ftlb = (5252.0 * bhp_d) / rpm;
        }
        if (ns.input.type == NodeType::Turbine) {
            double q_d = ns.input.design_flow;
            double h_d = ns.input.design_head;
            double eff = std::max(0.01, ns.input.efficiency);
            double rpm = std::max(1.0, ns.input.speed_rpm);
            double bhp_d = (q_d * h_d * eff) / 3960.0;
            ns.rated_torque_ftlb = (5252.0 * bhp_d) / rpm;
        }
        nodes_.push_back(std::move(ns));
        node_idx_map_[node_inputs_[i].id] = i;
    }

    // Build pipe state vector
    pipes_.reserve(pipe_inputs_.size());
    for (int i = 0; i < static_cast<int>(pipe_inputs_.size()); ++i) {
        const auto& p = pipe_inputs_[i];
        PipeState ps;
        ps.from_id = p.from_node;
        ps.to_id   = p.to_node;
        ps.L       = p.length;

        const double d_in = std::max(p.diameter, 1e-2);
        const double flow_gpm_sanitized = (p.diameter <= 0.0) ? 0.0 : p.flow_gpm;
        const double diam_ft = d_in / 12.0;
        ps.D    = diam_ft;
        ps.area = M_PI_ * (diam_ft / 2.0) * (diam_ft / 2.0);

        // ── Wave speed (Joukowsky / Korteweg formula) ──────────────────────
        // a = a₀ / sqrt(1 + (K/E)·(D/e)·c)
        //   a₀ = 4860 ft/s (rigid-water acoustic speed)
        //   K  = 319 000 psi (bulk modulus of water)
        //   c  = 1 − ν²  (anchored pipe restraint factor)
        double wave_speed = 4000.0; // ft/s  default (rigid pipe approximation)
        if (p.youngs_modulus > 0.0) {
            const double K  = 319000.0;          // psi
            const double c  = 1.0 - p.poissons_ratio * p.poissons_ratio;
            const double a0 = 4860.0;            // ft/s
            const double t_in = std::max(p.wall_thickness, 1e-2);
            wave_speed = a0 / std::sqrt(
                1.0 + (K / p.youngs_modulus) * (d_in / t_in) * c);
        }

        // ── Courant condition: Cr = a·dt/dx = 1 ───────────────────────────
        const double dx_target = wave_speed * dt_;
        int num_segs;
        if (interpolation_mode_) {
            num_segs = static_cast<int>(std::floor(p.length / dx_target));
            if (max_segments_per_pipe_ > 0) {
                num_segs = std::min(num_segs, max_segments_per_pipe_);
            }
            if (num_segs < 1) {
                num_segs = 1;
                ps.a_wave = p.length / dt_; // slow down wave speed to match Cr = 1.0 with 1 segment
            } else {
                ps.a_wave = wave_speed; // keep design wave speed
            }
        } else {
            num_segs = std::max(1, static_cast<int>(std::round(p.length / dx_target)));
            if (max_segments_per_pipe_ > 0) {
                num_segs = std::min(num_segs, max_segments_per_pipe_);
                num_segs = std::max(num_segs, 2);
            }
            ps.a_wave = (p.length / num_segs) / dt_; // adjusted wave speed
        }
        ps.a_wave_design = wave_speed;
        ps.num_nodes = num_segs + 1;
        ps.k_minor   = std::max(0.0, p.minor_loss) / num_segs;

        // ── Steady Darcy-Weisbach friction factor (H-W, D-W, or C-M) ──────
        const double Q_cfs     = flow_gpm_sanitized * GPM_TO_CFS;
        const double vel_init  = (ps.area > 1e-9) ? Q_cfs / ps.area : 0.0;
        const double f_calc    = computeDarcyFrictionFactor(p, ps.D, ps.area, vel_init, 0.02);
        ps.f = std::max(0.001, std::min(f_calc, 0.5));
        double Hf_pipe_fric = 0.0;
        if (std::abs(vel_init) > 1e-4) {
            Hf_pipe_fric = ps.f * (p.length / ps.D) * (vel_init * vel_init) / (2.0 * G_FT_S2);
        }
        if (p.friction_formula == FrictionFormula::HazenWilliams) {
            const double safe_c = std::max(p.roughness, 1e-4);
            ps.hw_f_coeff = (10.44 * ps.D * 2.0 * G_FT_S2 * std::pow(ps.area / GPM_TO_CFS, 1.852))
                          / (std::pow(safe_c, 1.852) * std::pow(d_in, 4.871));
        } else {
            ps.hw_f_coeff = 0.0;
        }
        const double Hf_minor = std::max(0.0, p.minor_loss) * vel_init * vel_init / (2.0 * G_FT_S2);
        const double Hf_pipe = Hf_pipe_fric + Hf_minor;

        // ── Initial heads at pipe endpoints ───────────────────────────────
        double H_from = 100.0, H_to = 100.0;
        {
            auto fit = node_idx_map_.find(p.from_node);
            auto tit = node_idx_map_.find(p.to_node);
            if (fit != node_idx_map_.end()) H_from = getInitialHead(nodes_[fit->second]);
            if (tit != node_idx_map_.end()) H_to   = getInitialHead(nodes_[tit->second]);
        }

        // Determine which endpoints have a user-specified (fixed) piezometric
        // head vs. which are junction / inline-device nodes whose head must be
        // inferred from friction head loss.
        //
        // "Fixed-head" sources: Tank, PressureBoundary, Standpipe.
        // Everything else (Junction, Valve, Pump, Turbine, In/OutflowNode)
        // is treated as an inferred endpoint.
        auto is_fixed_head = [](NodeType t) {
            return t == NodeType::Tank || t == NodeType::PressureBoundary ||
                   t == NodeType::Standpipe || t == NodeType::HydropneumaticTank;
        };
        bool from_fixed = false, to_fixed = false;
        {
            auto fit = node_idx_map_.find(p.from_node);
            auto tit = node_idx_map_.find(p.to_node);
            if (fit != node_idx_map_.end()) from_fixed = is_fixed_head(nodes_[fit->second].input.type);
            if (tit != node_idx_map_.end()) to_fixed   = is_fixed_head(nodes_[tit->second].input.type);
        }

        const double sgn = (flow_gpm_sanitized >= 0.0) ? 1.0 : -1.0;
        double H_start = H_from, H_end = H_to;
        if (from_fixed && !to_fixed) {
            // Upstream reservoir drives; downstream head is friction-derived.
            H_start = H_from;
            H_end   = H_from - Hf_pipe * sgn;
        } else if (!from_fixed && to_fixed) {
            // Downstream reservoir drives; upstream head is friction-derived.
            H_end   = H_to;
            H_start = H_to + Hf_pipe * sgn;
        } else {
            // Both fixed (use exact endpoint heads) or both inferred (use
            // user-supplied heads from NodeInput::head with friction split).
            H_start = H_from;
            H_end   = H_to;

            // Special case: if one endpoint is a Valve or Pump, the stored
            // node head equals the upstream-face pressure (same as the
            // upstream junction head), NOT the downstream-face pressure.
            // Start from the NON-device endpoint head and add the pipe's own
            // friction loss, so that no spurious wave is generated at t = 0.
            // (Until 2026-12 these pipes started flat at the non-device head,
            // which left a long pipe out of balance by its whole friction loss:
            // 133 ft on a 2,433 ft main between two open valves in TSNet's Tnet3.)
            //   Pipe leaving a device (FROM-node): H_start = H_to + Hf.
            //   Pipe entering a device (TO-node):  H_end   = H_from - Hf.
            {
                auto fit2 = node_idx_map_.find(p.from_node);
                auto tit2 = node_idx_map_.find(p.to_node);
                auto is_device = [&](int node_idx) {
                    const auto& inp = nodes_[node_idx].input;
                    const NodeType t = inp.type;
                    if ((t == NodeType::SurgeReliefValve || t == NodeType::SurgeAnticipationValve) &&
                        inp.set_head <= 0.0) {
                        // Legacy SRV input stored trigger head in NodeInput::head rather
                        // than hydraulic head; infer pipe endpoint from the neighbor.
                        return true;
                    }
                    return t == NodeType::Valve || t == NodeType::CheckValve ||
                           t == NodeType::Pump || t == NodeType::PRV ||
                           t == NodeType::PSV || t == NodeType::PBV;
                };
                bool from_is_device = (fit2 != node_idx_map_.end()) &&
                                       is_device(fit2->second);
                bool to_is_device   = (tit2 != node_idx_map_.end()) &&
                                       is_device(tit2->second);

                if (from_is_device && !to_fixed) {
                    H_start = H_to + Hf_pipe * sgn;
                } else if (to_is_device && !from_fixed) {
                    H_end = H_from - Hf_pipe * sgn;
                } else if (!from_is_device && !to_is_device && std::abs(vel_init) > 1e-6) {
                    // F13: Warn when supplied steady endpoint heads disagree with computed friction loss by > 0.5 ft.
                    const double residual_ft = std::abs((H_start - H_end) - Hf_pipe * sgn);
                    if (residual_ft > 0.5) {
                        std::ostringstream oss;
                        oss << "Pipe '" << p.id << "' initial heads ("
                            << H_start << " -> " << H_end
                            << " ft) differ from computed steady friction loss ("
                            << (Hf_pipe * sgn) << " ft) by " << residual_ft
                            << " ft (> 0.5 ft); initial flow may drift.";
                        steady_head_warnings_.push_back(oss.str());
                    }
                }
            }
        }

        buildPipeGridElevations(ps, p);
        initializePipeSegmentStates(ps);
        buildInteriorDvcmIndices(ps, p);

        // ── Linear HGL + uniform velocity initial condition ───────────────
        ps.H.resize(ps.num_nodes);
        ps.V.resize(ps.num_nodes, vel_init);
        ps.V_filtered.resize(ps.num_nodes, vel_init); // filter starts at steady state
        ps.V_prev.resize(ps.num_nodes, vel_init);
        for (int j = 0; j < ps.num_nodes; ++j) {
            const double t_frac = (ps.num_nodes > 1)
                ? static_cast<double>(j) / (ps.num_nodes - 1) : 0.0;
            ps.H[j] = H_start + (H_end - H_start) * t_frac;
        }
        ps.min_H = ps.H;
        ps.max_H = ps.H;

        pipe_idx_map_[p.id] = i;
        pipes_.push_back(std::move(ps));
    }

    // Build O(1) adjacency maps (used every time step)
    for (int i = 0; i < static_cast<int>(pipes_.size()); ++i) {
        node_outflow_pipes_[pipes_[i].from_id].push_back(i); // pipe leaves from_node
        node_inflow_pipes_ [pipes_[i].to_id  ].push_back(i); // pipe arrives at to_node
    }

    // Initialize control rule states
    control_rule_states_.clear();
    control_rule_states_.reserve(control_rules_.size());
    t_now_ = 0.0;

    for (const auto& rule : control_rules_) {
        ControlRuleState state;
        state.input = rule;
        state.integral_error = 0.0;
        state.previous_error = 0.0;
        state.has_prev_error = false;

        auto p_it = node_idx_map_.find(rule.monitored_node);
        auto v_it = node_idx_map_.find(rule.controlled_node);

        // Resolve and cache indices for speed
        auto mon_pipe_it = pipe_idx_map_.find(rule.monitored_pipe);
        state.monitored_pipe_idx = (mon_pipe_it != pipe_idx_map_.end()) ? mon_pipe_it->second : -1;
        state.monitored_node_idx = (p_it != node_idx_map_.end()) ? p_it->second : -1;
        state.action_node_idx = (v_it != node_idx_map_.end()) ? v_it->second : -1;

        if (rule.type == ControlType::PCV) {
            bool pump_on = false;
            if (p_it != node_idx_map_.end() && nodes_[p_it->second].input.type == NodeType::Pump) {
                pump_on = nodes_[p_it->second].command_speed > 0.0;
            }
            bool valve_open = false;
            if (v_it != node_idx_map_.end()) {
                valve_open = nodes_[v_it->second].input.current_setting > 0.0;
            }
            if (pump_on && valve_open) {
                state.pcv_phase = "running";
            } else if (!pump_on && !valve_open) {
                state.pcv_phase = "idle";
            } else if (pump_on && !valve_open) {
                state.pcv_phase = "opening";
                state.pcv_timer = 0.0;
            } else {
                state.pcv_phase = "closing";
                state.pcv_timer = 0.0;
            }
        }

        if (rule.type == ControlType::PID && rule.ki != 0.0) {
            double initial_val = 0.0;
            if (v_it != node_idx_map_.end()) {
                if (nodes_[v_it->second].input.type == NodeType::Pump) {
                    initial_val = nodes_[v_it->second].input.current_speed;
                } else {
                    initial_val = nodes_[v_it->second].input.current_setting;
                }
            }
            state.integral_error = initial_val / rule.ki;
        }

        state.last_active = false;
        if (rule.type == ControlType::Deadband || rule.type == ControlType::Threshold) {
            if (v_it != node_idx_map_.end()) {
                const auto& ctrl_node = nodes_[v_it->second];
                if (ctrl_node.input.type == NodeType::Pump) {
                    state.last_active = (ctrl_node.command_speed > 0.0);
                } else if (ctrl_node.input.type == NodeType::Valve || ctrl_node.input.type == NodeType::Turbine) {
                    state.last_active = (ctrl_node.input.current_setting > 0.0);
                }
            }
        }

        control_rule_states_.push_back(state);
    }

    // Populate O(1) indices directly in NodeState and resolve orientation-free device ports (F5/F8)
    for (int i = 0; i < static_cast<int>(nodes_.size()); ++i) {
        auto& ns = nodes_[i];
        ns.inflow_pipes = node_inflow_pipes_[ns.input.id];
        ns.outflow_pipes = node_outflow_pipes_[ns.input.id];
        ns.has_resolved_ports = false;
        ns.up_port = DevicePort{-1, true};
        ns.dn_port = DevicePort{-1, false};
        ns.up_cavity_volume_ft3 = 0.0;
        ns.dn_cavity_volume_ft3 = 0.0;
        ns.envelope_initialized = false;
        ns.min_head_ft = 0.0;
        ns.max_head_ft = 0.0;
        ns.min_pressure_psi = 0.0;
        ns.max_pressure_psi = 0.0;
        ns.min_head_time_s = 0.0;
        ns.max_head_time_s = 0.0;
        ns.terminal_valve_k_eq0 = 0.0;
    }
    resolveDevicePorts();

    // Resolve schedule maps to index-based ResolvedSchedule lists
    resolved_valve_schedules_.clear();
    for (const auto& [vid, sched] : valve_schedules_) {
        auto it = node_idx_map_.find(vid);
        if (it != node_idx_map_.end()) resolved_valve_schedules_.push_back({it->second, sched});
    }
    resolved_pump_schedules_.clear();
    for (const auto& [pid, sched] : pump_schedules_) {
        auto it = node_idx_map_.find(pid);
        if (it != node_idx_map_.end()) resolved_pump_schedules_.push_back({it->second, sched});
    }
    resolved_demand_schedules_.clear();
    for (const auto& [nid, sched] : demand_schedules_) {
        auto it = node_idx_map_.find(nid);
        if (it != node_idx_map_.end()) resolved_demand_schedules_.push_back({it->second, sched});
    }
    resolved_head_schedules_.clear();
    for (const auto& [nid, sched] : head_schedules_) {
        auto it = node_idx_map_.find(nid);
        if (it != node_idx_map_.end()) resolved_head_schedules_.push_back({it->second, sched});
    }

    // Pre-allocate newH_, newV_, and bndry_ to avoid per-timestep allocation overhead
    const int num_pipes = static_cast<int>(pipes_.size());
    newH_.resize(num_pipes);
    newV_.resize(num_pipes);
    for (int i = 0; i < num_pipes; ++i) {
        newH_[i].resize(pipes_[i].num_nodes);
        newV_[i].resize(pipes_[i].num_nodes);
    }
    bndry_.resize(num_pipes);
}

double MOCSolver::evaluate_valve_tau(const NodeInput& n, double setting_pct) {
    const double s = std::clamp(setting_pct / 100.0, 0.0, 1.0);
    if (s <= 0.0) return 0.0;
    if (s >= 1.0) return 1.0;

    auto interp_decile = [](const double (&tbl)[11], double s_norm) -> double {
        const double u = s_norm * 10.0;
        const int idx = std::min(9, static_cast<int>(std::floor(u)));
        const double frac = u - static_cast<double>(idx);
        return tbl[idx] + frac * (tbl[idx + 1] - tbl[idx]);
    };

    switch (n.valve_curve) {
        case ValveCurve::Linear:
            return s;
        case ValveCurve::Gate: {
            // Circular-port wedge gate valve (Wylie & Streeter / Chaudhry):
            // high flow persistence through mid-stroke, steep cutoff in final 20% of travel.
            static constexpr double kGateTau[11] = {
                0.000, 0.180, 0.340, 0.480, 0.600, 0.700, 0.785, 0.855, 0.915, 0.965, 1.000
            };
            return interp_decile(kGateTau, s);
        }
        case ValveCurve::Butterfly: {
            // 0-90 deg butterfly disc (AWWA C504 / Chaudhry): tau(45 deg) ~ 0.305.
            static constexpr double kButterflyTau[11] = {
                0.000, 0.018, 0.055, 0.115, 0.195, 0.305, 0.440, 0.600, 0.765, 0.905, 1.000
            };
            return interp_decile(kButterflyTau, s);
        }
        case ValveCurve::Globe: {
            // Standard globe throttling valve: intermediate concave characteristic.
            static constexpr double kGlobeTau[11] = {
                0.000, 0.140, 0.275, 0.400, 0.515, 0.620, 0.715, 0.800, 0.875, 0.945, 1.000
            };
            return interp_decile(kGlobeTau, s);
        }
        case ValveCurve::PowerLaw: {
            const double em = (n.valve_curve_exponent > 0.0) ? n.valve_curve_exponent : 1.0;
            return std::clamp(std::pow(s, em), 0.0, 1.0);
        }
        case ValveCurve::Custom: {
            if (n.valve_tau_curve.empty()) return s;
            std::vector<std::pair<double, double>> pts = n.valve_tau_curve;
            std::sort(pts.begin(), pts.end(),
                      [](const auto& a, const auto& b) { return a.first < b.first; });
            const double pct = s * 100.0;
            if (pct <= pts.front().first) return std::clamp(pts.front().second, 0.0, 1.0);
            if (pct >= pts.back().first)  return std::clamp(pts.back().second, 0.0, 1.0);
            for (std::size_t i = 0; i + 1 < pts.size(); ++i) {
                const double x0 = pts[i].first;
                const double x1 = pts[i + 1].first;
                if (pct >= x0 && pct <= x1) {
                    const double span = x1 - x0;
                    const double w = (span > 1e-12) ? ((pct - x0) / span) : 0.0;
                    const double y = pts[i].second + w * (pts[i + 1].second - pts[i].second);
                    return std::clamp(y, 0.0, 1.0);
                }
            }
            return s;
        }
    }
    return s;
}

double MOCSolver::evaluate_check_valve_vr(const NodeInput& n, double decel_fps2) {
    if (decel_fps2 <= 0.0) return 0.0;
    constexpr double kMToFt = 1.0 / 0.3048;
    const double decel_mps2 = decel_fps2 / kMToFt;

    switch (n.check_valve_type) {
        case CheckValveType::Ideal:
            return 0.0;
        case CheckValveType::Nozzle:
            // Axial spring-loaded nozzle check valve (Thorley / Provoost): ~0.08 m/s at 10 m/s^2.
            return (0.025 * std::sqrt(decel_mps2)) * kMToFt;
        case CheckValveType::DualPlate:
            // Spring-loaded dual-plate / wafer check valve: ~0.25 m/s at 10 m/s^2.
            return (0.080 * std::sqrt(decel_mps2)) * kMToFt;
        case CheckValveType::TiltingDisc:
            // Tilting-disc check valve: ~0.44 m/s at 10 m/s^2.
            return (0.140 * std::sqrt(decel_mps2)) * kMToFt;
        case CheckValveType::Swing:
            // Classic heavy free-swinging check valve (Provoost 1983 / Thorley 1989): ~1.00 m/s at 10 m/s^2.
            return (0.316 * std::sqrt(decel_mps2)) * kMToFt;
        case CheckValveType::Custom: {
            if (!n.check_valve_thorley_curve.empty()) {
                std::vector<std::pair<double, double>> pts = n.check_valve_thorley_curve;
                std::sort(pts.begin(), pts.end(),
                          [](const auto& a, const auto& b) { return a.first < b.first; });
                if (decel_fps2 <= pts.front().first) {
                    if (pts.front().first > 1e-12) {
                        return std::max(0.0, pts.front().second * (decel_fps2 / pts.front().first));
                    }
                    return std::max(0.0, pts.front().second);
                }
                if (decel_fps2 >= pts.back().first) {
                    return std::max(0.0, pts.back().second);
                }
                for (std::size_t i = 0; i + 1 < pts.size(); ++i) {
                    const double x0 = pts[i].first;
                    const double x1 = pts[i + 1].first;
                    if (decel_fps2 >= x0 && decel_fps2 <= x1) {
                        const double span = x1 - x0;
                        const double w = (span > 1e-12) ? ((decel_fps2 - x0) / span) : 0.0;
                        return std::max(0.0, pts[i].second + w * (pts[i + 1].second - pts[i].second));
                    }
                }
            }
            if (n.check_valve_thorley_coeff > 0.0) {
                const double p = (n.check_valve_thorley_exp > 0.0) ? n.check_valve_thorley_exp : 0.5;
                return n.check_valve_thorley_coeff * std::pow(decel_fps2, p);
            }
            return (0.316 * std::sqrt(decel_mps2)) * kMToFt;
        }
    }
    return 0.0;
}

void MOCSolver::resolveDevicePorts() {
    auto is_inline_device = [](NodeType t) {
        return t == NodeType::CheckValve || t == NodeType::PRV ||
               t == NodeType::PSV || t == NodeType::PBV ||
               t == NodeType::Valve || t == NodeType::Turbine ||
               t == NodeType::Pump;
    };

    for (auto& ns : nodes_) {
        const auto& n = ns.input;
        if (!is_inline_device(n.type)) continue;

        std::vector<DevicePort> ports;
        ports.reserve(ns.inflow_pipes.size() + ns.outflow_pipes.size());
        for (int pi : ns.inflow_pipes)  ports.push_back(DevicePort{pi, true});
        for (int pi : ns.outflow_pipes) ports.push_back(DevicePort{pi, false});

        const std::size_t total = ports.size();
        if (total == 0) {
            // Isolated node (skip cleanly if unused in a partial network)
            if (ns.input.diameter <= 0.0) ns.input.diameter = 8.0;
            continue;
        }

        auto assign_default_pipe_diameter = [&]() {
            if (ns.input.diameter > 0.0) return;
            double d_in = 0.0;
            if (ns.up_port.pipe_idx >= 0 && pipe_inputs_[ns.up_port.pipe_idx].diameter > 0.0) {
                d_in = pipe_inputs_[ns.up_port.pipe_idx].diameter;
            } else if (ns.dn_port.pipe_idx >= 0 && pipe_inputs_[ns.dn_port.pipe_idx].diameter > 0.0) {
                d_in = pipe_inputs_[ns.dn_port.pipe_idx].diameter;
            } else {
                d_in = 8.0;
            }
            ns.input.diameter = std::max(d_in, 1e-2);
        };

        if (total == 2) {
            if (!n.upstream_pipe.empty()) {
                int match = -1;
                for (int k = 0; k < 2; ++k) {
                    if (pipe_inputs_[ports[k].pipe_idx].id == n.upstream_pipe) {
                        match = k;
                        break;
                    }
                }
                if (match < 0) {
                    throw std::invalid_argument(
                        "Device '" + n.id + "' upstream_pipe '" + n.upstream_pipe +
                        "' is not connected to this node."
                    );
                }
                ns.up_port = ports[match];
                ns.dn_port = ports[1 - match];
                ns.has_resolved_ports = true;
            } else if (ns.inflow_pipes.size() == 1 && ns.outflow_pipes.size() == 1) {
                ns.up_port = DevicePort{ns.inflow_pipes[0], true};
                ns.dn_port = DevicePort{ns.outflow_pipes[0], false};
                ns.has_resolved_ports = true;
            } else {
                // 2-in/0-out or 0-in/2-out without explicit upstream_pipe:
                // check whether steady-state flow unambiguously identifies upstream vs downstream.
                const double q0 = ports[0].is_pipe_end
                    ? pipe_inputs_[ports[0].pipe_idx].flow_gpm
                    : -pipe_inputs_[ports[0].pipe_idx].flow_gpm;
                const double q1 = ports[1].is_pipe_end
                    ? pipe_inputs_[ports[1].pipe_idx].flow_gpm
                    : -pipe_inputs_[ports[1].pipe_idx].flow_gpm;
                if (q0 > 1e-6 && q1 < -1e-6) {
                    ns.up_port = ports[0];
                    ns.dn_port = ports[1];
                    ns.has_resolved_ports = true;
                } else if (q1 > 1e-6 && q0 < -1e-6) {
                    ns.up_port = ports[1];
                    ns.dn_port = ports[0];
                    ns.has_resolved_ports = true;
                } else if (n.type == NodeType::Valve) {
                    // Symmetric throttling valve
                    ns.up_port = ports[0];
                    ns.dn_port = ports[1];
                    ns.has_resolved_ports = true;
                } else {
                    throw std::invalid_argument(
                        "Inline device '" + n.id + "' (" + nodeTypeToStr(n.type) +
                        ") has 2 connected pipes on the same orientation side (" +
                        std::to_string(ns.inflow_pipes.size()) + " in, " +
                        std::to_string(ns.outflow_pipes.size()) + " out) and ambiguous flow; "
                        "set NodeInput.upstream_pipe to identify the upstream pipe."
                    );
                }
            }
            assign_default_pipe_diameter();
            if (n.type == NodeType::CheckValve && ns.up_port.pipe_idx >= 0) {
                const auto& ps_up = pipes_[ns.up_port.pipe_idx];
                const double v_in = ns.up_port.is_pipe_end ? ps_up.V.back() : -ps_up.V.front();
                const double sign = n.flipped ? -1.0 : 1.0;
                ns.cv_prev_v_fps = sign * v_in;
                ns.cv_closed = false;
                ns.cv_slam_next_step = false;
                ns.cv_decel_fps2 = 0.0;
                ns.cv_vr_target_fps = 0.0;
                ns.cv_last_closure_vr_fps = 0.0;
                ns.cv_last_closure_decel_fps2 = 0.0;
            }
        } else if (total == 1 && (n.type == NodeType::Valve || n.type == NodeType::Turbine)) {
            if (!n.upstream_pipe.empty() &&
                pipe_inputs_[ports[0].pipe_idx].id != n.upstream_pipe) {
                throw std::invalid_argument(
                    "Terminal valve '" + n.id + "' upstream_pipe '" + n.upstream_pipe +
                    "' does not match its connected pipe '" + pipe_inputs_[ports[0].pipe_idx].id + "'."
                );
            }
            ns.up_port = ports[0];
            ns.dn_port = DevicePort{-1, false};
            ns.has_resolved_ports = true;
            assign_default_pipe_diameter();

            const auto& ps = pipes_[ns.up_port.pipe_idx];
            const double H_in0 = ns.up_port.is_pipe_end ? ps.H.back() : ps.H.front();
            const double v_into = ns.up_port.is_pipe_end ? ps.V.back() : -ps.V.front();
            const double Q0_cfs = std::abs(v_into) * ps.area;
            const double H_out = n.elevation + std::max(0.0, n.tailwater_depth);
            const double tau0 = std::clamp(evaluate_valve_tau(n, n.current_setting), 1e-6, 1.0);
            const double diam_ft = std::max(n.diameter, 1e-2) / 12.0;
            const double A_v = M_PI_ * (diam_ft / 2.0) * (diam_ft / 2.0);

            if (n.design_head > 0.0 && n.design_flow > 0.0) {
                const double q_d = n.design_flow * GPM_TO_CFS;
                ns.terminal_valve_k_eq0 = n.design_head / std::max(q_d * q_d, 1e-12);
            } else if (n.k_open > 0.0) {
                ns.terminal_valve_k_eq0 = n.k_open / (2.0 * G_FT_S2 * A_v * A_v);
            } else if (Q0_cfs > 1e-9 && (H_in0 - H_out) > 1e-6) {
                ns.terminal_valve_k_eq0 = ((H_in0 - H_out) / (Q0_cfs * Q0_cfs)) * (tau0 * tau0);
            } else {
                constexpr double Cd_default = 0.6;
                const double denom = 2.0 * G_FT_S2 * std::pow(Cd_default * A_v, 2.0);
                ns.terminal_valve_k_eq0 = 1.0 / std::max(denom, 1e-12);
            }
        } else if (total == 1 && n.type == NodeType::Pump && ns.outflow_pipes.size() == 1) {
            // Backward-compatible wet-well source pump (0 inflow, 1 outflow pipe)
            ns.has_resolved_ports = false;
        } else {
            throw std::invalid_argument(
                "Inline device '" + n.id + "' (" + nodeTypeToStr(n.type) +
                ") has unsupported topology (" + std::to_string(ns.inflow_pipes.size()) +
                " inflow, " + std::to_string(ns.outflow_pipes.size()) + " outflow pipe(s)); "
                "inline devices require 2 pipes (or 1 for a terminal Valve). "
                "Add an explicit Junction manifold node."
            );
        }
    }
}

namespace {

constexpr double H_CAVITY_ENTER_TOL_FT = 0.10 * PSI_TO_FT;
constexpr double H_CAVITY_LEAVE_TOL_FT = 0.50 * PSI_TO_FT;

void stepInteriorSegmentDvcm(
    PipeSegmentState& seg,
    double H_candidate,
    double H_vap_j,
    double cavity_capacity_ft3,
    double dt_s,
    double segment_conductance_cfs_per_ft) {
    const bool enter_cavity = H_candidate <= (H_vap_j - H_CAVITY_ENTER_TOL_FT);
    const bool leave_cavity = H_candidate >= (H_vap_j + H_CAVITY_LEAVE_TOL_FT);
    const double imbalance_cfs =
        std::abs(segment_conductance_cfs_per_ft * (H_candidate - H_vap_j));
    const double max_step_delta_ft3 = 0.25 * cavity_capacity_ft3;
    const double bounded_step_delta_ft3 = std::min(imbalance_cfs * dt_s, max_step_delta_ft3);

    switch (seg.cavity_regime) {
        case CavityRegime::LiquidFull:
            if (enter_cavity) {
                seg.cavity_regime = CavityRegime::CavityActive;
                seg.cavity_active = true;
                seg.cavity_volume_ft3 = std::min(
                    cavity_capacity_ft3,
                    std::max(0.0, seg.cavity_volume_ft3 + bounded_step_delta_ft3));
            } else {
                seg.cavity_active = false;
                seg.cavity_volume_ft3 = 0.0;
                seg.cavity_consecutive_collapses = 0;
            }
            break;
        case CavityRegime::CavityActive:
            if (leave_cavity) {
                seg.cavity_regime = CavityRegime::CollapseTransition;
                seg.cavity_active = false;
                seg.cavity_volume_ft3 =
                    std::max(0.0, seg.cavity_volume_ft3 - bounded_step_delta_ft3);
                seg.cavity_collapsed_this_step = true;
                seg.cavity_collapse_count += 1;
                seg.cavity_consecutive_collapses += 1;
            } else {
                seg.cavity_active = true;
                seg.cavity_volume_ft3 = std::min(
                    cavity_capacity_ft3,
                    std::max(0.0, seg.cavity_volume_ft3 + bounded_step_delta_ft3));
            }
            break;
        case CavityRegime::CollapseTransition:
            if (seg.cavity_volume_ft3 <= bounded_step_delta_ft3 &&
                H_candidate >= (H_vap_j - H_CAVITY_ENTER_TOL_FT)) {
                seg.cavity_regime = CavityRegime::LiquidFull;
                seg.cavity_active = false;
                seg.cavity_volume_ft3 = 0.0;
                seg.cavity_consecutive_collapses = 0;
            } else {
                seg.cavity_active = false;
                seg.cavity_volume_ft3 =
                    std::max(0.0, seg.cavity_volume_ft3 - bounded_step_delta_ft3);
            }
            break;
    }
}

[[noreturn]] void throwInteriorDvcmInstability(
    const std::string& pipe_id,
    int grid_index,
    const std::string& quantity) {
    throw std::runtime_error(
        "Numerical instability: NaN/Inf detected in interior " + quantity
        + " for pipe '" + pipe_id + "' at grid index " + std::to_string(grid_index));
}

void throwIfInvalidInteriorSegmentState(
    const std::string& pipe_id,
    int grid_index,
    double Hj,
    double Vj,
    const PipeSegmentState& seg,
    double cavity_capacity_ft3) {
    if (std::isnan(Hj) || std::isinf(Hj)) {
        throwInteriorDvcmInstability(pipe_id, grid_index, "head");
    }
    if (std::isnan(Vj) || std::isinf(Vj)) {
        throwInteriorDvcmInstability(pipe_id, grid_index, "velocity");
    }
    if (std::isnan(seg.cavity_volume_ft3) || std::isinf(seg.cavity_volume_ft3)) {
        throwInteriorDvcmInstability(pipe_id, grid_index, "cavity volume");
    }
    if (seg.cavity_volume_ft3 < -1e-9) {
        throw std::runtime_error(
            "Non-physical state: Negative interior cavity volume for pipe '"
            + pipe_id + "' at grid index " + std::to_string(grid_index));
    }
    if (seg.cavity_volume_ft3 > cavity_capacity_ft3 + 1e-9) {
        throw std::runtime_error(
            "Non-physical state: Interior cavity volume exceeds segment capacity for pipe '"
            + pipe_id + "' at grid index " + std::to_string(grid_index));
    }
}

} // namespace

// ── Single MOC time step ──────────────────────────────────────────────────────

void MOCSolver::stepMOC() {
    evaluateControlRules(t_now_);

    // Enforce VFD Pump Speed acceleration/deceleration limits
    for (int ni = 0; ni < static_cast<int>(nodes_.size()); ++ni) {
        auto& ns = nodes_[ni];
        if (ns.input.type == NodeType::Pump) {
            bool under_pcv_close = false;
            for (const auto& state : control_rule_states_) {
                if (state.input.type == ControlType::PCV &&
                    state.monitored_node_idx == ni &&
                    state.pcv_phase == "closing") {
                    under_pcv_close = true;
                    break;
                }
            }
            if (under_pcv_close) {
                continue;
            }
            if (ns.input.has_power) {
                double s_current = ns.input.current_speed;
                double s_cmd = ns.command_speed;
                if (s_current != s_cmd) {
                    if (ns.input.ramp_time <= 0.0) {
                        ns.input.current_speed = s_cmd;
                    } else {
                        double delta_s_max = (100.0 / ns.input.ramp_time) * dt_;
                        if (s_current < s_cmd) {
                            ns.input.current_speed = std::min(s_cmd, s_current + delta_s_max);
                        } else {
                            ns.input.current_speed = std::max(s_cmd, s_current - delta_s_max);
                        }
                    }
                }
            }
        }
    }

    const double g          = G_FT_S2;
    const double alpha_filt = dt_ / usf_tau_; // IIR coefficient: dt / τ_BL

    const int num_pipes = static_cast<int>(pipes_.size());
    const int num_nodes = static_cast<int>(nodes_.size());

    // Use class-level pre-allocated vectors to avoid per-timestep allocation overhead
    auto& newH = newH_;
    auto& newV = newV_;
    auto& bndry = bndry_;

    // ── Per-pipe: IIR filter + interior C± equations + boundary chars ────────

    for (int i = 0; i < num_pipes; ++i) {
        auto& ps  = pipes_[i];
        if (enable_interior_dvcm_) {
            for (auto& seg : ps.segments) {
                seg.cavity_collapsed_this_step = false;
            }
        }
        const int  N    = ps.num_nodes;
        const double dx_grid = ps.L / (N - 1);
        const double dx_char = ps.a_wave * dt_;
        const double Cr = ps.a_wave * dt_ / dx_grid;
        const double B_el = ps.a_wave / g;             // ft·s/ft² = s/ft
        const auto& pipe_input = pipe_inputs_[i];
        const double k_u = unsteadyFrictionScale(ps, B_el);

        // ── Viscoelastic wall: the retarded strain adds (2a²/g)·Δε_r to each C± head
        // balance at the target point; solved implicitly it scales C± and B by ve_scale.
        if (!pipe_input.creep_compliance.empty() && ps.ve_H0.size() != static_cast<std::size_t>(N)) {
            buildViscoelasticState(ps, pipe_input);
        } else if (ps.ve_on && ps.ve_dt != dt_) {
            buildViscoelasticCoefficients(ps, pipe_input); // Δt changed: keep the strain history
        }
        const double ve_s = ps.ve_on ? ps.ve_scale : 1.0;
        const double B  = B_el * ve_s;                 // characteristic impedance incl. creep

        // ── Vardy-Brown convolution state (sum-of-exponentials recursion) ──
        if (friction_model_ == TransientFrictionModel::VardyBrownIIR) {
            if (ps.vb_v_last.size() != static_cast<std::size_t>(N)) {
                buildVardyBrownKernel(ps, B_el);
            } else if (ps.vb_started_laminar) {
                // F13: Pipe started from rest/laminar; once turbulent flow develops,
                // rebuild Darcy f and Vardy-Brown B* from live flow instead of keeping laminar 26.4.
                double v_mean = 0.0;
                for (int j = 0; j < N; ++j) v_mean += std::abs(ps.V[static_cast<std::size_t>(j)]);
                v_mean = (N > 0) ? (v_mean / N) : 0.0;
                const double re_now = v_mean * ps.D / NU_FT2_S;
                if (re_now >= 4000.0) {
                    ps.f = computeDarcyFrictionFactor(pipe_input, ps.D, ps.area, v_mean, ps.f);
                    buildVardyBrownKernel(ps, B_el);
                }
            }
            advanceVardyBrownState(ps);
        }

        // ── IIR low-pass filter (legacy BrunoneIIR) ───────────────────────
        if (friction_model_ == TransientFrictionModel::BrunoneIIR) {
            const double alpha_clamped = std::min(1.0, alpha_filt);
            for (int j = 0; j < N; ++j) {
                ps.V_filtered[j] += (ps.V[j] - ps.V_filtered[j]) * alpha_clamped;
            }
        }

        // ── Interior nodes  j = 1 … N-2  (C+ from left, C- from right) ───
        // Preserve previous-step split-column velocities (V_in / V_out) when interior DVCM is active.
        const double prev_v_in_1 = (enable_interior_dvcm_ && N > 2 && ps.segments[1].split_active)
            ? ps.segments[1].V_in : (N > 1 ? ps.V[1] : 0.0);
        double prev_v_out_left = ps.V[0];
        for (int j = 1; j < N - 1; ++j) {
            const double prev_v_out_self = (enable_interior_dvcm_ && ps.segments[static_cast<std::size_t>(j)].split_active)
                ? ps.segments[static_cast<std::size_t>(j)].V_out : ps.V[j];
            const double prev_v_in_right = (enable_interior_dvcm_ && (j + 1) < (N - 1) && ps.segments[static_cast<std::size_t>(j + 1)].split_active)
                ? ps.segments[static_cast<std::size_t>(j + 1)].V_in : ps.V[j + 1];

            double H_L, V_L, H_R, V_R;
            if (interpolation_mode_) {
                H_L = (1.0 - Cr) * ps.H[j] + Cr * ps.H[j-1];
                V_L = (1.0 - Cr) * ps.V[j] + Cr * prev_v_out_left;
                H_R = (1.0 - Cr) * ps.H[j] + Cr * ps.H[j+1];
                V_R = (1.0 - Cr) * ps.V[j] + Cr * prev_v_in_right;
            } else {
                H_L = ps.H[j-1]; V_L = prev_v_out_left;
                H_R = ps.H[j+1]; V_R = prev_v_in_right;
            }

            const double R_A = steadyFrictionResistance(ps, pipe_input, dx_char, V_L);
            const double R_B = (std::abs(V_R - V_L) <= 1e-9)
                ? R_A
                : steadyFrictionResistance(ps, pipe_input, dx_char, V_R);
            const double usf_A = unsteadyFrictionHeadTerm(ps, k_u, j - 1, V_L, dx_grid);
            const double usf_B = unsteadyFrictionHeadTerm(ps, k_u, j + 1, V_R, dx_grid);

            double C_P = H_L + B_el*V_L  - (R_A*V_L*std::abs(V_L) + usf_A);
            double C_M = H_R - B_el*V_R  + (R_B*V_R*std::abs(V_R) + usf_B);
            if (ps.ve_on) {
                const double shift = viscoelasticShift(ps, j);
                C_P = ve_s * (C_P - shift);
                C_M = ve_s * (C_M - shift);
            }

            double Hj = (C_P + C_M) / 2.0;
            double Vj = (C_P - C_M) / (2.0 * B);

            if (interiorDvcmActiveAt(ps, j)) {
                // True volume-tracking interior DVCM (F3: Wylie & Streeter / Bergant & Simpson)
                auto& seg = ps.segments[static_cast<std::size_t>(j)];
                const double H_vap_j = pipeGridVaporHeadFt(ps, j);
                const double cavity_capacity_ft3 = dx_grid * ps.area;

                if (seg.cavity_volume_ft3 <= 0.0 && Hj >= H_vap_j) {
                    seg.cavity_active = false;
                    seg.cavity_volume_ft3 = 0.0;
                    seg.cavity_regime = CavityRegime::LiquidFull;
                    seg.cavity_consecutive_collapses = 0;
                    seg.split_active = false;
                    seg.V_in = Vj;
                    seg.V_out = Vj;
                } else {
                    const bool was_active = seg.cavity_active || seg.cavity_volume_ft3 > 0.0;
                    const double V_in_vap = (C_P - H_vap_j) / B;
                    const double V_out_vap = (H_vap_j - C_M) / B;
                    const double dV = dt_ * ps.area * (V_out_vap - V_in_vap);
                    const double V_new = seg.cavity_volume_ft3 + dV;

                    if (V_new > 0.0) {
                        seg.cavity_volume_ft3 = std::min(cavity_capacity_ft3, V_new);
                        seg.cavity_active = true;
                        seg.cavity_regime = CavityRegime::CavityActive;
                        seg.split_active = true;
                        seg.V_in = V_in_vap;
                        seg.V_out = V_out_vap;
                        Hj = H_vap_j;
                        Vj = 0.5 * (V_in_vap + V_out_vap);
                    } else {
                        // Cavity collapsed: liquid columns rejoin cleanly at V_c = 0.0
                        seg.cavity_volume_ft3 = 0.0;
                        seg.cavity_active = false;
                        seg.cavity_regime = CavityRegime::LiquidFull;
                        seg.split_active = false;
                        if (was_active) {
                            seg.cavity_collapsed_this_step = true;
                            seg.cavity_collapse_count += 1;
                            seg.cavity_consecutive_collapses += 1;
                        }
                        if (Hj < H_vap_j) Hj = H_vap_j;
                        seg.V_in = Vj;
                        seg.V_out = Vj;
                    }
                }

                throwIfInvalidInteriorSegmentState(
                    pipe_inputs_[i].id,
                    j,
                    Hj,
                    Vj,
                    seg,
                    cavity_capacity_ft3);
            } else if (cavitation_model_ == CavitationModel::LegacyClamp
                       || cavitation_model_ == CavitationModel::DVCM) {
                // F4: apply local vapor floor at EVERY interior grid point regardless of slope
                // (also active when DVCM is selected without enable_interior_dvcm).
                const double H_vap_j = pipeGridVaporHeadFt(ps, j);
                if (Hj < H_vap_j) {
                    Hj = H_vap_j;
                    Vj = (C_P - H_vap_j) / B;
                }
            }

            newH[i][j] = Hj;
            newV[i][j] = Vj;
            prev_v_out_left = prev_v_out_self;
        }

        // ── Pipe-end boundary characteristics ────────────────────────────
        // C_P arrives at the downstream end  (from node N-2)
        // C_M arrives at the upstream end    (from node 1)
        const double v_n2_for_cp = (N > 2) ? prev_v_out_left : ps.V[0];
        const double v_1_for_cm  = (N > 2) ? prev_v_in_1 : ps.V[N - 1];
        double H_L_down, V_L_down, H_R_up, V_R_up;
        if (interpolation_mode_) {
            H_L_down = (1.0 - Cr) * ps.H[N-1] + Cr * ps.H[N-2];
            V_L_down = (1.0 - Cr) * ps.V[N-1] + Cr * v_n2_for_cp;
            H_R_up   = (1.0 - Cr) * ps.H[0]   + Cr * ps.H[1];
            V_R_up   = (1.0 - Cr) * ps.V[0]   + Cr * v_1_for_cm;
        } else {
            H_L_down = ps.H[N-2]; V_L_down = v_n2_for_cp;
            H_R_up   = ps.H[1];   V_R_up   = v_1_for_cm;
        }

        const double R_up = steadyFrictionResistance(ps, pipe_input, dx_char, V_L_down);
        const double R_dn = steadyFrictionResistance(ps, pipe_input, dx_char, V_R_up);
        const double damp_up = unsteadyFrictionHeadTerm(ps, k_u, N - 2, V_L_down, dx_grid);
        const double damp_dn = unsteadyFrictionHeadTerm(ps, k_u, 1, V_R_up, dx_grid);

        bndry[i].area = ps.area;
        bndry[i].B    = B;
        bndry[i].C_P  = H_L_down + B_el*V_L_down - (R_up*V_L_down*std::abs(V_L_down) + damp_up);
        bndry[i].C_M  = H_R_up   - B_el*V_R_up   + (R_dn*V_R_up*std::abs(V_R_up) + damp_dn);
        if (ps.ve_on) {
            bndry[i].C_P = ve_s * (bndry[i].C_P - viscoelasticShift(ps, N - 1));
            bndry[i].C_M = ve_s * (bndry[i].C_M - viscoelasticShift(ps, 0));
        }
    }

    // ── Node boundary conditions ──────────────────────────────────────────────

    for (int ni = 0; ni < num_nodes; ++ni) {
        auto& ns = nodes_[ni];
        auto& n  = ns.input;

        const auto& in_pipes  = ns.inflow_pipes; // pipes arriving
        const auto& out_pipes = ns.outflow_pipes; // pipes leaving

        if (in_pipes.empty() && out_pipes.empty()) continue;

        const double H_vap = n.elevation + p_vapor_; // cavitation head (ft)

        // Convenience lambdas for setting a pipe's boundary node values
        auto set_downstream = [&](int pi, double H_P) {
            const int last = pipes_[pi].num_nodes - 1;
            newH[pi][last] = H_P;
            newV[pi][last] = (bndry[pi].C_P - H_P) / bndry[pi].B;
        };
        auto set_upstream = [&](int pi, double H_P) {
            newH[pi][0] = H_P;
            newV[pi][0] = (H_P - bndry[pi].C_M) / bndry[pi].B;
        };
        auto port_C = [&](const DevicePort& dp) -> double {
            return dp.is_pipe_end ? bndry[dp.pipe_idx].C_P : bndry[dp.pipe_idx].C_M;
        };
        auto port_Bc = [&](const DevicePort& dp) -> double {
            return bndry[dp.pipe_idx].B / bndry[dp.pipe_idx].area;
        };
        auto port_prev_Q_into = [&](const DevicePort& dp) -> double {
            const auto& ps = pipes_[dp.pipe_idx];
            const double v = dp.is_pipe_end ? ps.V.back() : -ps.V.front();
            return v * ps.area;
        };
        auto port_new_H = [&](const DevicePort& dp) -> double {
            const int pi = dp.pipe_idx;
            return dp.is_pipe_end ? newH[pi][pipes_[pi].num_nodes - 1] : newH[pi][0];
        };
        auto set_port = [&](const DevicePort& dp, double H_P) {
            if (dp.is_pipe_end) set_downstream(dp.pipe_idx, H_P);
            else                set_upstream  (dp.pipe_idx, H_P);
        };

        // Quadratic solve helper: K_eq·Q² + B_eq·Q − C_eq = 0
        auto quadratic_Q = [&](double Keq, double Beq, double Ceq) -> double {
            if (Keq < 1e-4) return Ceq / Beq;
            if (Ceq >= 0.0)
                return (-Beq + std::sqrt(std::max(0.0, Beq*Beq + 4.0*Keq*Ceq))) / (2.0*Keq);
            else
                return ( Beq - std::sqrt(std::max(0.0, Beq*Beq - 4.0*Keq*Ceq))) / (2.0*Keq);
        };

        ns.cavity_collapsed_this_step = false;

        // True volume-tracking two-face DVCM helper for inline devices (F3).
        auto apply_device_dvcm = [&](
            double C_up, double C_dn, double B_up, double B_dn,
            double& H_up, double& H_dn,
            auto&& solve_Q_for_H_dn,
            auto&& solve_Q_for_H_up,
            auto&& solve_Q_both_vap
        ) {
            const double H_up_cand = H_up;
            const double H_dn_cand = H_dn;
            const bool up_was = ns.up_cavity_volume_ft3 > 0.0;
            const bool dn_was = ns.dn_cavity_volume_ft3 > 0.0;
            const bool up_need = up_was || (H_up_cand < H_vap);
            const bool dn_need = dn_was || (H_dn_cand < H_vap);

            if (!up_need && !dn_need) {
                ns.cavity_active = false;
                ns.cavity_volume_ft3 = 0.0;
                ns.cavity_regime = CavityRegime::LiquidFull;
                ns.cavity_consecutive_collapses = 0;
                return;
            }

            bool collapsed = false;
            if (up_need && !dn_need) {
                const double Q_dev = solve_Q_for_H_up(H_vap);
                const double Q_in = (C_up - H_vap) / B_up;
                const double V_new = ns.up_cavity_volume_ft3 + dt_ * (Q_dev - Q_in);
                if (V_new > 0.0) {
                    ns.up_cavity_volume_ft3 = V_new;
                    H_up = H_vap;
                    H_dn = C_dn + B_dn * Q_dev;
                    if (H_dn < H_vap) {
                        const double Q_b = solve_Q_both_vap();
                        const double V_dn_new = ns.dn_cavity_volume_ft3 + dt_ * ((H_vap - C_dn) / B_dn - Q_b);
                        if (V_dn_new > 0.0) {
                            ns.dn_cavity_volume_ft3 = V_dn_new;
                            H_dn = H_vap;
                        }
                    }
                } else {
                    ns.up_cavity_volume_ft3 = 0.0;
                    if (up_was) collapsed = true;
                    H_up = std::max(H_vap, H_up_cand);
                    H_dn = std::max(H_vap, H_dn_cand);
                }
            } else if (!up_need && dn_need) {
                const double Q_dev = solve_Q_for_H_dn(H_vap);
                const double Q_out = (H_vap - C_dn) / B_dn;
                const double V_new = ns.dn_cavity_volume_ft3 + dt_ * (Q_out - Q_dev);
                if (V_new > 0.0) {
                    ns.dn_cavity_volume_ft3 = V_new;
                    H_dn = H_vap;
                    H_up = C_up - B_up * Q_dev;
                    if (H_up < H_vap) {
                        const double Q_b = solve_Q_both_vap();
                        const double V_up_new = ns.up_cavity_volume_ft3 + dt_ * (Q_b - (C_up - H_vap) / B_up);
                        if (V_up_new > 0.0) {
                            ns.up_cavity_volume_ft3 = V_up_new;
                            H_up = H_vap;
                        }
                    }
                } else {
                    ns.dn_cavity_volume_ft3 = 0.0;
                    if (dn_was) collapsed = true;
                    H_up = std::max(H_vap, H_up_cand);
                    H_dn = std::max(H_vap, H_dn_cand);
                }
            } else {
                const double Q_b = solve_Q_both_vap();
                const double V_up_new = ns.up_cavity_volume_ft3 + dt_ * (Q_b - (C_up - H_vap) / B_up);
                const double V_dn_new = ns.dn_cavity_volume_ft3 + dt_ * ((H_vap - C_dn) / B_dn - Q_b);
                const bool up_open = V_up_new > 0.0;
                const bool dn_open = V_dn_new > 0.0;
                ns.up_cavity_volume_ft3 = up_open ? V_up_new : 0.0;
                ns.dn_cavity_volume_ft3 = dn_open ? V_dn_new : 0.0;
                if (!up_open && up_was) collapsed = true;
                if (!dn_open && dn_was) collapsed = true;
                if (up_open && dn_open) {
                    H_up = H_vap;
                    H_dn = H_vap;
                } else if (!up_open && !dn_open) {
                    H_up = std::max(H_vap, H_up_cand);
                    H_dn = std::max(H_vap, H_dn_cand);
                } else if (!up_open && dn_open) {
                    const double Q_dev = solve_Q_for_H_dn(H_vap);
                    H_dn = H_vap;
                    H_up = std::max(H_vap, C_up - B_up * Q_dev);
                } else {
                    const double Q_dev = solve_Q_for_H_up(H_vap);
                    H_up = H_vap;
                    H_dn = std::max(H_vap, C_dn + B_dn * Q_dev);
                }
            }

            ns.cavity_volume_ft3 = ns.up_cavity_volume_ft3 + ns.dn_cavity_volume_ft3;
            ns.cavity_active = (ns.cavity_volume_ft3 > 0.0);
            ns.cavity_regime = ns.cavity_active ? CavityRegime::CavityActive : CavityRegime::LiquidFull;
            if (collapsed) {
                ns.cavity_collapsed_this_step = true;
                ns.cavity_collapse_count += 1;
                ns.cavity_consecutive_collapses += 1;
            }
        };

        switch (n.type) {

        // ── Fixed-head boundaries ──────────────────────────────────────────
        case NodeType::Tank:
        case NodeType::PressureBoundary: {
            const double H_f = getInitialHead(ns);
            for (int pi : in_pipes)  set_downstream(pi, H_f);
            for (int pi : out_pipes) set_upstream(pi, H_f);
            break;
        }

        // ── Open surge tank / standpipe (free surface, F11) ──────────────
        // Supports optional throttling orifice loss (k_open > 0, Wylie & Streeter §7.3),
        // floor drain clamping (z_floor = elevation) with warning, and optional overflow
        // spill crest (overflow_elevation > elevation).
        case NodeType::Standpipe: {
            double sum_AB   = 0.0;
            double sum_AB_C = 0.0;
            for (int pi : in_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_P;
                sum_AB   += AB;
            }
            for (int pi : out_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_M;
                sum_AB   += AB;
            }
            if (sum_AB < 1e-12) break;

            const double z_floor = n.elevation;
            const double H_t = std::max(z_floor, ns.surge_level_ft);
            const double H_junc = sum_AB_C / sum_AB;

            // If drained to floor and line head is at/below floor, tank cannot supply outflow:
            // act as a regular junction (zero tank outflow) until line head rises above floor.
            if (H_t <= z_floor + 1e-9 && H_junc <= z_floor + 1e-9) {
                if (!ns.standpipe_drained) {
                    ns.standpipe_drained = true;
                    standpipe_warnings_.push_back(
                        "Standpipe '" + n.id + "' drained to floor elevation (" +
                        std::to_string(z_floor) + " ft); tank outflow stopped."
                    );
                }
                const double H_P = std::max(H_vap, H_junc);
                for (int pi : in_pipes) {
                    const int last = pipes_[pi].num_nodes - 1;
                    newH[pi][last] = H_P;
                    newV[pi][last] = (bndry[pi].C_P - H_P) / bndry[pi].B;
                }
                for (int pi : out_pipes) {
                    newH[pi][0] = H_P;
                    newV[pi][0] = (H_P - bndry[pi].C_M) / bndry[pi].B;
                }
                ns.surge_level_ft = z_floor;
                break;
            }

            double H_P = H_t;
            if (n.k_open > 0.0) {
                // Throttled standpipe orifice: H_P - H_t = K_ori * Q_net * |Q_net|
                const double d_ft  = std::max(n.diameter, 1e-2) / 12.0;
                const double A_ori = M_PI_ * (d_ft / 2.0) * (d_ft / 2.0);
                const double K_ori = n.k_open / (2.0 * g * A_ori * A_ori);
                const double rhs   = sum_AB_C - sum_AB * H_t;
                const double Q_est = quadratic_Q(sum_AB * K_ori, 1.0, rhs);
                H_P = (sum_AB_C - Q_est) / sum_AB;
            }
            H_P = std::max(H_vap, H_P);

            double net_Q = 0.0; // CFS flowing into the tank (positive = rising)
            for (int pi : in_pipes) {
                const int last = pipes_[pi].num_nodes - 1;
                newH[pi][last] = H_P;
                const double V_new = (bndry[pi].C_P - H_P) / bndry[pi].B;
                newV[pi][last] = V_new;
                net_Q += V_new * pipes_[pi].area;
            }
            for (int pi : out_pipes) {
                newH[pi][0] = H_P;
                const double V_new = (H_P - bndry[pi].C_M) / bndry[pi].B;
                newV[pi][0] = V_new;
                net_Q -= V_new * pipes_[pi].area;
            }

            // Update free-surface water level with floor and optional overflow bounds
            double H_next = H_t + (net_Q / n.tank_area) * dt_;
            if (H_next <= z_floor) {
                H_next = z_floor;
                if (!ns.standpipe_drained) {
                    ns.standpipe_drained = true;
                    standpipe_warnings_.push_back(
                        "Standpipe '" + n.id + "' drained to floor elevation (" +
                        std::to_string(z_floor) + " ft); tank outflow stopped."
                    );
                }
            }
            if (n.overflow_elevation > z_floor && H_next > n.overflow_elevation) {
                H_next = n.overflow_elevation;
                if (!ns.standpipe_overflowed) {
                    ns.standpipe_overflowed = true;
                    standpipe_warnings_.push_back(
                        "Standpipe '" + n.id + "' overflowed crest elevation (" +
                        std::to_string(n.overflow_elevation) + " ft)."
                    );
                }
            }
            ns.surge_level_ft = H_next;
            break;
        }

        // ── Hydropneumatic surge tank (closed, pressurized vessel) ────────
        // Physics (Wylie & Streeter §7.5):
        //   Polytropic gas law:  C = H_g_abs · V_g^n   (constant, set at init)
        //   Orifice headloss:    H_P − H_tank = K·Q·|Q|
        //     K_in  = 1/(2g·(C_in ·A_ori)²)   (water entering, gas compresses)
        //     K_out = 1/(2g·(C_out·A_ori)²)   (water leaving,  gas expands)
        //   Quadratic in Q_net:  sum_AB·K·Q² + Q − C_eq = 0
        //     where  C_eq = sum_AB_C − sum_AB·H_tank
        case NodeType::HydropneumaticTank: {
            const double H_ATM_FT = atmospheric_head_ft_;

            // Orifice area — uses NodeInput::diameter (inches)
            const double d_ft  = n.diameter / 12.0;
            const double A_ori = M_PI_ * (d_ft / 2.0) * (d_ft / 2.0);

            // Aggregate MOC characteristics from all connecting pipes
            double sum_AB   = 0.0;
            double sum_AB_C = 0.0;
            for (int pi : in_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_P;
                sum_AB   += AB;
            }
            for (int pi : out_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_M;
                sum_AB   += AB;
            }
            if (sum_AB < 1e-12) break;  // isolated node — skip

            // Current tank piezometric head from polytropic gas law (explicit):
            //   H_g_abs = C / V_g^n
            //   H_tank  = H_g_abs − H_atm + elevation   (gauge piezometric, ft)
            const double H_g_abs = ns.gas_constant /
                std::pow(std::max(ns.gas_volume_ft3, 1e-9), n.polytropic_n);
            const double H_tank  = H_g_abs - H_ATM_FT + n.elevation;

            // Orifice loss coefficients  K = 1 / (2g·(Cd·A)²)
            const double K_in  = 1.0 / (2.0 * g *
                std::pow(std::max(n.loss_coeff_in,  1e-9) * A_ori, 2.0));
            const double K_out = 1.0 / (2.0 * g *
                std::pow(std::max(n.loss_coeff_out, 1e-9) * A_ori, 2.0));

            // C_eq = sum_AB_C − sum_AB·H_tank  (positive = pipeline > tank → inflow)
            const double C_eq = sum_AB_C - sum_AB * H_tank;
            const double K    = (C_eq >= 0.0) ? K_in : K_out;  // asymmetric
            const double Keq  = K * sum_AB;

            // Check if already at limits and flow direction is trying to violate the bounds:
            const bool is_empty = (ns.gas_volume_ft3 >= n.tank_volume - 1e-5);
            const bool is_full  = (ns.gas_volume_ft3 <= 1e-5);

            double Q_net = 0.0;
            if (is_empty && C_eq < 0.0) {
                // Tank is empty, trying to draw water out -> clamp to 0
                Q_net = 0.0;
            } else if (is_full && C_eq > 0.0) {
                // Tank is full, trying to push water in -> clamp to 0
                Q_net = 0.0;
            } else {
                // Solve standard quadratic: Keq·Q² + Q − C_eq = 0
                if (Keq < 1e-12) {
                    Q_net = C_eq;  // zero orifice resistance → H_P = H_tank
                } else if (C_eq >= 0.0) {
                    Q_net = (-1.0 + std::sqrt(1.0 + 4.0 * Keq * C_eq)) / (2.0 * Keq);
                } else {
                    Q_net = ( 1.0 - std::sqrt(1.0 - 4.0 * Keq * C_eq)) / (2.0 * Keq);
                }

                // Limit Q_net if it would cross the empty/full boundary within this time step
                if (Q_net > 0.0) {
                    // Inflow (water enters, gas volume V_g decreases)
                    const double max_inflow = (ns.gas_volume_ft3 - 1e-5) / dt_;
                    if (max_inflow < 0.0) {
                        Q_net = 0.0;
                    } else if (Q_net > max_inflow) {
                        Q_net = max_inflow;
                    }
                } else if (Q_net < 0.0) {
                    // Outflow (water leaves, gas volume V_g increases)
                    const double max_outflow = (ns.gas_volume_ft3 - (n.tank_volume - 1e-5)) / dt_;
                    if (max_outflow > 0.0) {
                        Q_net = 0.0;
                    } else if (Q_net < max_outflow) {
                        Q_net = max_outflow;
                    }
                }
            }

            // Pipeline head at the connection node
            double H_P = (sum_AB_C - Q_net) / sum_AB;
            if (H_P < H_vap) {
                H_P   = H_vap;
                Q_net = sum_AB_C - sum_AB * H_vap;
            }

            for (int pi : in_pipes)  set_downstream(pi, H_P);
            for (int pi : out_pipes) set_upstream  (pi, H_P);

            // Update gas volume:  Q_net > 0 ⟹ water enters ⟹ V_g decreases
            ns.gas_volume_ft3 = std::max(0.0,
                std::min(ns.gas_volume_ft3 - Q_net * dt_, n.tank_volume));

            // Store transient metrics
            const double H_g_abs_new = ns.gas_constant /
                std::pow(std::max(ns.gas_volume_ft3, 1e-9), n.polytropic_n);
            ns.gas_pressure_psi = (H_g_abs_new - 33.9) / psi_to_ft_;
            ns.tank_flow_gpm = Q_net / GPM_TO_CFS;
            break;
        }

        // ── Air valve with finite admission / release and trapped air ─────
        // The node contains a trapped air pocket. Water exchange with the pipe
        // changes pocket volume, while the air valve exchanges mass with the
        // atmosphere through asymmetric orifices:
        //   - large admission port: NodeInput::diameter
        //   - small release port  : NodeInput::air_release_diameter
        //
        // Current implementation uses an isothermal ideal-gas surrogate
        // M = H_abs * V, which is sufficient to capture finite inflow/outflow
        // and delayed repressurisation from a trapped pocket.
        case NodeType::AirValve: {
            const double H_ATM_FT = atmospheric_head_ft_;
            // Air comes in at open-air pressure only (below H_open). air_release_head is a back
            // pressure on the vent: air goes out only above H_vent, and is held in between.
            const double back_ft = std::max(0.0, n.air_release_head);
            const double H_open = n.elevation;
            const double H_vent = n.elevation + back_ft;
            const double p_atm_abs = RHO_WATER_G * H_ATM_FT;
            const double p_vent_abs = RHO_WATER_G * (H_ATM_FT + back_ft);
            const double rho_atm = (RHO_WATER_G * H_ATM_FT) / (R_AIR * T_ATM_R);

            double sum_AB_C = 0.0, sum_AB = 0.0;
            for (int pi : in_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_P;
                sum_AB   += AB;
            }
            for (int pi : out_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_M;
                sum_AB   += AB;
            }
            if (sum_AB <= 1e-12) {
                ns.actual_demand = 0.0;
                break;
            }

            const double Q_dem = n.demand * GPM_TO_CFS;
            const double H_junc = (sum_AB_C - Q_dem) / sum_AB;
            const bool clamp_to_vapor =
                (cavitation_model_ == CavitationModel::LegacyClamp) ||
                (cavitation_model_ == CavitationModel::DVCM);

            const double V0 = std::max(0.0, ns.gas_volume_ft3);
            const double M0 = std::max(0.0, ns.gas_constant);
            const bool pocket_active = (V0 > 1e-6);

            const double admit_d_ft = std::max(0.0, n.diameter) / 12.0;
            const double release_d_ft = std::max(0.0, n.air_release_diameter) / 12.0;
            const double anti_slam_d_ft = std::max(0.0, n.air_anti_slam_diameter) / 12.0;
            const double A_admit = M_PI_ * 0.25 * admit_d_ft * admit_d_ft;
            const double A_release = M_PI_ * 0.25 * release_d_ft * release_d_ft;
            const double A_anti_slam = M_PI_ * 0.25 * anti_slam_d_ft * anti_slam_d_ft;
            const bool has_anti_slam = (A_anti_slam > A_release + 1e-15);
            const double dp_switch_psf =
                std::max(1e-6, (n.air_float_switch_psi > 0.0 ? n.air_float_switch_psi : 1.0)) * 144.0;
            const double n_poly = std::max(1.0, n.air_polytropic_n);
            const bool use_polytropic = (n_poly > 1.0 + 1e-12);
            const double C_in = std::max(n.loss_coeff_in, 1e-9);
            const double C_out = std::max(n.loss_coeff_out, 1e-9);

            if (!pocket_active && (H_junc >= H_open || A_admit <= 1e-15)) {
                const double H_closed = clamp_to_vapor ? std::max(H_vap, H_junc) : H_junc;
                for (int pi : in_pipes)  set_downstream(pi, H_closed);
                for (int pi : out_pipes) set_upstream  (pi, H_closed);
                ns.actual_demand = n.demand;
                ns.gas_volume_ft3 = 0.0;
                ns.gas_constant = 0.0;
                ns.air_loss_rate_gpm = 0.0;
                ns.gas_pressure_psi = 0.0;
                break;
            }

            // Coupled implicit air-pocket equilibrium:
            //   net_Q(H) = sum_AB * (H_junc - H)
            //   V_new(H) = V0 - net_Q(H) * dt_ = V0 + sum_AB * (H - H_junc) * dt_
            const double Aq = sum_AB * dt_;
            const double H_zero = H_junc - (V0 / Aq);

            auto pocketPressure = [&](double M_val, double V_val) -> double {
                if (!use_polytropic) {
                    return (M_val * R_AIR * T_ATM_R) / V_val;
                }
                const double rho = std::max(1e-12, M_val / V_val);
                const double rho_ratio = rho / std::max(1e-12, rho_atm);
                return p_atm_abs * std::pow(rho_ratio, n_poly);
            };

            auto evalPocketAtHead = [&](double H, double& V_out, double& M_out, double& p_out) -> double {
                V_out = std::max(1e-12, V0 + Aq * (H - H_junc));
                const double H_abs_cand = std::max(1e-6, (H - n.elevation) + H_ATM_FT);
                const double p_cand = RHO_WATER_G * H_abs_cand;
                const double M_atm_eq = (p_atm_abs * V_out) / (R_AIR * T_ATM_R);

                if (H < H_open - 1e-12) {
                    const double pr = std::min(1.0, std::max(0.0, p_cand / p_atm_abs));
                    const double m_dot_in = computeCompressibleAirFlow(C_in, A_admit, p_atm_abs, pr, T_ATM_R);
                    // Passive atmospheric admission cannot pressurise the pocket above p_atm_abs.
                    M_out = std::min(M0 + m_dot_in * dt_, std::max(M0, M_atm_eq));
                    p_out = pocketPressure(M_out, V_out);
                } else if (H > H_vent + 1e-12) {
                    const double pr = std::min(1.0, std::max(0.0, p_vent_abs / p_cand));
                    const double dp_psf = std::max(0.0, p_cand - p_vent_abs);
                    // Dual-stage anti-slam float: rapid bulk exhaust below dp_switch_psf,
                    // throttling to small air_release_diameter once float lifts.
                    const double A_eff_out = (has_anti_slam && dp_psf < dp_switch_psf) ? A_anti_slam : A_release;
                    const double T_cand = use_polytropic
                        ? (T_ATM_R * std::pow(std::max(1e-12, p_cand / p_atm_abs), (n_poly - 1.0) / n_poly))
                        : T_ATM_R;
                    const double m_dot_out = computeCompressibleAirFlow(C_out, A_eff_out, p_cand, pr, T_cand);
                    // Passive venting cannot depressurise the pocket below the vent back pressure.
                    const double M_vent_eq = back_ft > 0.0
                        ? M_atm_eq * std::pow(p_vent_abs / p_atm_abs, 1.0 / n_poly)
                        : M_atm_eq;
                    M_out = std::max(std::min(M0, M_vent_eq), std::max(0.0, M0 - m_dot_out * dt_));
                    p_out = pocketPressure(M_out, V_out);
                } else {
                    M_out = M0;
                    p_out = pocketPressure(M_out, V_out);
                }

                const double H_pocket = n.elevation + (p_out / RHO_WATER_G) - H_ATM_FT;
                return H_pocket - H;
            };

            const double V_eps = 1e-8;
            const double H_zero_eps = H_junc - ((V0 - V_eps) / Aq);
            const double H_lo = clamp_to_vapor ? std::max(H_vap, H_zero_eps) : H_zero_eps;

            double V_after = 0.0, M_after = 0.0, p_pocket = p_atm_abs;
            double H_P = H_lo;
            bool pocket_closed_this_step = false;

            const double f_lo = evalPocketAtHead(H_lo, V_after, M_after, p_pocket);
            if (f_lo <= 0.0) {
                if (H_zero >= H_open - 1e-9) {
                    // All remaining air mass vents as V reaches 0; liquid columns rejoin cleanly.
                    H_P = clamp_to_vapor ? std::max(H_vap, H_zero) : H_zero;
                    pocket_closed_this_step = true;
                } else {
                    // Clamped at vapor pressure (undersized admission port under deep column separation).
                    H_P = H_lo;
                }
            } else {
                double H_hi = H_vent;
                double V_hi = 0.0, M_hi = 0.0, p_hi = p_atm_abs;
                if (H_hi <= H_lo || evalPocketAtHead(H_hi, V_hi, M_hi, p_hi) > 0.0) {
                    const double H_off = H_ATM_FT - n.elevation;
                    const double K0 = (M0 * R_AIR * T_ATM_R) / RHO_WATER_G;
                    const double H_mid_q = 0.5 * (H_zero - H_off);
                    const double dH_q = 0.5 * (H_zero + H_off);
                    const double H_no_vent = H_mid_q + std::sqrt(dH_q * dH_q + (K0 / Aq));
                    H_hi = std::max(H_lo, std::max(H_vent, H_no_vent)) + 1.0;
                    while (evalPocketAtHead(H_hi, V_hi, M_hi, p_hi) > 0.0) {
                        H_hi = H_lo + 2.0 * (H_hi - H_lo) + 10.0;
                    }
                }

                double a = H_lo;
                double b = H_hi;
                for (int iter = 0; iter < 60; ++iter) {
                    const double mid = 0.5 * (a + b);
                    const double f_mid = evalPocketAtHead(mid, V_after, M_after, p_pocket);
                    if (std::abs(f_mid) <= 1e-11 || (b - a) <= 1e-11) {
                        a = b = mid;
                        break;
                    }
                    if (f_mid > 0.0) {
                        a = mid;
                    } else {
                        b = mid;
                    }
                }
                H_P = 0.5 * (a + b);
                evalPocketAtHead(H_P, V_after, M_after, p_pocket);
                if (V_after <= 1e-6) {
                    pocket_closed_this_step = true;
                }
            }

            if (clamp_to_vapor && H_P < H_vap) H_P = H_vap;

            for (int pi : in_pipes) {
                const int last = pipes_[pi].num_nodes - 1;
                newH[pi][last] = H_P;
                newV[pi][last] = (bndry[pi].C_P - H_P) / bndry[pi].B;
            }
            for (int pi : out_pipes) {
                newH[pi][0] = H_P;
                newV[pi][0] = (H_P - bndry[pi].C_M) / bndry[pi].B;
            }

            if (pocket_closed_this_step) {
                const double dM_out = std::max(0.0, M0);
                const double Q_air_cfs = (dt_ > 1e-12 && rho_atm > 1e-12) ? (dM_out / (rho_atm * dt_)) : 0.0;
                ns.gas_volume_ft3 = 0.0;
                ns.gas_constant = 0.0;
                ns.air_loss_rate_gpm = Q_air_cfs * 448.831;
                ns.air_cumulative_loss_gal += (dM_out / std::max(rho_atm, 1e-12)) * 7.48052;
                ns.gas_pressure_psi = 0.0;
            } else {
                const double dM_out = (H_P > H_vent + 1e-9) ? std::max(0.0, M0 - M_after) : 0.0;
                const double Q_air_cfs = (dt_ > 1e-12 && rho_atm > 1e-12) ? (dM_out / (rho_atm * dt_)) : 0.0;
                ns.gas_volume_ft3 = V_after;
                ns.gas_constant = M_after;
                ns.air_loss_rate_gpm = Q_air_cfs * 448.831;
                ns.air_cumulative_loss_gal += (dM_out / std::max(rho_atm, 1e-12)) * 7.48052;
                const double H_pocket_abs = std::max(1e-6, p_pocket / RHO_WATER_G);
                ns.gas_pressure_psi = (H_pocket_abs - H_ATM_FT) / psi_to_ft_;
            }
            ns.actual_demand = n.demand;
            break;
        }

        case NodeType::SurgeReliefValve:
        case NodeType::SurgeAnticipationValve: {
            double sum_AB = 0.0;
            double sum_AB_C = 0.0;
            for (int pi : in_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_P;
                sum_AB   += AB;
            }
            for (int pi : out_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_M;
                sum_AB   += AB;
            }
            if (sum_AB < 1e-12) break; // isolated node — skip

            const double Q_dem = n.demand * GPM_TO_CFS;
            const double H_junc = (sum_AB_C - Q_dem) / sum_AB;
            // F8: separate trigger head (set_head) from initial hydraulic head (head).
            const double H_trigger = (n.set_head > 0.0) ? n.set_head : n.head;

            const double d_ft = n.diameter / 12.0;
            const double A_srv = M_PI_ * (d_ft / 2.0) * (d_ft / 2.0);
            const double Cd = (n.loss_coeff_out > 1e-6) ? n.loss_coeff_out : 0.6;
            const double C_orifice_full = Cd * A_srv * std::sqrt(2.0 * G_FT_S2);

            auto solve_srv_head = [&](double pos, double& out_Q) -> double {
                if (pos <= 1e-9) {
                    out_Q = 0.0;
                    return H_junc;
                }
                const double C_orif = pos * C_orifice_full;
                const double coeff_A = sum_AB;
                const double coeff_B = C_orif;
                const double coeff_C = sum_AB * n.elevation - sum_AB_C + Q_dem;
                const double disc = coeff_B * coeff_B - 4.0 * coeff_A * coeff_C;
                if (disc >= 0.0) {
                    const double X = (-coeff_B + std::sqrt(disc)) / (2.0 * coeff_A);
                    if (X >= 0.0) {
                        out_Q = C_orif * X;
                        return X * X + n.elevation;
                    }
                }
                out_Q = 0.0;
                return H_junc;
            };

            // Pilot senses actual line head at current valve opening (not closed stagnation head).
            double Q_sense = 0.0;
            const double prev_pos = ns.valve_position;
            const double H_sense = solve_srv_head(prev_pos, Q_sense);

            // Smooth proportional opening/closing (no bang-bang chatter):
            // target opening scales over a 10% overpressure band (min 5 ft),
            // rate-limited by opening_time and closing_time.
            const double overpressure_band_ft =
                std::max(5.0, 0.10 * std::max(1.0, H_trigger - n.elevation));
            const double pos_high = (H_sense > H_trigger)
                ? std::clamp((H_sense - H_trigger) / overpressure_band_ft, 0.0, 1.0)
                : 0.0;

            double pos_low = 0.0;
            if (n.type == NodeType::SurgeAnticipationValve && n.low_set_head > 0.0) {
                if (!ns.sav_low_latched && H_sense < n.low_set_head) {
                    // Edge-triggered low-pressure anticipation trip: open and hold for sav_hold_time
                    // so the valve's own discharge drawdown cannot infinitely re-latch it open.
                    ns.sav_low_latched = true;
                    ns.sav_hold_remaining_s = std::max(0.0, n.sav_hold_time);
                }
                if (ns.sav_hold_remaining_s > 0.0) {
                    pos_low = 1.0;
                    ns.sav_hold_remaining_s = std::max(0.0, ns.sav_hold_remaining_s - dt_);
                }
            }

            const double pos_target = std::max(pos_high, pos_low);

            if (pos_target > prev_pos) {
                const double t_open = std::max(dt_, n.opening_time);
                ns.valve_position = std::min(pos_target, prev_pos + dt_ / t_open);
            } else if (pos_target < prev_pos) {
                const double t_close = std::max(dt_, n.closing_time);
                ns.valve_position = std::max(pos_target, prev_pos - dt_ / t_close);
            }
            ns.valve_position = std::clamp(ns.valve_position, 0.0, 1.0);
            ns.valve_velocity = (ns.valve_position - prev_pos) / std::max(dt_, 1e-12);

            double Q_srv = 0.0;
            const double H_P = solve_srv_head(ns.valve_position, Q_srv);
            if (n.type == NodeType::SurgeAnticipationValve &&
                ns.sav_low_latched &&
                ns.sav_hold_remaining_s <= 0.0 &&
                ns.valve_position <= 1e-6 &&
                H_P >= n.low_set_head) {
                ns.sav_low_latched = false;
            }

            for (int pi : in_pipes) {
                set_downstream(pi, H_P);
            }
            for (int pi : out_pipes) {
                set_upstream(pi, H_P);
            }

            ns.actual_demand = n.demand + Q_srv / GPM_TO_CFS;
            ns.tank_flow_gpm = Q_srv / GPM_TO_CFS;
            break;
        }

        // ── Check valve ────────────────────────────────────────────────────
        // Ideal one-way inline device: forward flow only, zero loss when open.
        // Reverse-flow tendency closes the device; dynamic Thorley models (F10)
        // permit reverse flow up to V_R(|dV/dt|) before seating and generating slam surge.
        case NodeType::CheckValve: {
            // Orientation-free closure dynamics (F5 + F10)
            if (ns.has_resolved_ports && ns.dn_port.pipe_idx >= 0) {
                const DevicePort pUp = ns.up_port;
                const DevicePort pDn = ns.dn_port;
                const double C_up = port_C(pUp);
                const double C_dn = port_C(pDn);
                const double B_up = port_Bc(pUp);
                const double B_dn = port_Bc(pDn);
                const double B_eq = B_up + B_dn;
                const double diam_ft = n.diameter / 12.0;
                const double A_v     = M_PI_ * (diam_ft / 2.0) * (diam_ft / 2.0);
                const double C_eq_phys = C_up - C_dn;

                if (n.check_valve_type == CheckValveType::Ideal) {
                    // Backward-compatible ideal instant-blocking check valve
                    double C_eq = n.flipped ? (C_dn - C_up) : (C_up - C_dn);
                    double Q_tendency = (B_eq > 1e-12) ? (C_eq / B_eq) : 0.0;

                    double closure_time = std::max(1e-6, n.closure_time);
                    double pos = ns.valve_position;
                    double vel = ns.valve_velocity;
                    bool closing = ns.is_closing;

                    if (Q_tendency < -1e-8) {
                        closing = true;
                    } else if (Q_tendency > 1e-8) {
                        closing = false;
                    }

                    if (closing) {
                        pos = pos * std::exp(-dt_ / closure_time);
                        vel = (pos - ns.valve_position) / dt_;
                    } else {
                        pos = 1.0 - (1.0 - pos) * std::exp(-dt_ / closure_time);
                        vel = (pos - ns.valve_position) / dt_;
                    }
                    pos = std::clamp(pos, 0.0, 1.0);

                    ns.valve_position = pos;
                    ns.valve_velocity = vel;
                    ns.is_closing = closing;

                    // The disc's own loss when fully open (k_open), as for the dynamic types, and the loss of closing.
                    double K = (pos > 1e-3) ? ((1.0 + std::max(0.0, n.k_open)) / (pos * pos) - 1.0) : 1e12;
                    const double K_eq = K / (2.0 * g * A_v * A_v);

                    double Q = quadratic_Q(K_eq, B_eq, C_eq_phys);
                    if (n.flipped) Q = std::min(0.0, Q);
                    else           Q = std::max(0.0, Q);

                    double H_up = C_up - B_up * Q;
                    double H_dn = C_dn + B_dn * Q;

                    if (cavitation_model_ == CavitationModel::DVCM) {
                        auto clamp_cv = [&](double q_val) { return n.flipped ? std::min(0.0, q_val) : std::max(0.0, q_val); };
                        apply_device_dvcm(
                            C_up, C_dn, B_up, B_dn, H_up, H_dn,
                            [&](double h_dn_f) { return clamp_cv(quadratic_Q(K_eq, B_up, C_up - h_dn_f)); },
                            [&](double h_up_f) { return clamp_cv(quadratic_Q(K_eq, B_dn, h_up_f - C_dn)); },
                            [&]() { return 0.0; }
                        );
                    } else {
                        if (H_dn < H_vap) {
                            H_dn = H_vap;
                            Q    = quadratic_Q(K_eq, B_up, C_up - H_vap);
                            if (n.flipped) Q = std::min(0.0, Q);
                            else           Q = std::max(0.0, Q);
                            H_up = C_up - B_up * Q;
                        }
                        if (H_up < H_vap) {
                            H_up = H_vap;
                            Q    = quadratic_Q(K_eq, B_dn, H_vap - C_dn);
                            if (n.flipped) Q = std::min(0.0, Q);
                            else           Q = std::max(0.0, Q);
                            H_dn = C_dn + B_dn * Q;
                        }
                    }

                    set_port(pUp, H_up);
                    set_port(pDn, H_dn);
                } else {
                    // Dynamic Thorley check-valve model (F10):
                    // Allows reverse flow through the swinging disc up to V_R(|dV/dt|),
                    // then seats abruptly, generating the physical slam surge a*V_R/g.
                    const double sign = n.flipped ? -1.0 : 1.0;
                    const double A_ref = std::max(pipes_[pUp.pipe_idx].area, 1e-9);
                    const double K_open_eq = (n.k_open > 0.0)
                        ? (n.k_open / (2.0 * g * A_v * A_v))
                        : 0.0;
                    const double prev_pos = ns.valve_position;

                    double Q = 0.0;
                    bool closed_now = ns.cv_closed;

                    if (ns.cv_slam_next_step) {
                        ns.cv_slam_next_step = false;
                        ns.cv_closed = true;
                        closed_now = true;
                        ns.valve_position = 0.0;
                        ns.is_closing = false;
                        Q = 0.0;
                    } else if (ns.cv_closed) {
                        const double Q_open = quadratic_Q(K_open_eq, B_eq, C_eq_phys);
                        if (sign * Q_open > 1e-8) {
                            // Forward driving head reopens the disc
                            ns.cv_closed = false;
                            closed_now = false;
                            ns.cv_decel_fps2 = 0.0;
                            ns.cv_vr_target_fps = 0.0;
                            ns.valve_position = 1.0;
                            ns.is_closing = false;
                            Q = Q_open;
                        } else {
                            closed_now = true;
                            ns.valve_position = 0.0;
                            ns.is_closing = false;
                            Q = 0.0;
                        }
                    } else {
                        const double Q_unclamped = quadratic_Q(K_open_eq, B_eq, C_eq_phys);
                        const double V_curr = (sign * Q_unclamped) / A_ref;
                        const double decel_inst = (ns.cv_prev_v_fps - V_curr) / dt_;

                        if (V_curr > 0.0) {
                            if (decel_inst > 0.0) {
                                ns.cv_decel_fps2 = (ns.cv_decel_fps2 > 0.0)
                                    ? (0.5 * ns.cv_decel_fps2 + 0.5 * decel_inst)
                                    : decel_inst;
                            }
                            ns.valve_position = 1.0;
                            ns.is_closing = (decel_inst > 0.0);
                            Q = Q_unclamped;
                        } else {
                            if (ns.cv_vr_target_fps <= 0.0) {
                                const double decel_eff = (ns.cv_decel_fps2 > 1e-6)
                                    ? ns.cv_decel_fps2
                                    : std::max(decel_inst, 0.0);
                                ns.cv_vr_target_fps = evaluate_check_valve_vr(n, decel_eff);
                                ns.cv_last_closure_decel_fps2 = decel_eff;
                            }
                            const double vr_target = ns.cv_vr_target_fps;
                            const double v_rev = -V_curr;

                            if (vr_target <= 1e-9) {
                                ns.cv_closed = true;
                                closed_now = true;
                                ns.valve_position = 0.0;
                                ns.is_closing = false;
                                Q = 0.0;
                            } else if (v_rev >= vr_target) {
                                if (-ns.cv_prev_v_fps < vr_target * 0.99) {
                                    // Reach exact target reverse velocity V_R on this step,
                                    // then snap shut on the next step for exact a*V_R/g slam.
                                    Q = -sign * vr_target * A_ref;
                                    ns.cv_last_closure_vr_fps = vr_target;
                                    ns.cv_slam_next_step = true;
                                    ns.valve_position = 0.05;
                                    ns.is_closing = true;
                                } else {
                                    ns.cv_closed = true;
                                    closed_now = true;
                                    ns.cv_last_closure_vr_fps = std::max(ns.cv_last_closure_vr_fps, -ns.cv_prev_v_fps);
                                    ns.valve_position = 0.0;
                                    ns.is_closing = false;
                                    Q = 0.0;
                                }
                            } else {
                                Q = Q_unclamped;
                                ns.valve_position = std::clamp(1.0 - (v_rev / vr_target), 0.0, 1.0);
                                ns.is_closing = true;
                            }
                        }
                    }

                    ns.valve_velocity = (ns.valve_position - prev_pos) / dt_;

                    double H_up = C_up - B_up * Q;
                    double H_dn = C_dn + B_dn * Q;

                    if (cavitation_model_ == CavitationModel::DVCM) {
                        if (closed_now) {
                            apply_device_dvcm(
                                C_up, C_dn, B_up, B_dn, H_up, H_dn,
                                [&](double) { return 0.0; },
                                [&](double) { return 0.0; },
                                [&]() { return 0.0; }
                            );
                        } else {
                            apply_device_dvcm(
                                C_up, C_dn, B_up, B_dn, H_up, H_dn,
                                [&](double h_dn_f) { return quadratic_Q(K_open_eq, B_up, C_up - h_dn_f); },
                                [&](double h_up_f) { return quadratic_Q(K_open_eq, B_dn, h_up_f - C_dn); },
                                [&]() { return 0.0; }
                            );
                        }
                    } else {
                        if (H_dn < H_vap) {
                            H_dn = H_vap;
                            Q = closed_now ? 0.0 : quadratic_Q(K_open_eq, B_up, C_up - H_vap);
                            H_up = C_up - B_up * Q;
                        }
                        if (H_up < H_vap) {
                            H_up = H_vap;
                            Q = closed_now ? 0.0 : quadratic_Q(K_open_eq, B_dn, H_vap - C_dn);
                            H_dn = C_dn + B_dn * Q;
                        }
                    }

                    const double Q_eff = (B_up > 1e-12) ? ((C_up - H_up) / B_up) : Q;
                    ns.cv_prev_v_fps = (sign * Q_eff) / A_ref;

                    set_port(pUp, H_up);
                    set_port(pDn, H_dn);
                }
            } else {
                throw std::runtime_error("Unresolved CheckValve topology on node '" + n.id + "'.");
            }
            break;
        }

        // ── Pressure-control valves (PRV / PSV / PBV) ─────────────────────
        // NodeInput::head stores the control target in ft HGL:
        //   PRV → downstream piezometric head setpoint
        //   PSV → upstream piezometric head setpoint
        //   PBV → required head drop across the valve (ft)
        case NodeType::PRV:
        case NodeType::PSV:
        case NodeType::PBV: {
            if (ns.has_resolved_ports && ns.dn_port.pipe_idx >= 0) {
                const DevicePort pUp = ns.up_port;
                const DevicePort pDn = ns.dn_port;
                const int bIn  = pUp.pipe_idx;
                const int bOut = pDn.pipe_idx;
                const double C_up = port_C(pUp);
                const double C_dn = port_C(pDn);
                const double Bi   = port_Bc(pUp);
                const double Bo   = port_Bc(pDn);
                const double B_eq = Bi + Bo;
                const double C_eq = C_up - C_dn;

                if (n.current_setting < 99.9) {
                    const double tau_eff = std::max(1e-8, evaluate_valve_tau(n, n.current_setting));
                    const double K = (1.0 / (tau_eff * tau_eff)) - 1.0;
                    const double diam_ft = n.diameter / 12.0;
                    const double A_v     = M_PI_ * (diam_ft / 2.0) * (diam_ft / 2.0);
                    const double K_eq    = K / (2.0 * g * A_v * A_v);

                    double Q = quadratic_Q(K_eq, B_eq, C_eq);

                    double H_up = C_up - Bi * Q;
                    double H_dn = C_dn + Bo * Q;

                    if (cavitation_model_ == CavitationModel::DVCM) {
                        apply_device_dvcm(
                            C_up, C_dn, Bi, Bo, H_up, H_dn,
                            [&](double h_dn_f) { return quadratic_Q(K_eq, Bi, C_up - h_dn_f); },
                            [&](double h_up_f) { return quadratic_Q(K_eq, Bo, h_up_f - C_dn); },
                            [&]() { return 0.0; }
                        );
                    } else {
                        if (H_dn < H_vap) {
                            H_dn = H_vap;
                            Q    = quadratic_Q(K_eq, Bi, C_up - H_vap);
                            H_up = C_up - Bi * Q;
                        }
                        if (H_up < H_vap) {
                            H_up = H_vap;
                            Q    = quadratic_Q(K_eq, Bo, H_vap - C_dn);
                            H_dn = C_dn + Bo * Q;
                        }
                    }

                    set_port(pUp, H_up);
                    set_port(pDn, H_dn);
                } else {
                    double Q_open = (B_eq > 1e-12) ? (C_eq / B_eq) : 0.0;
                    double H_up_open = C_up - Bi * Q_open;
                    double H_dn_open = C_dn + Bo * Q_open;

                    double Q    = Q_open;
                    double H_up = H_up_open;
                    double H_dn = H_dn_open;
                    const double H_set = n.head;
                    constexpr double reg_tol = 1e-4;

                    if (n.type == NodeType::PRV) {
                        if (H_dn_open > H_set + reg_tol) {
                            const double Q_reg = (H_set - C_dn) / std::max(Bo, 1e-12);
                            if (Q_reg < 0.0) {
                                Q    = 0.0;
                                H_up = C_up;
                                H_dn = C_dn;
                            } else {
                                Q    = Q_reg;
                                H_dn = H_set;
                                H_up = C_up - Bi * Q;
                            }
                        } else {
                            if (Q_open < 0.0) {
                                Q    = 0.0;
                                H_up = C_up;
                                H_dn = C_dn;
                            } else {
                                Q    = Q_open;
                                H_up = H_up_open;
                                H_dn = H_dn_open;
                            }
                        }
                    } else if (n.type == NodeType::PSV) {
                        if (H_up_open < H_set - reg_tol) {
                            const double Q_reg = (C_up - H_set) / std::max(Bi, 1e-12);
                            if (Q_reg < 0.0) {
                                Q    = 0.0;
                                H_up = C_up;
                                H_dn = C_dn;
                            } else {
                                Q    = Q_reg;
                                H_up = H_set;
                                H_dn = C_dn + Bo * Q;
                            }
                        } else {
                            if (Q_open < 0.0) {
                                Q    = 0.0;
                                H_up = C_up;
                                H_dn = C_dn;
                            } else {
                                Q    = Q_open;
                                H_up = H_up_open;
                                H_dn = H_dn_open;
                            }
                        }
                    } else {
                        const double delta = H_set;
                        Q = (C_eq - delta) / std::max(B_eq, 1e-12);
                        if (Q < 0.0) {
                            Q    = 0.0;
                            H_up = C_up;
                            H_dn = C_dn;
                        } else {
                            H_up = C_up - Bi * Q;
                            H_dn = H_up - delta;
                        }
                    }

                    if (H_dn < H_vap) {
                        H_dn = H_vap;
                        Q    = (C_up - H_dn) / std::max(Bi, 1e-12);
                        H_up = C_up - Bi * Q;
                    }
                    if (H_up < H_vap) {
                        H_up = H_vap;
                        Q    = (C_up - H_up) / std::max(Bi, 1e-12);
                        H_dn = C_dn + Bo * Q;
                    }

                    set_port(pUp, H_up);
                    set_port(pDn, H_dn);
                }
            } else {
                throw std::runtime_error("Unresolved PRV/PSV/PBV topology on node '" + n.id + "'.");
            }
            break;
        }

        // ── Valve / Turbine ────────────────────────────────────────────────
        // Head loss: ΔH = K_eq · Q²   (K_eq = K / (2g·A_v²))
        // Combined with C± gives a quadratic in Q.
        case NodeType::Valve:
        case NodeType::Turbine: {
            const double tau_eff = std::max(1e-8, evaluate_valve_tau(n, n.current_setting));

            double K; // dimensionless loss coefficient
            if (n.type == NodeType::Valve && !(n.design_head > 0.0 && n.design_flow > 0.0)) {
                // Residual fully-open loss: K = k_open / tau^2 when k_open > 0;
                // else legacy K = (1 / tau^2) - 1 (zero loss at 100% open).
                if (n.k_open > 0.0) {
                    K = n.k_open / (tau_eff * tau_eff);
                } else {
                    K = (1.0 / (tau_eff * tau_eff)) - 1.0;
                }
            } else {
                // Turbine or Valve with design curve modeled as variable-K orifice from design point.
                const double A_t  = M_PI_ * std::pow(n.diameter / 24.0, 2.0); // ft²
                const double V_d  = (n.design_velocity > 1e-6)
                    ? n.design_velocity
                    : (n.design_flow * GPM_TO_CFS / std::max(A_t, 1e-9));
                const double K_base = (n.design_head * 2.0 * g)
                                    / std::pow(std::max(V_d, 0.001), 2.0);
                K = K_base / (tau_eff * tau_eff);
            }

            const double diam_ft = n.diameter / 12.0;
            const double A_v     = M_PI_ * (diam_ft / 2.0) * (diam_ft / 2.0);

            // Suter / IEC 60193 unit-speed turbine discharge characteristic (F11):
            // Q = G * Q_d * q_u(u) * sqrt(dH / H_d), where u = alpha / sqrt(dH / H_d)
            // is normalized unit speed n_11 / n_11_rated.
            // - At synchronous speed (u = 1.0): q_u = 1.0 (exact rated design point).
            // - At runaway overspeed (u = 1.8): Francis (Ns <= 2500) chokes to q_u = 0.65
            //   (-35% flow -> positive penstock surge), while axial/Kaplan (Ns >= 5500)
            //   passes extra flow q_u = 1.18 (+18% flow -> negative penstock wave).
            if (n.type == NodeType::Turbine && n.design_head > 0.0) {
                const double alpha_t = std::max(0.0, n.current_speed / 100.0);
                double dH_est = n.design_head;
                if (ns.has_resolved_ports && ns.up_port.pipe_idx >= 0 && ns.dn_port.pipe_idx >= 0) {
                    const double h_u0 = portHeadFt(ns.up_port);
                    const double h_d0 = portHeadFt(ns.dn_port);
                    if (h_u0 - h_d0 > 0.05 * n.design_head) {
                        dH_est = h_u0 - h_d0;
                    }
                }
                const double u_unit = alpha_t / std::sqrt(std::max(dH_est / n.design_head, 0.05));
                if (u_unit > 1.0) {
                    const double ns_val = n.specific_speed;
                    double q_runaway = 0.65; // Radial Francis turbine (Wylie & Streeter / Chaudhry)
                    if (ns_val >= 5500.0) {
                        q_runaway = 1.18; // Axial / Kaplan turbine
                    } else if (ns_val > 2500.0) {
                        const double w = (ns_val - 2500.0) / 3000.0;
                        q_runaway = 0.65 * (1.0 - w) + 0.90 * w;
                    }
                    // Smooth bounded Hill-chart transition from u = 1.0 (q_u = 1.0, gentle BEP slope)
                    // to u = 1.8 (q_u = q_runaway).
                    const double s_u = std::clamp((u_unit - 1.0) / 0.8, 0.0, 1.25);
                    const double s_u2 = s_u * s_u;
                    const double q_u = std::max(0.25, 1.0 + (q_runaway - 1.0) * (s_u2 / (0.25 + 0.75 * s_u2)));
                    K = K / (q_u * q_u);
                }
            }

            const double K_eq    = K / (2.0 * g * A_v * A_v);

            if (ns.has_resolved_ports && ns.dn_port.pipe_idx >= 0) {
                const DevicePort pUp = ns.up_port;
                const DevicePort pDn = ns.dn_port;
                const int bIn  = pUp.pipe_idx;
                const int bOut = pDn.pipe_idx;
                const double C_up = port_C(pUp);
                const double C_dn = port_C(pDn);
                const double B_up = port_Bc(pUp);
                const double B_dn = port_Bc(pDn);
                const double B_eq = B_up + B_dn;
                const double C_eq = C_up - C_dn;
                double Q = quadratic_Q(K_eq, B_eq, C_eq);

                double H_up = C_up - B_up * Q;
                double H_dn = C_dn + B_dn * Q;

                if (cavitation_model_ == CavitationModel::DVCM) {
                    apply_device_dvcm(
                        C_up, C_dn, B_up, B_dn, H_up, H_dn,
                        [&](double h_dn_f) { return quadratic_Q(K_eq, B_up, C_up - h_dn_f); },
                        [&](double h_up_f) { return quadratic_Q(K_eq, B_dn, h_up_f - C_dn); },
                        [&]() { return 0.0; }
                    );
                } else {
                    if (H_dn < H_vap) {
                        H_dn = H_vap;
                        Q    = quadratic_Q(K_eq, B_up, C_up - H_vap);
                        H_up = C_up - B_up * Q;
                    }
                    if (H_up < H_vap) {
                        H_up = H_vap;
                        Q    = quadratic_Q(K_eq, B_dn, H_vap - C_dn);
                        H_dn = C_dn + B_dn * Q;
                    }
                }

                set_port(pUp, H_up);
                set_port(pDn, H_dn);
            } else if (ns.has_resolved_ports && ns.up_port.pipe_idx >= 0) {
                // Orientation-free terminal valve discharging to atmosphere / tailwater (F8/F5)
                // with true volume-tracking DVCM on its upstream face (F3).
                const DevicePort pUp = ns.up_port;
                const double C_up = port_C(pUp);
                const double Bc = port_Bc(pUp);
                const double H_out = n.elevation + std::max(0.0, n.tailwater_depth);
                const double tau = std::clamp(evaluate_valve_tau(n, n.current_setting), 0.0, 1.0);

                double Q = 0.0;
                double H_up = C_up;
                if (tau > 1e-6 && C_up > H_out) {
                    const double K_eq_term = ns.terminal_valve_k_eq0 / (tau * tau);
                    Q = quadratic_Q(K_eq_term, Bc, C_up - H_out);
                    if (Q < 0.0) Q = 0.0;
                    H_up = C_up - Bc * Q;
                }
                if (cavitation_model_ == CavitationModel::DVCM) {
                    const bool up_was = ns.up_cavity_volume_ft3 > 0.0;
                    if (up_was || H_up < H_vap) {
                        const double Q_in = (C_up - H_vap) / Bc;
                        const double Q_out_val = (tau > 1e-6 && H_vap > H_out)
                            ? std::sqrt((H_vap - H_out) / std::max(ns.terminal_valve_k_eq0 / (tau * tau), 1e-12))
                            : 0.0;
                        const double V_new = ns.up_cavity_volume_ft3 + dt_ * (Q_out_val - Q_in);
                        if (V_new > 0.0) {
                            ns.up_cavity_volume_ft3 = V_new;
                            ns.cavity_volume_ft3 = V_new;
                            ns.cavity_active = true;
                            ns.cavity_regime = CavityRegime::CavityActive;
                            H_up = H_vap;
                        } else {
                            ns.up_cavity_volume_ft3 = 0.0;
                            ns.cavity_volume_ft3 = 0.0;
                            ns.cavity_active = false;
                            ns.cavity_regime = CavityRegime::LiquidFull;
                            if (up_was) {
                                ns.cavity_collapsed_this_step = true;
                                ns.cavity_collapse_count += 1;
                                ns.cavity_consecutive_collapses += 1;
                            }
                            if (H_up < H_vap) H_up = H_vap;
                        }
                    } else {
                        ns.cavity_active = false;
                        ns.cavity_volume_ft3 = 0.0;
                        ns.cavity_regime = CavityRegime::LiquidFull;
                        ns.cavity_consecutive_collapses = 0;
                    }
                } else if (H_up < H_vap) {
                    H_up = H_vap;
                }
                set_port(pUp, H_up);
            } else {
                throw std::runtime_error("Unresolved Valve/Turbine topology on node '" + n.id + "'.");
            }

            if (n.type == NodeType::Turbine) {
                const double G = n.current_setting / 100.0;
                double H_up = n.elevation;
                double H_dn = n.elevation;
                if (ns.has_resolved_ports && ns.up_port.pipe_idx >= 0) {
                    H_up = port_new_H(ns.up_port);
                }
                if (ns.has_resolved_ports && ns.dn_port.pipe_idx >= 0) {
                    H_dn = port_new_H(ns.dn_port);
                }

                const double dH = std::max(0.0, H_up - H_dn);
                const double N_rated = std::max(1.0, n.speed_rpm);
                const double H_design = std::max(1e-6, n.design_head);
                const double dH_ratio = dH / H_design;

                // Torque falls in a straight line from stall to zero at runaway (1.8 x rated speed), so
                // stall torque is 1 / (1 - 1/1.8) = 2.25 x rated for full rated torque at rated speed.
                const double T_stall = 2.25 * ns.rated_torque_ftlb * G * dH_ratio;
                const double N_runaway = 1.8 * N_rated * std::sqrt(dH_ratio);
                const double N_current = (n.current_speed / 100.0) * N_rated;

                double T_hydraulic = 0.0;
                if (N_runaway > 1e-6) {
                    T_hydraulic = T_stall * (1.0 - N_current / N_runaway);
                }

                if (n.has_power) {
                    n.current_speed = 100.0;
                } else {
                    if (n.inertia_wr2 <= 1e-6) {
                        n.current_speed = (N_runaway / N_rated) * 100.0;
                    } else {
                        const double dN_rpm = (307.486 * T_hydraulic / n.inertia_wr2) * dt_;
                        const double N_new = std::max(0.0, N_current + dN_rpm);
                        n.current_speed = (N_new / N_rated) * 100.0;
                    }
                }
            }
            break;
        }

        // ── Centrifugal pump ───────────────────────────────────────────────
        // Dimensionless four-quadrant Suter curve model:
        //   h = (alpha^2 + v^2) * WH(theta)
        //   beta = (alpha^2 + v^2) * WB(theta)
        //   theta = atan2(v, alpha)
        case NodeType::Pump: {
            const double spd = n.current_speed;
            const double H_D   = std::max(1.0, n.design_head);
            const double Q_D   = std::max(1.0, n.design_flow);
            const double Q_D_cfs = Q_D * GPM_TO_CFS;
            const double spec_speed = n.specific_speed;

            double Q = 0.0;
            double H_up = 0.0;
            double H_dn = 0.0;

            if (ns.has_resolved_ports && ns.dn_port.pipe_idx >= 0) {
                const DevicePort pUp = ns.up_port;
                const DevicePort pDn = ns.dn_port;
                const int bIn  = pUp.pipe_idx;
                const int bOut = pDn.pipe_idx;
                const double C_up = port_C(pUp);
                const double C_dn = port_C(pDn);
                const double B_in_eq = port_Bc(pUp);
                const double B_out_eq = port_Bc(pDn);
                const double B_eq = B_in_eq + B_out_eq;
                const double C_eq = C_up - C_dn;

                bool use_inertia = (!n.has_power && n.inertia_wr2 > 0.0);

                // 1D Newton-Raphson solver helper for flow Q
                auto solve_Q_1D = [&](double alpha, double C_0, double B_0) -> double {
                    double Q_sol = port_prev_Q_into(pUp);
                    for (int iter = 0; iter < 40; ++iter) {
                        double v = Q_sol / Q_D_cfs;
                        double theta = std::atan2(v, alpha);
                        double wh, wb;
                        evalPumpSuterCoefficients(ns, theta, wh, wb);

                        double d_theta = 1e-5;
                        double wh_plus, wb_plus;
                        evalPumpSuterCoefficients(ns, theta + d_theta, wh_plus, wb_plus);
                        double dwh_dtheta = (wh_plus - wh) / d_theta;

                        double alpha2_v2 = alpha * alpha + v * v;
                        if (alpha2_v2 < 1e-8) alpha2_v2 = 1e-8;

                        double h_pump = alpha2_v2 * wh;
                        double f = -C_0 + B_0 * v - h_pump;

                        if (std::abs(f) < 1e-5) {
                            break;
                        }

                        double dtheta_dQ = alpha / (alpha2_v2 * Q_D_cfs);
                        double dh_dQ = (2.0 * v / Q_D_cfs) * wh + alpha2_v2 * dwh_dtheta * dtheta_dQ;
                        double df_dQ = B_0 / Q_D_cfs - dh_dQ;

                        if (std::abs(df_dQ) < 1e-12) {
                            break;
                        }

                        Q_sol -= f / df_dQ;
                    }
                    return Q_sol;
                };

                if (use_inertia) {
                    double alpha_t = spd / 100.0;
                    double Q_t = port_prev_Q_into(pUp);

                    double rpm = std::max(1.0, n.speed_rpm);
                    double omega_D = 2.0 * M_PI_ * rpm / 60.0;
                    double I_slug = n.inertia_wr2 / g;
                    double C_I = (I_slug * omega_D > 1e-12) ? (ns.rated_torque_ftlb * dt_) / (I_slug * omega_D) : 0.0;

                    double alpha = alpha_t;
                    double Q_sol = Q_t;

                    for (int iter = 0; iter < 40; ++iter) {
                        double v = Q_sol / Q_D_cfs;
                        double theta = std::atan2(v, alpha);
                        double wh, wb;
                        evalPumpSuterCoefficients(ns, theta, wh, wb);

                        double d_theta = 1e-5;
                        double wh_plus, wb_plus;
                        evalPumpSuterCoefficients(ns, theta + d_theta, wh_plus, wb_plus);
                        double dwh_dtheta = (wh_plus - wh) / d_theta;
                        double dwb_dtheta = (wb_plus - wb) / d_theta;

                        double alpha2_v2 = alpha * alpha + v * v;
                        if (alpha2_v2 < 1e-8) alpha2_v2 = 1e-8;

                        double h_pump = alpha2_v2 * wh;
                        double beta_pump = alpha2_v2 * wb;

                        double f1 = -C_eq + B_eq * Q_sol - H_D * h_pump;
                        double f2 = alpha - alpha_t + C_I * beta_pump;

                        if (std::abs(f1) < 1e-5 && std::abs(f2) < 1e-6) {
                            break;
                        }

                        double dtheta_dQ = alpha / (alpha2_v2 * Q_D_cfs);
                        double dtheta_dalpha = -v / alpha2_v2;

                        double dh_dQ = (2.0 * v / Q_D_cfs) * wh + alpha2_v2 * dwh_dtheta * dtheta_dQ;
                        double df1_dQ = B_eq - H_D * dh_dQ;

                        double dh_dalpha = 2.0 * alpha * wh + alpha2_v2 * dwh_dtheta * dtheta_dalpha;
                        double df1_dalpha = -H_D * dh_dalpha;

                        double dbeta_dQ = (2.0 * v / Q_D_cfs) * wb + alpha2_v2 * dwb_dtheta * dtheta_dQ;
                        double df2_dQ = C_I * dbeta_dQ;

                        double dbeta_dalpha = 2.0 * alpha * wb + alpha2_v2 * dwb_dtheta * dtheta_dalpha;
                        double df2_dalpha = 1.0 + C_I * dbeta_dalpha;

                        double det = df1_dQ * df2_dalpha - df1_dalpha * df2_dQ;
                        if (std::abs(det) < 1e-12) {
                            break;
                        }

                        double dQ_update = (-f1 * df2_dalpha - (-f2) * df1_dalpha) / det;
                        double dalpha_update = (df1_dQ * (-f2) - (-f1) * df2_dQ) / det;

                        double damp = 1.0;
                        if (std::abs(dalpha_update) > 0.2) damp = 0.2 / std::abs(dalpha_update);

                        Q_sol += dQ_update * damp;
                        alpha += dalpha_update * damp;
                    }

                    Q = Q_sol;
                    alpha = std::clamp(alpha, -1.2, 1.2);
                    ns.input.current_speed = alpha * 100.0;
                } else {
                    double alpha = spd / 100.0;
                    if (!n.has_power) {
                        alpha = 0.0;
                        ns.input.current_speed = 0.0;
                    }

                    Q = solve_Q_1D(alpha, C_eq / H_D, B_eq * Q_D_cfs / H_D);
                }

                H_up = C_up - B_in_eq  * Q;
                H_dn = C_dn + B_out_eq * Q;

                if (cavitation_model_ == CavitationModel::DVCM) {
                    const double alpha = ns.input.current_speed / 100.0;
                    apply_device_dvcm(
                        C_up, C_dn, B_in_eq, B_out_eq, H_up, H_dn,
                        [&](double h_dn_f) { return solve_Q_1D(alpha, (C_up - h_dn_f) / H_D, B_in_eq * Q_D_cfs / H_D); },
                        [&](double h_up_f) { return solve_Q_1D(alpha, (h_up_f - C_dn) / H_D, B_out_eq * Q_D_cfs / H_D); },
                        [&]() { return solve_Q_1D(alpha, 0.0, 0.0); }
                    );
                } else {
                    const double alpha = ns.input.current_speed / 100.0;
                    if (H_dn < H_vap) {
                        H_dn = H_vap;
                        Q = solve_Q_1D(alpha, (C_up - H_vap) / H_D, B_in_eq * Q_D_cfs / H_D);
                        H_up = C_up - B_in_eq * Q;
                    }
                    if (H_up < H_vap) {
                        H_up = H_vap;
                        Q = solve_Q_1D(alpha, (H_vap - C_dn) / H_D, B_out_eq * Q_D_cfs / H_D);
                        H_dn = C_dn + B_out_eq * Q;
                    }
                }

                set_port(pUp, H_up);
                set_port(pDn, H_dn);
            } else {
                // Multi-pipe pump:
                double alpha = spd / 100.0;
                if (!n.has_power) {
                    alpha = 0.0;
                    ns.input.current_speed = 0.0;
                }
                const double s = alpha;
                const double s2 = s * s;

                if (s <= 0.0) {
                    for (int pi : in_pipes) {
                        double H_P = bndry[pi].C_P;
                        double V_P = 0.0;
                        if (H_P < H_vap) { H_P = H_vap; V_P = (bndry[pi].C_P - H_vap) / bndry[pi].B; }
                        set_downstream(pi, H_P);
                        newV[pi][pipes_[pi].num_nodes - 1] = V_P;
                    }
                    for (int pi : out_pipes) {
                        double H_P = bndry[pi].C_M;
                        double V_P = 0.0;
                        if (H_P < H_vap) { H_P = H_vap; V_P = (H_vap - bndry[pi].C_M) / bndry[pi].B; }
                        set_upstream(pi, H_P);
                        newV[pi][0] = V_P;
                    }
                } else if (in_pipes.empty()) {
                    // Wet-well single-pipe source pump (F11): solve parabolic pump head-flow
                    // curve H_out = H_suction + s^2 * H_shutoff - c_curve * Q * |Q| coupled
                    // with each discharge pipe's C- characteristic instead of constant head.
                    const double H_shutoff = ns.has_custom_pump_curve ? ns.pump_curve_a : (4.0 / 3.0) * H_D;
                    const double c_curve = ns.has_custom_pump_curve
                        ? (ns.pump_curve_b / (GPM_TO_CFS * GPM_TO_CFS))
                        : (H_D / (3.0 * std::max(Q_D_cfs * Q_D_cfs, 1e-12)));
                    const double H_suction = std::max(n.elevation, getInitialHead(ns) - H_D);
                    double Q_sum = 0.0;
                    for (int pi : out_pipes) {
                        const double B_out = bndry[pi].B / pipes_[pi].area;
                        const double C_M = bndry[pi].C_M;
                        double Q_p = quadratic_Q(c_curve, B_out, (H_suction + H_shutoff * s2) - C_M);
                        if (Q_p < 0.0) Q_p = 0.0;
                        double H_out = C_M + B_out * Q_p;
                        if (H_out < H_vap) {
                            H_out = H_vap;
                            Q_p = std::max(0.0, (H_vap - C_M) / B_out);
                        }
                        set_upstream(pi, H_out);
                        Q_sum += Q_p;
                    }
                    Q = std::max(0.0, Q_sum);

                    // Integrate pump deceleration speed decay if power is lost and pump has inertia
                    if (!n.has_power && n.inertia_wr2 > 0.0) {
                        double Q_gpm = Q / GPM_TO_CFS;
                        double q_ratio = (n.design_flow > 1e-6) ? Q_gpm / n.design_flow : 0.0;
                        double torque_h = ns.rated_torque_ftlb * (0.5 * s2 + 0.5 * s * q_ratio);
                        double I = n.inertia_wr2 / g;
                        double omega_0 = 2.0 * M_PI_ * std::max(1.0, n.speed_rpm) / 60.0;
                        double denom = I * omega_0;
                        double ds = 0.0;
                        if (denom > 1e-9) {
                            ds = (-torque_h / denom) * dt_;
                        }
                        double s_new = std::clamp(s + ds, 0.0, 1.0);
                        ns.input.current_speed = s_new * 100.0;
                    }
                } else {
                    // Multi-pipe header pump with suction and discharge manifolds
                    const double H_base = getInitialHead(ns);
                    const double alpha_hp = ns.has_custom_pump_curve ? ns.pump_curve_a : (4.0 / 3.0) * H_D;
                    for (int pi : in_pipes)  set_downstream(pi, std::max(H_vap, H_base - alpha_hp * s2));
                    for (int pi : out_pipes) set_upstream  (pi, std::max(H_vap, H_base + alpha_hp * s2));

                    double Q_sum = 0.0;
                    for (int pi : in_pipes) {
                        int last = pipes_[pi].num_nodes - 1;
                        Q_sum += newV[pi][last] * pipes_[pi].area;
                    }
                    Q = std::max(0.0, Q_sum);

                    if (!n.has_power && n.inertia_wr2 > 0.0) {
                        double Q_gpm = Q / GPM_TO_CFS;
                        double q_ratio = (n.design_flow > 1e-6) ? Q_gpm / n.design_flow : 0.0;
                        double torque_h = ns.rated_torque_ftlb * (0.5 * s2 + 0.5 * s * q_ratio);
                        double I = n.inertia_wr2 / g;
                        double omega_0 = 2.0 * M_PI_ * std::max(1.0, n.speed_rpm) / 60.0;
                        double denom = I * omega_0;
                        double ds = 0.0;
                        if (denom > 1e-9) {
                            ds = (-torque_h / denom) * dt_;
                        }
                        double s_new = std::clamp(s + ds, 0.0, 1.0);
                        ns.input.current_speed = s_new * 100.0;
                    }
                }
            }

            break;
        }

        // ── Interior junction / demand node ────────────────────────────────
        // Kirchhoff continuity: ΣQ_in − ΣQ_out = Q_demand
        // Each pipe contributes:  Q_i = (A_i / B_i) · (C_P_i − H_P)  (inflow)
        //                         Q_i = (A_i / B_i) · (H_P − C_M_i)  (outflow)
        // Summing and solving for H_P gives a linear equation.
        case NodeType::Junction:
        case NodeType::InflowNode:
        case NodeType::OutflowNode:
        default: {
            const double sign  = (n.type == NodeType::InflowNode) ? -1.0 : 1.0;
            const double Q_dem = sign * n.demand * GPM_TO_CFS; // CFS (positive = outflow)

            double sum_AB_C = 0.0, sum_AB = 0.0;
            for (int pi : in_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_P;
                sum_AB   += AB;
            }
            for (int pi : out_pipes) {
                const double AB = bndry[pi].area / bndry[pi].B;
                sum_AB_C += AB * bndry[pi].C_M;
                sum_AB   += AB;
            }

            double H_candidate = getInitialHead(ns);
            double actual_demand_gpm = n.demand;
            const bool use_pdd = (pressure_dependent_demand_ || n.pressure_dependent_demand) &&
                (n.type != NodeType::InflowNode) &&
                (Q_dem > 1e-12) &&
                (ns.pdd_ref_head_drop_ft > 1e-6);

            if (sum_AB > 1e-12) {
                if (use_pdd) {
                    // Orifice emitter PDD: Q_out(H_P) = K_e * sqrt(max(0, H_P - z)),
                    // where K_e = Q_dem / sqrt(H_0 - z).
                    const double C_net = sum_AB_C - sum_AB * n.elevation;
                    if (C_net <= 0.0) {
                        // Sub-atmospheric pressure at customer tap: orifice closes (zero backflow)
                        H_candidate = sum_AB_C / sum_AB;
                        actual_demand_gpm = 0.0;
                    } else {
                        const double K_e = Q_dem / std::sqrt(ns.pdd_ref_head_drop_ft);
                        const double disc = K_e * K_e + 4.0 * sum_AB * C_net;
                        const double x_sqrt = (2.0 * C_net) / (K_e + std::sqrt(std::max(0.0, disc)));
                        H_candidate = n.elevation + x_sqrt * x_sqrt;
                        actual_demand_gpm = (K_e * x_sqrt) / GPM_TO_CFS;
                    }
                } else {
                    H_candidate = (sum_AB_C - Q_dem) / sum_AB;
                }
            }
            double H_P = H_candidate;

            if (cavitation_model_ == CavitationModel::DVCM) {
                // True volume-tracking junction DVCM (F3: Wylie & Streeter / Bergant & Simpson):
                // hold H = H_vap strictly while V_c > 0, and return to liquid-full only when V_c <= 0.
                const bool was_active = ns.cavity_active || ns.cavity_volume_ft3 > 0.0;
                if (!was_active && H_candidate >= H_vap) {
                    ns.cavity_active = false;
                    ns.cavity_volume_ft3 = 0.0;
                    ns.cavity_regime = CavityRegime::LiquidFull;
                    ns.cavity_consecutive_collapses = 0;
                } else {
                    const double q_dem_at_vap = use_pdd ? 0.0 : Q_dem;
                    const double q_net_out_cfs = sum_AB * H_vap - sum_AB_C + q_dem_at_vap;
                    const double V_new = ns.cavity_volume_ft3 + dt_ * q_net_out_cfs;
                    if (V_new > 0.0) {
                        ns.cavity_volume_ft3 = V_new;
                        ns.cavity_active = true;
                        ns.cavity_regime = CavityRegime::CavityActive;
                        H_P = H_vap;
                        if (use_pdd) actual_demand_gpm = 0.0;
                    } else {
                        ns.cavity_volume_ft3 = 0.0;
                        ns.cavity_active = false;
                        ns.cavity_regime = CavityRegime::LiquidFull;
                        if (was_active) {
                            ns.cavity_collapsed_this_step = true;
                            ns.cavity_collapse_count += 1;
                            ns.cavity_consecutive_collapses += 1;
                        }
                        if (H_P < H_vap) H_P = H_vap;
                    }
                }
            } else {
                // LegacyClamp: simple vapor-head floor without volume tracking.
                if (H_P < H_vap) H_P = H_vap;
            }

            for (int pi : in_pipes)  set_downstream(pi, H_P);
            for (int pi : out_pipes) set_upstream  (pi, H_P);
            ns.actual_demand = actual_demand_gpm;
            break;
        }

        } // end switch
    } // end node loop

    // Commit new state
    for (int i = 0; i < num_pipes; ++i) {
        if (pipes_[i].ve_on) advanceViscoelasticState(pipes_[i], newH[i]);
        pipes_[i].V_prev = pipes_[i].V;
        pipes_[i].H.swap(newH[i]);
        pipes_[i].V.swap(newV[i]);
    }

    // Update cavity-state tracking for non-DVCM nodes (or LegacyClamp mode)
    const double P_vapor = p_vapor_ / psi_to_ft_;
    for (int ni = 0; ni < static_cast<int>(nodes_.size()); ++ni) {
        auto& ns = nodes_[ni];
        const auto& n = ns.input;

        const bool is_dvcm_supported =
            n.type == NodeType::Junction ||
            n.type == NodeType::InflowNode ||
            n.type == NodeType::OutflowNode ||
            ((n.type == NodeType::Valve || n.type == NodeType::Turbine || n.type == NodeType::CheckValve || n.type == NodeType::Pump) &&
             ns.has_resolved_ports && ns.up_port.pipe_idx >= 0);
        if (cavitation_model_ == CavitationModel::DVCM && is_dvcm_supported) {
            if (!ns.cavity_active) {
                ns.cavity_volume_ft3 = std::max(ns.cavity_volume_ft3, 0.0);
            } else {
                ns.cavity_volume_ft3 = std::max(ns.cavity_volume_ft3, 0.0);
            }
            continue;
        }

        const double H = get_node_head_by_idx(ni);

        const double P_psi = (H - n.elevation) / psi_to_ft_;
        const bool is_cavity_active = (P_psi <= P_vapor);
        const bool collapsed_this_step = ns.cavity_active && !is_cavity_active;
        ns.cavity_collapsed_this_step = collapsed_this_step;

        if (collapsed_this_step) {
            ns.cavity_collapse_count += 1;
            ns.cavity_consecutive_collapses += 1;
        } else if (!is_cavity_active) {
            ns.cavity_consecutive_collapses = 0;
        }

        ns.cavity_active = is_cavity_active;
        ns.cavity_regime = is_cavity_active ? CavityRegime::CavityActive : CavityRegime::LiquidFull;
        if (!is_cavity_active) {
            ns.cavity_volume_ft3 = 0.0;
        } else {
            ns.cavity_volume_ft3 = std::max(ns.cavity_volume_ft3, 0.0);
        }
    }

    // Per-micro-step non-finite guard (F2) + running every-step extremes (F7)
    const double t_step = t_now_ + dt_;
    for (int i = 0; i < num_pipes; ++i) {
        auto& ps = pipes_[i];
        for (int j = 0; j < ps.num_nodes; ++j) {
            const double hj = ps.H[j];
            if (!std::isfinite(hj) || !std::isfinite(ps.V[j])) {
                throw std::runtime_error(
                    "Numerical instability (non-physical state): non-finite head or velocity on pipe '" +
                    pipe_inputs_[i].id + "' at grid index " + std::to_string(j) +
                    " (t=" + std::to_string(t_step) + " s)."
                );
            }
            if (hj < ps.min_H[j]) ps.min_H[j] = hj;
            if (hj > ps.max_H[j]) ps.max_H[j] = hj;
        }
    }

    for (int ni = 0; ni < num_nodes; ++ni) {
        auto& ns = nodes_[ni];
        const auto& n = ns.input;
        const double H = get_node_head_by_idx(ni);
        const double P_psi = (H - n.elevation) / psi_to_ft_;
        if (!ns.envelope_initialized) {
            ns.envelope_initialized = true;
            ns.min_head_ft = H;
            ns.max_head_ft = H;
            ns.min_pressure_psi = P_psi;
            ns.max_pressure_psi = P_psi;
            ns.min_head_time_s = t_step;
            ns.max_head_time_s = t_step;
        } else {
            if (H < ns.min_head_ft) {
                ns.min_head_ft = H;
                ns.min_pressure_psi = P_psi;
                ns.min_head_time_s = t_step;
            }
            if (H > ns.max_head_ft) {
                ns.max_head_ft = H;
                ns.max_pressure_psi = P_psi;
                ns.max_head_time_s = t_step;
            }
        }
    }

    t_now_ = t_step;
}

// ── Pipe elevation profile helpers ────────────────────────────────────────────

double MOCSolver::interpolateElevationAtChainageFt(
    const std::vector<std::pair<double, double>>& profile,
    double chainage_ft) {
    if (profile.empty()) {
        return 0.0;
    }
    if (chainage_ft <= profile.front().first) {
        return profile.front().second;
    }
    if (chainage_ft >= profile.back().first) {
        return profile.back().second;
    }
    for (std::size_t k = 1; k < profile.size(); ++k) {
        const double x0 = profile[k - 1].first;
        const double x1 = profile[k].first;
        if (chainage_ft <= x1) {
            const double z0 = profile[k - 1].second;
            const double z1 = profile[k].second;
            const double denom = x1 - x0;
            if (std::abs(denom) < 1e-12) {
                return z1;
            }
            const double frac = (chainage_ft - x0) / denom;
            return z0 + frac * (z1 - z0);
        }
    }
    return profile.back().second;
}

void MOCSolver::getSuterCoefficients(double specific_speed, double theta, double& wh, double& wb) {
    const SuterTable* table = &SUTER_RADIAL;
    if (specific_speed <= 2700.0) {
        table = &SUTER_RADIAL;
    } else if (specific_speed <= 5500.0) {
        table = &SUTER_MIXED;
    } else {
        table = &SUTER_AXIAL;
    }

    // Convert theta (radians in [-pi, pi]) to degrees in [0, 360)
    double theta_deg = theta * 180.0 / M_PI_;
    while (theta_deg < 0.0) theta_deg += 360.0;
    while (theta_deg >= 360.0) theta_deg -= 360.0;

    double index_d = theta_deg / 15.0;
    int idx1 = static_cast<int>(std::floor(index_d)) % 24;
    int idx2 = (idx1 + 1) % 24;
    double frac = index_d - std::floor(index_d);

    wh = table->wh[idx1] * (1.0 - frac) + table->wh[idx2] * frac;
    wb = table->wb[idx1] * (1.0 - frac) + table->wb[idx2] * frac;
}

double MOCSolver::evalCustomPumpRatedHeadFt(const NodeState& ns, double q_gpm) {
    if (!ns.has_custom_pump_curve) {
        const double H_D = std::max(1.0, ns.input.design_head);
        const double Q_D = std::max(1.0, ns.input.design_flow);
        const double r = std::max(0.0, q_gpm) / Q_D;
        return (4.0 / 3.0) * H_D - (1.0 / 3.0) * H_D * r * r;
    }
    const double q = std::max(0.0, q_gpm);
    if (ns.custom_pump_power_law) {
        return ns.pump_curve_a - ns.pump_curve_b * std::pow(q, ns.pump_curve_c);
    }
    const auto& pts = ns.sorted_pump_curve;
    if (pts.empty()) {
        return 0.0;
    }
    if (q <= pts.front().first) {
        if (pts.front().first <= 1e-6) {
            return pts.front().second;
        }
        const double frac = q / pts.front().first;
        return ns.pump_curve_a + frac * (pts.front().second - ns.pump_curve_a);
    }
    for (std::size_t k = 1; k < pts.size(); ++k) {
        if (q <= pts[k].first) {
            const double dq = pts[k].first - pts[k - 1].first;
            if (dq <= 1e-12) return pts[k].second;
            const double frac = (q - pts[k - 1].first) / dq;
            return pts[k - 1].second + frac * (pts[k].second - pts[k - 1].second);
        }
    }
    // Past last tabulated point: linear decay to runout flow
    const double q_last = pts.back().first;
    const double h_last = pts.back().second;
    if (h_last <= 0.0) {
        return h_last;
    }
    const double dq_ro = std::max(1e-6, ns.pump_runout_q_gpm - q_last);
    return h_last * (1.0 - (q - q_last) / dq_ro);
}

void MOCSolver::evalPumpSuterCoefficients(const NodeState& ns, double theta, double& wh, double& wb) {
    if (!ns.has_custom_pump_curve) {
        getSuterCoefficients(ns.input.specific_speed, theta, wh, wb);
        return;
    }

    double wh_s = 0.0;
    getSuterCoefficients(ns.input.specific_speed, theta, wh_s, wb);

    double ang = std::fmod(theta, 2.0 * M_PI_);
    if (ang < 0.0) ang += 2.0 * M_PI_;

    double theta_z1 = 72.0 * M_PI_ / 180.0;
    double theta_z2 = 258.75 * M_PI_ / 180.0;
    double wh0_suter = 1.35;
    if (ns.input.specific_speed > 5500.0) {
        theta_z1 = 71.25 * M_PI_ / 180.0;
        theta_z2 = 258.0 * M_PI_ / 180.0;
        wh0_suter = 2.20;
    } else if (ns.input.specific_speed > 2700.0) {
        theta_z1 = 72.0 * M_PI_ / 180.0;
        theta_z2 = (255.0 + 15.0 * (0.05 / 0.23)) * M_PI_ / 180.0;
        wh0_suter = 1.65;
    }

    const double H_D = std::max(1.0, ns.input.design_head);
    const double Q_D = std::max(1.0, ns.input.design_flow);

    if (ang <= ns.pump_theta_runout) {
        const double c = std::cos(ang);
        const double q_gpm = Q_D * std::tan(ang);
        const double h_rated = std::max(0.0, evalCustomPumpRatedHeadFt(ns, q_gpm));
        wh = (c * c / H_D) * h_rated;
    } else if (ang <= theta_z2) {
        const double denom = std::max(1e-6, theta_z2 - ns.pump_theta_runout);
        const double theta_s = theta_z1 + (ang - ns.pump_theta_runout) * (theta_z2 - theta_z1) / denom;
        double wb_unused = 0.0;
        getSuterCoefficients(ns.input.specific_speed, theta_s, wh, wb_unused);
    } else {
        const double scale_q4 = (ns.pump_curve_a / H_D) / wh0_suter;
        wh = wh_s * scale_q4;
    }
}

void MOCSolver::buildPipeGridElevations(PipeState& ps, const PipeInput& p) const {
    ps.z.resize(ps.num_nodes);

    double z_from = 0.0;
    double z_to   = 0.0;
    const auto fit = node_idx_map_.find(p.from_node);
    const auto tit = node_idx_map_.find(p.to_node);
    if (fit != node_idx_map_.end()) {
        z_from = nodes_[fit->second].input.elevation;
    }
    if (tit != node_idx_map_.end()) {
        z_to = nodes_[tit->second].input.elevation;
    }

    const double dx = (ps.num_nodes > 1)
        ? (ps.L / static_cast<double>(ps.num_nodes - 1))
        : 0.0;

    if (p.elevation_profile.empty()) {
        for (int j = 0; j < ps.num_nodes; ++j) {
            const double frac = (ps.num_nodes > 1)
                ? static_cast<double>(j) / static_cast<double>(ps.num_nodes - 1)
                : 0.0;
            ps.z[j] = z_from + frac * (z_to - z_from);
        }
        ps.has_terrain_elevation = std::abs(z_from - z_to) > 1e-3;
        return;
    }

    if (p.elevation_profile.size() < 2) {
        throw std::invalid_argument(
            "Pipe '" + p.id + "': elevation_profile requires at least 2 "
            "(chainage_ft, elevation_ft) points");
    }

    std::vector<std::pair<double, double>> profile = p.elevation_profile;
    std::sort(profile.begin(), profile.end(),
              [](const std::pair<double, double>& a, const std::pair<double, double>& b) {
                  return a.first < b.first;
              });

    for (int j = 0; j < ps.num_nodes; ++j) {
        const double chainage_ft = static_cast<double>(j) * dx;
        ps.z[j] = interpolateElevationAtChainageFt(profile, chainage_ft);
    }
    ps.has_terrain_elevation = true;
}

// ── Pipe profile capture helpers ──────────────────────────────────────────────

std::vector<int> MOCSolver::buildProfilePointIndices(int num_nodes, int stride) {
    const int step = std::max(1, stride);
    std::vector<int> indices;
    if (num_nodes <= 0) {
        return indices;
    }
    for (int j = 0; j < num_nodes; j += step) {
        indices.push_back(j);
    }
    const int last = num_nodes - 1;
    if (indices.empty() || indices.back() != last) {
        indices.push_back(last);
    }
    return indices;
}

double MOCSolver::pipeGridElevationFt(const PipeState& ps, int grid_index) const {
    if (grid_index >= 0 && grid_index < static_cast<int>(ps.z.size())) {
        return ps.z[static_cast<std::size_t>(grid_index)];
    }
    return 0.0;
}

double MOCSolver::pipeGridVaporHeadFt(const PipeState& ps, int grid_index) const {
    return pipeGridElevationFt(ps, grid_index) + p_vapor_;
}

double MOCSolver::computeDarcyFrictionFactor(
    const PipeInput& p,
    double D_ft,
    double area_ft2,
    double velocity_fps,
    double fallback_f) {
    const double d_in = std::max(p.diameter, 1e-2);
    if (p.friction_formula == FrictionFormula::HazenWilliams) {
        if (!std::isfinite(p.roughness) || p.roughness <= 0.0) {
            throw std::invalid_argument(
                "Pipe '" + p.id + "' has invalid Hazen-Williams roughness (" +
                std::to_string(p.roughness) + "): must be > 0."
            );
        }
        const double vel = std::abs(velocity_fps);
        if (vel < 1e-4) {
            return std::max(0.001, std::min(fallback_f, 0.5));
        }
        const double Q_gpm = vel * area_ft2 / GPM_TO_CFS;
        const double Hf_hw = (10.44 * p.length * std::pow(Q_gpm, 1.852))
                           / (std::pow(p.roughness, 1.852) * std::pow(d_in, 4.871));
        const double f_calc = (Hf_hw * D_ft * 2.0 * G_FT_S2) / (p.length * vel * vel);
        return std::max(0.001, std::min(f_calc, 0.5));
    }
    if (p.friction_formula == FrictionFormula::DarcyWeisbach) {
        if (!std::isfinite(p.roughness) || p.roughness < 0.0) {
            throw std::invalid_argument(
                "Pipe '" + p.id + "' has invalid Darcy-Weisbach roughness (" +
                std::to_string(p.roughness) + " millifeet): must be >= 0."
            );
        }
        // EPANET 2.2 US units: roughness is wall roughness in millifeet; nu = 1.1e-5 ft^2/s.
        constexpr double EPANET_NU_FT2_S = 1.1e-5;
        const double vel = std::abs(velocity_fps) > 1e-4 ? std::abs(velocity_fps) : 3.0;
        const double rel_rough = (p.roughness / 1000.0) / D_ft;
        const double re = (vel * D_ft) / EPANET_NU_FT2_S;
        double f_calc;
        if (re <= 1e-9) {
            f_calc = fallback_f;
        } else if (re < 2000.0) {
            f_calc = 64.0 / re;
        } else if (re > 4000.0) {
            const double term = std::log10(rel_rough / 3.7 + 5.74 / std::pow(re, 0.9));
            f_calc = 0.25 / (term * term);
        } else {
            // EPANET 2.2 Dunlop (1991) cubic transition between Re 2000 and 4000.
            const double y2 = rel_rough / 3.7 + 5.74 / std::pow(4000.0, 0.9);
            const double y3 = -0.86859 * std::log(y2);
            const double fa = 1.0 / (y3 * y3);
            const double fb = (2.0 - 0.00514215 / (y2 * y3)) * fa;
            const double r = re / 2000.0;
            const double x1 = 7.0 * fa - fb;
            const double x2 = 0.128 - 17.0 * fa + 2.5 * fb;
            const double x3 = -0.128 + 13.0 * fa - 2.0 * fb;
            const double x4 = r * (0.032 - 3.0 * fa + 0.5 * fb);
            f_calc = x1 + r * (x2 + r * (x3 + x4));
        }
        return std::max(0.001, std::min(f_calc, 0.5));
    }
    if (p.friction_formula == FrictionFormula::ChezyManning) {
        if (!std::isfinite(p.roughness) || p.roughness <= 0.0) {
            throw std::invalid_argument(
                "Pipe '" + p.id + "' has invalid Chezy-Manning roughness (" +
                std::to_string(p.roughness) + "): Manning n must be > 0."
            );
        }
        // EPANET 2.2 US units: Hf = 4.66 * n^2 * L * Q_cfs^2 / D_ft^(16/3).
        const double f_calc =
            (4.66 * p.roughness * p.roughness * area_ft2 * area_ft2 * 2.0 * G_FT_S2)
            / std::pow(D_ft, 13.0 / 3.0);
        return std::max(0.001, std::min(f_calc, 0.5));
    }
    throw std::invalid_argument("Unsupported friction_formula on pipe '" + p.id + "'.");
}

double MOCSolver::darcyFFromHazenWilliamsAtVelocity(
    const PipeState& ps,
    const PipeInput& p,
    double velocity_fps,
    double fallback_f) {
    const double vel = std::abs(velocity_fps);
    if (vel < 1e-4) {
        return std::max(0.001, std::min(fallback_f, 0.5));
    }

    double f_calc;
    if (ps.hw_f_coeff > 0.0) {
        f_calc = ps.hw_f_coeff * std::exp(-0.148 * std::log(vel));
    } else {
        const double d_in = std::max(p.diameter, 1e-2);
        const double Q_gpm = vel * ps.area / GPM_TO_CFS;
        const double Hf_pipe_hw = (10.44 * p.length * std::pow(Q_gpm, 1.852))
            / (std::pow(p.roughness, 1.852) * std::pow(d_in, 4.871));
        f_calc = (Hf_pipe_hw * ps.D * 2.0 * G_FT_S2)
            / (p.length * vel * vel);
    }
    return std::max(0.001, std::min(f_calc, 0.5));
}

double MOCSolver::steadyFrictionResistance(
    const PipeState& ps,
    const PipeInput& p,
    double dx,
    double velocity_fps) const {
    double f_eff = ps.f;
    if (friction_model_ == TransientFrictionModel::QuasiSteady) {
        if (p.friction_formula == FrictionFormula::HazenWilliams) {
            f_eff = darcyFFromHazenWilliamsAtVelocity(ps, p, velocity_fps, ps.f);
        } else {
            f_eff = computeDarcyFrictionFactor(p, ps.D, ps.area, velocity_fps, ps.f);
        }
    }
    return (f_eff * dx / ps.D + ps.k_minor) / (2.0 * G_FT_S2);
}

double MOCSolver::unsteadyFrictionScale(const PipeState& ps, double B) const {
    if (k_Bru_ == 0.0) {
        return 0.0;
    }
    switch (friction_model_) {
        case TransientFrictionModel::Steady:
        case TransientFrictionModel::QuasiSteady:
            return 0.0;
        case TransientFrictionModel::BrunoneIIR: {
            // Deprecated legacy formulation (not for design); kept only for backward compatibility.
            double k_Bru_eff;
            if (k_Bru_ < 0.0) {
                const int    mid    = ps.num_nodes / 2;
                const double Re     = std::abs(ps.V[mid]) * ps.D / NU_FT2_S;
                const double C_star = Re > 100.0 ? 7.41 / std::pow(Re, 0.352) : 0.0;
                k_Bru_eff = C_star / std::sqrt(M_PI_);
            } else {
                k_Bru_eff = k_Bru_;
            }
            return k_Bru_eff * B * (dt_ / 0.01);
        }
        case TransientFrictionModel::VardyBrownIIR:
            return (k_Bru_ == 0.0) ? 0.0 : ps.vb_coeff;
        case TransientFrictionModel::Vitkovsky:
        case TransientFrictionModel::VitkovskyCorrected:
            break;
    }

    double k_Bru_eff;
    if (k_Bru_ < 0.0) {
        // Vardy & Brown (1995) shear decay coefficient C* and Brunone coefficient k = sqrt(C*) / 2
        const int    mid = ps.num_nodes / 2;
        const double Re  = std::abs(ps.V[mid]) * ps.D / NU_FT2_S;
        if (Re < 1.0) {
            k_Bru_eff = 0.0;
        } else if (Re < 2000.0) {
            k_Bru_eff = 0.5 * std::sqrt(0.00476);
        } else {
            const double kappa  = std::log10(14.3 / std::pow(Re, 0.05));
            const double C_star = 7.41 / std::pow(Re, kappa);
            k_Bru_eff = 0.5 * std::sqrt(C_star);
        }
    } else {
        k_Bru_eff = k_Bru_;
    }
    return 0.5 * k_Bru_eff * B;
}

// Vardy & Brown (1995, 2003) unsteady friction as a true convolution of past
// accelerations with the weighting function
//     W(τ) = A*·exp(-B*·τ)/√τ,   A* = 1/(2√π),   τ = 4νt/D²,
//     B*  = Re^κ / 12.86,   κ = log10(15.29 / Re^0.0567)   (turbulent)
// so that  J_u = 16ν/(gD²) · ∫ W(t-u) ∂V/∂t du.
// 1/√τ = (1/√π)∫ e^{u/2} exp(-e^u τ) du is discretised with the trapezoid rule on a
// uniform grid in u (accurate to ~1e-3), giving W ≈ Σ m_k exp(-(n_k + B*)τ). Each term
// is then advanced recursively (Trikha 1975; Vítkovský et al. 2004):
//     y_k ← exp(-(n_k+B*)Δτ)·y_k + m_k·exp(-(n_k+B*)Δτ/2)·ΔV.
// The earlier single-pole filter (time constant usf_tau, scaled by dt/usf_tau) gave
// only 1/(ω·usf_tau) of this damping, so a 26 Hz oscillation in a short pipe was damped
// about 80 times too little and rang for the whole run.
void MOCSolver::buildVardyBrownKernel(PipeState& ps, double B) const {
    const int N = ps.num_nodes;
    double V0 = 0.0;
    for (int j = 0; j < N; ++j) V0 += std::abs(ps.V[static_cast<std::size_t>(j)]);
    V0 = (N > 0) ? V0 / N : 0.0;
    const double Re = V0 * ps.D / NU_FT2_S;
    double B_star;
    if (Re >= 2000.0) {
        const double kappa = std::log10(15.29 / std::pow(Re, 0.0567));
        B_star = std::pow(Re, kappa) / 12.86;
    } else {
        B_star = 26.3744; // laminar: slowest decay rate of Zielke's (1968) kernel
    }
    const double d_tau = 4.0 * NU_FT2_S * dt_ / (ps.D * ps.D);
    const double A_star = 0.5 / std::sqrt(M_PI_);
    // Quadrature step in log-rate space. h = 1.5 keeps the kernel within ~0.1% of the swing of
    // h = 1 traces (valve closures, 4-36 in pipes) with ~40% fewer terms; this loop is most of a
    // Vardy-Brown run's cost in the browser build.
    const double h = 1.5;
    const double u_min = std::log(std::max(B_star, 1.0) * 1e-6);
    const double u_max = std::log(40.0 / d_tau);
    const int terms_all = std::max(1, static_cast<int>(std::ceil((u_max - u_min) / h)) + 1);

    // Terms whose own rate n_k is under 0.1% of B* all decay at practically B*, so they are
    // merged into one term carrying their summed weight (results unchanged to print precision).
    ps.vb_decay.clear();
    ps.vb_weight.clear();
    double lumped_weight = 0.0;
    double lumped_rate = 0.0;
    for (int k = 0; k < terms_all; ++k) {
        const double u = u_min + h * k;
        const double n_k = std::exp(u);
        const double m_k = A_star * (h / std::sqrt(M_PI_)) * std::exp(0.5 * u);
        const double rate = (n_k + B_star) * d_tau;
        const double w = m_k * std::exp(-0.5 * rate);
        if (n_k < 1e-3 * B_star) {
            lumped_weight += w;
            lumped_rate = rate;
            continue;
        }
        if (lumped_weight > 0.0) {
            ps.vb_decay.push_back(std::exp(-lumped_rate));
            ps.vb_weight.push_back(lumped_weight);
            lumped_weight = 0.0;
        }
        ps.vb_decay.push_back(std::exp(-rate));
        ps.vb_weight.push_back(w);
    }
    if (lumped_weight > 0.0) {
        ps.vb_decay.push_back(std::exp(-lumped_rate));
        ps.vb_weight.push_back(lumped_weight);
    }
    const int terms = static_cast<int>(ps.vb_decay.size());
    ps.vb_y.assign(static_cast<std::size_t>(terms) * static_cast<std::size_t>(N), 0.0);
    ps.vb_v_last.assign(ps.V.begin(), ps.V.end());
    ps.vb_dv.assign(static_cast<std::size_t>(N), 0.0);
    ps.vb_sum.assign(static_cast<std::size_t>(N), 0.0);
    ps.vb_coeff = B * dt_ * 16.0 * NU_FT2_S / (ps.D * ps.D);
    ps.vb_started_laminar = (Re < 2000.0);
    ps.vb_b_star = B_star;
}

// ── Viscoelastic pipe wall (Covas et al. 2005; Bergant et al. 2008) ───────────
// Continuity: ∂H/∂t + (a²/gA)·∂Q/∂x + (2a²/g)·∂ε_r/∂t = 0, with the retarded hoop
// strain ε_r = Σ_k ε_k and dε_k/dt = (J_k·F − ε_k)/τ_k, F = α·γ·D/(2e)·(H − H0).
// Each element is integrated exactly for F linear over the step:
//   ε_k(t) = A_k·F(t) + J_k·F(t−Δt)·(τ_k(1−e_k)/Δt − e_k) + e_k·ε_k(t−Δt),
//   A_k = J_k·(1 − τ_k(1−e_k)/Δt),  e_k = exp(−Δt/τ_k).
// Along C±, ∫(2a²/g)·∂ε_r/∂t dt ≈ (2a²/g)·(ε_r(P,t) − ε_r(P,t−Δt)), which is linear in
// H_P, so H_P = ve_scale·(C± − shift) ∓ ve_scale·B·V_P (shift from viscoelasticShift).
void MOCSolver::buildViscoelasticState(PipeState& ps, const PipeInput& p) const {
    buildViscoelasticCoefficients(ps, p);
    const std::size_t N = static_cast<std::size_t>(ps.num_nodes);
    ps.ve_H0.assign(ps.H.begin(), ps.H.end());   // steady heads: zero retarded strain
    ps.ve_eps.assign(N * ps.ve_J.size(), 0.0);
}

void MOCSolver::buildViscoelasticCoefficients(PipeState& ps, const PipeInput& p) const {
    if (p.creep_compliance.size() != p.retardation_times.size()) {
        throw std::invalid_argument("Pipe " + p.id + ": creep_compliance and retardation_times differ in length");
    }
    constexpr double PA_PER_PSF = 47.880259;
    ps.ve_J.clear(); ps.ve_decay.clear(); ps.ve_A.clear(); ps.ve_Bf.clear();
    for (std::size_t k = 0; k < p.creep_compliance.size(); ++k) {
        const double J_pa = p.creep_compliance[k];
        const double tau = p.retardation_times[k];
        if (!(J_pa >= 0.0) || !std::isfinite(J_pa) || !(tau > 0.0) || !std::isfinite(tau)) {
            throw std::invalid_argument("Pipe " + p.id + ": creep values must be J >= 0 and tau > 0");
        }
        if (J_pa == 0.0) continue;
        const double J = J_pa * PA_PER_PSF;          // 1/Pa → 1/psf
        const double e = std::exp(-dt_ / tau);
        const double r = tau * (1.0 - e) / dt_;
        ps.ve_J.push_back(J);
        ps.ve_decay.push_back(e);
        ps.ve_A.push_back(J * (1.0 - r));
        ps.ve_Bf.push_back(J * (r - e));
    }
    ps.ve_on = !ps.ve_J.empty();
    ps.ve_dt = dt_;
    if (!ps.ve_on) return;
    const double d_over_e = std::max(p.diameter, 1e-2) / std::max(p.wall_thickness, 1e-2);
    const double alpha = 1.0 - p.poissons_ratio * p.poissons_ratio; // as in the wave speed
    ps.ve_kappa = alpha * RHO_WATER_G * d_over_e / 2.0;
    ps.ve_G = 2.0 * ps.a_wave * ps.a_wave / G_FT_S2;
    ps.ve_SA = 0.0;
    for (double A : ps.ve_A) ps.ve_SA += A;
    ps.ve_scale = 1.0 / (1.0 + ps.ve_G * ps.ve_SA * ps.ve_kappa);
}

double MOCSolver::viscoelasticShift(const PipeState& ps, int j) {
    // G·(Σ_k(ε_k,new − ε_k,old) − ΣA_k·F_P) written with known values: everything except
    // the ΣA_k·κ·H_P part, which ve_scale absorbs.
    const std::size_t K = ps.ve_J.size();
    const std::size_t jj = static_cast<std::size_t>(j);
    const double F_old = ps.ve_kappa * (ps.H[jj] - ps.ve_H0[jj]);
    const double* eps = ps.ve_eps.data() + jj * K;
    double s0 = 0.0;
    for (std::size_t k = 0; k < K; ++k) {
        s0 += ps.ve_Bf[k] * F_old + (ps.ve_decay[k] - 1.0) * eps[k];
    }
    return ps.ve_G * (s0 - ps.ve_SA * ps.ve_kappa * ps.ve_H0[jj]);
}

void MOCSolver::advanceViscoelasticState(PipeState& ps, const std::vector<double>& H_new) {
    const std::size_t K = ps.ve_J.size();
    const std::size_t N = static_cast<std::size_t>(ps.num_nodes);
    for (std::size_t j = 0; j < N; ++j) {
        const double F_old = ps.ve_kappa * (ps.H[j] - ps.ve_H0[j]);
        const double F_new = ps.ve_kappa * (H_new[j] - ps.ve_H0[j]);
        double* eps = ps.ve_eps.data() + j * K;
        for (std::size_t k = 0; k < K; ++k) {
            eps[k] = ps.ve_A[k] * F_new + ps.ve_Bf[k] * F_old + ps.ve_decay[k] * eps[k];
        }
    }
}

void MOCSolver::advanceVardyBrownState(PipeState& ps) {
    const std::size_t N = static_cast<std::size_t>(ps.num_nodes);
    const std::size_t terms = ps.vb_decay.size();
    const double* V = ps.V.data();
    double* v_last = ps.vb_v_last.data();
    double* dv = ps.vb_dv.data();
    double* sum = ps.vb_sum.data();
    for (std::size_t j = 0; j < N; ++j) {
        const double vj = V[j];
        dv[j] = vj - v_last[j];
        v_last[j] = vj;
        sum[j] = 0.0;
    }
    double* y_base = ps.vb_y.data();
    for (std::size_t k = 0; k < terms; ++k) {
        const double dk = ps.vb_decay[k];
        const double wk = ps.vb_weight[k];
        double* yk = y_base + k * N;
        for (std::size_t j = 0; j < N; ++j) {
            const double val = dk * yk[j] + wk * dv[j];
            yk[j] = val;
            sum[j] += val;
        }
    }
}

double MOCSolver::velocityGradientAt(
    const PipeState& ps,
    int grid_index,
    double dx) {
    if (ps.num_nodes < 2 || dx <= 0.0) {
        return 0.0;
    }
    if (grid_index > 0 && grid_index + 1 < ps.num_nodes) {
        return (ps.V[grid_index + 1] - ps.V[grid_index - 1]) / (2.0 * dx);
    }
    if (grid_index > 0) {
        return (ps.V[grid_index] - ps.V[grid_index - 1]) / dx;
    }
    if (grid_index + 1 < ps.num_nodes) {
        return (ps.V[grid_index + 1] - ps.V[grid_index]) / dx;
    }
    return 0.0;
}

double MOCSolver::unsteadyFrictionHeadTerm(
    const PipeState& ps,
    double k_u,
    int grid_index,
    double V_foot,
    double dx) const {
    switch (friction_model_) {
        case TransientFrictionModel::Steady:
        case TransientFrictionModel::QuasiSteady:
            return 0.0;
        case TransientFrictionModel::BrunoneIIR:
            return k_u * (V_foot - ps.V_filtered[static_cast<std::size_t>(grid_index)]);
        case TransientFrictionModel::VardyBrownIIR:
            // Convolution with a positive, completely monotone kernel is passive by
            // construction, so no sign guard is needed.
            if (ps.vb_sum.empty()) {
                return 0.0;
            }
            return k_u * ps.vb_sum[static_cast<std::size_t>(grid_index)];
        case TransientFrictionModel::Vitkovsky:
        case TransientFrictionModel::VitkovskyCorrected: {
            if (ps.V_prev.empty()) {
                return 0.0;
            }
            const double V_sign = (V_foot >= 0.0) ? 1.0 : -1.0;
            const double temporal =
                V_foot - ps.V_prev[static_cast<std::size_t>(grid_index)];
            const double dV_dx = velocityGradientAt(ps, grid_index, dx);
            const double convective = V_sign * std::abs(dV_dx);
            const double vit_residual = temporal + ps.a_wave * convective * dt_;
            return k_u * vit_residual;
        }
    }
    return 0.0;
}

void MOCSolver::initializePipeSegmentStates(PipeState& ps) {
    ps.segments.assign(static_cast<std::size_t>(ps.num_nodes), PipeSegmentState{});
}

void MOCSolver::buildInteriorDvcmIndices(PipeState& ps, const PipeInput& p) {
    ps.interior_dvcm_indices.clear();
    if (p.interior_dvcm_chainages_ft.empty() || ps.num_nodes < 3) {
        return;
    }

    const double dx = ps.L / static_cast<double>(ps.num_nodes - 1);
    std::vector<int> indices;
    indices.reserve(p.interior_dvcm_chainages_ft.size());
    for (double chainage_ft : p.interior_dvcm_chainages_ft) {
        int j = static_cast<int>(std::round(chainage_ft / dx));
        j = std::max(1, std::min(j, ps.num_nodes - 2));
        indices.push_back(j);
    }
    std::sort(indices.begin(), indices.end());
    indices.erase(std::unique(indices.begin(), indices.end()), indices.end());
    ps.interior_dvcm_indices = std::move(indices);
}

bool MOCSolver::interiorDvcmActiveAt(const PipeState& ps, int grid_index) const {
    if (!enable_interior_dvcm_ || cavitation_model_ != CavitationModel::DVCM) {
        return false;
    }
    if (grid_index <= 0 || grid_index >= ps.num_nodes - 1) {
        return false;
    }
    if (ps.interior_dvcm_indices.empty()) {
        return true;
    }
    return std::binary_search(
        ps.interior_dvcm_indices.begin(),
        ps.interior_dvcm_indices.end(),
        grid_index);
}

void MOCSolver::initializePipeProfileCapture(SimResults& results) {
    profile_point_indices_.clear();
    profile_chainage_ft_.clear();
    results.pipe_profile_chainage_ft.clear();
    results.pipe_profile_head_ft.clear();
    results.pipe_profile_pressure_psi.clear();
    results.pipe_profile_velocity_fps.clear();
    results.pipe_profile_cavitation.clear();
    results.pipe_profile_cavity_volume.clear();
    results.pipe_profile_cavity_active.clear();

    for (int i = 0; i < static_cast<int>(pipes_.size()); ++i) {
        const auto& ps = pipes_[i];
        const auto& pipe_id = pipe_inputs_[i].id;
        const auto indices = buildProfilePointIndices(ps.num_nodes, profile_stride_);
        profile_point_indices_[pipe_id] = indices;

        std::vector<double> chainage;
        chainage.reserve(indices.size());
        const double dx = (ps.num_nodes > 1) ? (ps.L / static_cast<double>(ps.num_nodes - 1)) : 0.0;
        for (int j : indices) {
            chainage.push_back(static_cast<double>(j) * dx);
        }
        profile_chainage_ft_[pipe_id] = chainage;
        results.pipe_profile_chainage_ft[pipe_id] = chainage;
    }
}

// ── Record current state into results vectors ─────────────────────────────────

void MOCSolver::recordStep(SimResults& results) const {
    for (int ni = 0; ni < static_cast<int>(nodes_.size()); ++ni) {
        const auto& ns = nodes_[ni];
        const auto& n  = ns.input;

        // Head telemetry: use orientation-free device ports when resolved (F5).
        const double H = get_node_head_by_idx(ni);

        const double P_psi   = (H - n.elevation) / psi_to_ft_;
        const double P_vapor = p_vapor_ / psi_to_ft_;

        if (std::isnan(H) || std::isinf(H)) {
            throw std::runtime_error("Numerical instability: NaN/Inf detected in head for node '" + n.id + "'");
        }
        if (std::isnan(ns.cavity_volume_ft3) || std::isinf(ns.cavity_volume_ft3)) {
            throw std::runtime_error("Numerical instability: NaN/Inf detected in cavity volume for node '" + n.id + "'");
        }
        if (ns.cavity_volume_ft3 < -1e-9) {
            throw std::runtime_error("Non-physical state: Negative cavity volume detected for node '" + n.id + "'");
        }
        if (std::isnan(ns.valve_position) || std::isinf(ns.valve_position)) {
            throw std::runtime_error("Numerical instability: NaN/Inf detected in valve position for node '" + n.id + "'");
        }
        if (ns.valve_position < -1e-9 || ns.valve_position > 1.0 + 1e-9) {
            throw std::runtime_error("Non-physical state: Valve position out of bounds for node '" + n.id + "'");
        }

        results.node_head    [n.id].push_back(H);
        results.node_pressure[n.id].push_back(P_psi);
        results.node_cavitation[n.id].push_back(P_psi <= P_vapor ? 1 : 0);
        results.node_cavity_volume[n.id].push_back(ns.cavity_volume_ft3);
        results.node_cavity_active[n.id].push_back(ns.cavity_active ? 1 : 0);
        results.node_cavity_collapse_flag[n.id].push_back(ns.cavity_collapsed_this_step ? 1 : 0);
        results.node_cavity_collapse_count[n.id].push_back(ns.cavity_collapse_count);

        // CheckValve closure dynamics telemetry
        results.valve_position[n.id].push_back(ns.valve_position);
        results.valve_velocity[n.id].push_back(ns.valve_velocity);
        if (n.type == NodeType::Valve || n.type == NodeType::Turbine)
            results.valve_setting[n.id].push_back(n.current_setting);
        if (n.type == NodeType::Pump)
            results.pump_speed[n.id].push_back(n.current_speed);
        if (n.type == NodeType::Turbine)
            results.turbine_speed[n.id].push_back(n.current_speed);
    }

    for (int i = 0; i < static_cast<int>(pipes_.size()); ++i) {
        const auto& ps = pipes_[i];
        const auto& pipe_id = pipe_inputs_[i].id;
        const double dx = (ps.num_nodes > 1)
            ? (ps.L / static_cast<double>(ps.num_nodes - 1))
            : ps.L;
        const double segment_capacity_ft3 = dx * ps.area;

        double avg_V = 0.0;
        for (int j = 0; j < ps.num_nodes; ++j) {
            const double v = ps.V[static_cast<std::size_t>(j)];
            if (std::isnan(v) || std::isinf(v)) {
                throw std::runtime_error(
                    "Numerical instability: NaN/Inf detected in flow velocity for pipe '"
                    + pipe_id + "'");
            }
            avg_V += v;

            if (interiorDvcmActiveAt(ps, j)) {
                const double Hj = ps.H[static_cast<std::size_t>(j)];
                const auto& seg = ps.segments[static_cast<std::size_t>(j)];
                throwIfInvalidInteriorSegmentState(
                    pipe_id,
                    j,
                    Hj,
                    v,
                    seg,
                    segment_capacity_ft3);
            }
        }
        avg_V /= ps.num_nodes;
        results.pipe_flow_gpm[pipe_id].push_back(avg_V * ps.area / GPM_TO_CFS);
    }

    if (record_pipe_profiles_) {
        for (int i = 0; i < static_cast<int>(pipes_.size()); ++i) {
            const auto& ps = pipes_[i];
            const auto& pipe_id = pipe_inputs_[i].id;
            const auto idx_it = profile_point_indices_.find(pipe_id);
            if (idx_it == profile_point_indices_.end()) {
                continue;
            }

            std::vector<double> head_row;
            std::vector<double> pressure_row;
            std::vector<double> velocity_row;
            std::vector<int> cavitation_row;
            std::vector<double> cavity_volume_row;
            std::vector<int> cavity_active_row;
            head_row.reserve(idx_it->second.size());
            pressure_row.reserve(idx_it->second.size());
            velocity_row.reserve(idx_it->second.size());
            cavitation_row.reserve(idx_it->second.size());
            if (enable_interior_dvcm_) {
                cavity_volume_row.reserve(idx_it->second.size());
                cavity_active_row.reserve(idx_it->second.size());
            }

            const double P_vapor_psi = p_vapor_ / psi_to_ft_;

            for (int j : idx_it->second) {
                const double Hj = ps.H[j];
                const double zj = pipeGridElevationFt(ps, j);
                if (std::isnan(Hj) || std::isinf(Hj)) {
                    throw std::runtime_error(
                        "Numerical instability: NaN/Inf detected in profile head for pipe '" + pipe_id + "'");
                }
                if (std::isnan(ps.V[j]) || std::isinf(ps.V[j])) {
                    throw std::runtime_error(
                        "Numerical instability: NaN/Inf detected in profile velocity for pipe '" + pipe_id + "'");
                }
                const double P_psi = (Hj - zj) / psi_to_ft_;
                head_row.push_back(Hj);
                pressure_row.push_back(P_psi);
                velocity_row.push_back(ps.V[j]);
                cavitation_row.push_back(P_psi <= P_vapor_psi ? 1 : 0);
                if (enable_interior_dvcm_) {
                    const auto& seg = ps.segments[static_cast<std::size_t>(j)];
                    const double dx = (ps.num_nodes > 1)
                        ? (ps.L / static_cast<double>(ps.num_nodes - 1))
                        : ps.L;
                    throwIfInvalidInteriorSegmentState(
                        pipe_id,
                        j,
                        Hj,
                        ps.V[static_cast<std::size_t>(j)],
                        seg,
                        dx * ps.area);
                    cavity_volume_row.push_back(seg.cavity_volume_ft3);
                    cavity_active_row.push_back(seg.cavity_active ? 1 : 0);
                }
            }

            results.pipe_profile_head_ft[pipe_id].push_back(std::move(head_row));
            results.pipe_profile_pressure_psi[pipe_id].push_back(std::move(pressure_row));
            results.pipe_profile_velocity_fps[pipe_id].push_back(std::move(velocity_row));
            results.pipe_profile_cavitation[pipe_id].push_back(std::move(cavitation_row));
            if (enable_interior_dvcm_) {
                results.pipe_profile_cavity_volume[pipe_id].push_back(std::move(cavity_volume_row));
                results.pipe_profile_cavity_active[pipe_id].push_back(std::move(cavity_active_row));
            }
        }
    }
}

// ── Main run loop ─────────────────────────────────────────────────────────────

SimResults MOCSolver::run(double total_time_s, double dt,
                          double p_vapor_psi, double usf_tau,
                          double k_bru, std::optional<CavitationModel> cavitation_model,
                          bool record_pipe_profiles, int profile_stride,
                          bool enable_interior_dvcm,
                          std::optional<TransientFrictionModel> friction_model) {
    if (dt <= 0.0) {
        throw std::invalid_argument("Timestep dt must be strictly positive");
    }
    if (total_time_s < 0.0) {
        throw std::invalid_argument("Total simulation time must be non-negative");
    }
    if (usf_tau <= 0.0) {
        throw std::invalid_argument("Filter time constant usf_tau must be strictly positive");
    }
    if (profile_stride < 1) {
        throw std::invalid_argument("profile_stride must be >= 1");
    }

    dt_          = dt;
    p_vapor_psi_ = p_vapor_psi;
    p_vapor_     = p_vapor_psi * psi_to_ft_; // convert psi → ft
    if (cavitation_model.has_value()) {
        cavitation_model_ = *cavitation_model;
    }
    usf_tau_ = usf_tau;
    k_Bru_   = k_bru;
    if (friction_model.has_value()) {
        friction_model_ = *friction_model;
    }
    record_pipe_profiles_ = record_pipe_profiles;
    profile_stride_       = profile_stride;
    enable_interior_dvcm_ = enable_interior_dvcm;
    grid_distortion_warning_.clear();
    standpipe_warnings_.clear();
    steady_head_warnings_.clear();

    initGrid();

    const int num_steps = static_cast<int>(std::ceil(total_time_s / dt));

    // Pre-allocate result containers
    SimResults results;
    results.time.reserve(num_steps);
    for (const auto& ni : node_inputs_) {
        results.node_head      [ni.id].reserve(num_steps);
        results.node_pressure  [ni.id].reserve(num_steps);
        results.node_cavitation[ni.id].reserve(num_steps);
        results.node_cavity_volume[ni.id].reserve(num_steps);
        results.node_cavity_active[ni.id].reserve(num_steps);
        results.node_cavity_collapse_flag[ni.id].reserve(num_steps);
        results.node_cavity_collapse_count[ni.id].reserve(num_steps);
        if (ni.type == NodeType::Pump) {
            results.pump_speed[ni.id].reserve(num_steps);
        }
        if (ni.type == NodeType::Turbine) {
            results.turbine_speed[ni.id].reserve(num_steps);
        }
    }
    for (const auto& pi : pipe_inputs_) {
        results.pipe_flow_gpm[pi.id].reserve(num_steps);
    }

    populateGridScaling(results);
    enforceWaveSpeedDistortionPolicy();

    if (record_pipe_profiles_) {
        initializePipeProfileCapture(results);
        for (const auto& pi : pipe_inputs_) {
            results.pipe_profile_head_ft[pi.id].reserve(num_steps);
            results.pipe_profile_pressure_psi[pi.id].reserve(num_steps);
            results.pipe_profile_velocity_fps[pi.id].reserve(num_steps);
            results.pipe_profile_cavitation[pi.id].reserve(num_steps);
            if (enable_interior_dvcm_) {
                results.pipe_profile_cavity_volume[pi.id].reserve(num_steps);
                results.pipe_profile_cavity_active[pi.id].reserve(num_steps);
            }
        }
    }

    for (int step = 0; step < num_steps; ++step) {
        // Apply scheduled valve settings at the START of this step
        // (setting in effect during step N corresponds to t = N*dt)
        if (!resolved_valve_schedules_.empty()) {
            const double t_now = static_cast<double>(step) * dt;
            for (auto& rs : resolved_valve_schedules_) {
                nodes_[rs.node_idx].input.current_setting = interpSchedule(rs.schedule, t_now);
            }
        }
        if (!resolved_pump_schedules_.empty()) {
            const double t_now = static_cast<double>(step) * dt;
            for (auto& rs : resolved_pump_schedules_) {
                nodes_[rs.node_idx].command_speed = interpSchedule(rs.schedule, t_now);
            }
        }
        if (!resolved_demand_schedules_.empty()) {
            const double t_now = static_cast<double>(step) * dt;
            for (auto& rs : resolved_demand_schedules_) {
                nodes_[rs.node_idx].input.demand = interpSchedule(rs.schedule, t_now);
            }
        }
        if (!resolved_head_schedules_.empty()) {
            const double t_now = static_cast<double>(step) * dt;
            for (auto& rs : resolved_head_schedules_) {
                nodes_[rs.node_idx].input.head = interpSchedule(rs.schedule, t_now);
            }
        }
        stepMOC();
        results.time.push_back(static_cast<double>(step + 1) * dt);
        recordStep(results);
    }

    for (const auto& ns : nodes_) {
        const auto& id = ns.input.id;
        results.node_min_head_ft[id] = ns.min_head_ft;
        results.node_max_head_ft[id] = ns.max_head_ft;
        results.node_min_pressure_psi[id] = ns.min_pressure_psi;
        results.node_max_pressure_psi[id] = ns.max_pressure_psi;
    }
    for (int i = 0; i < static_cast<int>(pipes_.size()); ++i) {
        const auto& id = pipe_inputs_[i].id;
        results.pipe_min_head_ft[id] = pipes_[i].min_H;
        results.pipe_max_head_ft[id] = pipes_[i].max_H;
    }

    return results;
}

void MOCSolver::evaluateControlRules(double t_now) {
    if (control_rule_states_.empty()) return;

    for (auto& state : control_rule_states_) {
        const auto& rule = state.input;
        
        // 1. Get the monitored value
        double monitored_val = 0.0;
        if (rule.monitored_quantity == "flow") {
            if (state.monitored_pipe_idx != -1) {
                const auto& ps = pipes_[state.monitored_pipe_idx];
                double avg_V = 0.0;
                for (double v : ps.V) avg_V += v;
                avg_V /= ps.num_nodes;
                monitored_val = avg_V * ps.area / GPM_TO_CFS; // GPM (signed)
            }
        } else {
            if (state.monitored_node_idx != -1) {
                const auto& ns = nodes_[state.monitored_node_idx];
                const auto& n = ns.input;
                if (rule.monitored_quantity == "pressure") {
                    monitored_val = get_node_pressure_by_idx(state.monitored_node_idx);
                } else if (rule.monitored_quantity == "head") {
                    monitored_val = get_node_head_by_idx(state.monitored_node_idx);
                } else if (rule.monitored_quantity == "level") {
                    double H = get_node_head_by_idx(state.monitored_node_idx);
                    monitored_val = (n.max_level > 1e-6) 
                        ? 100.0 * (H - n.elevation) / n.max_level 
                        : 0.0;
                }
            }
        }
        
        // 2. Evaluate control type logic
        if (rule.type == ControlType::Threshold) {
            bool condition_met = false;
            if (rule.condition == "lt") {
                condition_met = (monitored_val < rule.threshold);
            } else if (rule.condition == "gt") {
                condition_met = (monitored_val > rule.threshold);
            }
            
            if (condition_met) {
                if (state.action_node_idx != -1) {
                    auto& ns = nodes_[state.action_node_idx];
                    if (ns.input.type == NodeType::Pump) {
                        const double spd = std::clamp(rule.target, 0.0, 100.0);
                        ns.command_speed = spd;
                    } else if (ns.input.type == NodeType::Valve || ns.input.type == NodeType::Turbine) {
                        ns.input.current_setting = std::clamp(rule.target, 0.0, 100.0);
                    }
                }
                state.last_active = true;
            } else {
                if (state.action_node_idx != -1) {
                    auto& ns = nodes_[state.action_node_idx];
                    if (ns.input.type == NodeType::Pump) {
                        ns.command_speed = 0.0;
                    } else if (ns.input.type == NodeType::Valve || ns.input.type == NodeType::Turbine) {
                        ns.input.current_setting = 0.0;
                    }
                }
                state.last_active = false;
            }
        } 
        else if (rule.type == ControlType::Deadband) {
            double low_limit = rule.threshold;
            double high_limit = rule.threshold + rule.deadband;
            
            bool turn_on = false;
            bool turn_off = false;
            
            if (rule.action == "fill") {
                if (monitored_val < low_limit) {
                    turn_on = true;
                } else if (monitored_val > high_limit) {
                    turn_off = true;
                }
            } else if (rule.action == "drain") {
                if (monitored_val > high_limit) {
                    turn_on = true;
                } else if (monitored_val < low_limit) {
                    turn_off = true;
                }
            }
            
            bool active = state.last_active;
            if (turn_on) active = true;
            if (turn_off) active = false;
            state.last_active = active;
            
            if (state.action_node_idx != -1) {
                auto& ns = nodes_[state.action_node_idx];
                double target_val = active ? 100.0 : 0.0;
                if (ns.input.type == NodeType::Pump) {
                    ns.command_speed = target_val;
                } else if (ns.input.type == NodeType::Valve || ns.input.type == NodeType::Turbine) {
                    ns.input.current_setting = target_val;
                }
            }
        } 
        else if (rule.type == ControlType::PID) {
            double error = rule.target - monitored_val;
            double P = rule.kp * error;
            state.integral_error += error * dt_;
            
            double D = 0.0;
            if (state.has_prev_error) {
                D = rule.kd * (error - state.previous_error) / dt_;
            }
            state.previous_error = error;
            state.has_prev_error = true;
            
            double I = rule.ki * state.integral_error;
            double output = P + I + D;
            double clamped_output = std::clamp(output, 0.0, 100.0);
            
            if (rule.ki != 0.0) {
                double min_i = 0.0;
                double max_i = 100.0;
                if (rule.ki > 0.0) {
                    state.integral_error = std::clamp(state.integral_error, min_i / rule.ki, max_i / rule.ki);
                } else {
                    state.integral_error = std::clamp(state.integral_error, max_i / rule.ki, min_i / rule.ki);
                }
            }
            
            if (state.action_node_idx != -1) {
                auto& ns = nodes_[state.action_node_idx];
                if (ns.input.type == NodeType::Pump) {
                    ns.command_speed = clamped_output;
                } else if (ns.input.type == NodeType::Valve || ns.input.type == NodeType::Turbine) {
                    ns.input.current_setting = clamped_output;
                }
            }
        } 
        else if (rule.type == ControlType::PCV) {
            if (state.monitored_node_idx != -1 && state.action_node_idx != -1) {
                auto& pump = nodes_[state.monitored_node_idx];
                auto& valve = nodes_[state.action_node_idx];
                
                double cmd_speed = pump.command_speed;
                double ramp_open = std::max(1e-6, rule.threshold);
                double ramp_close = std::max(1e-6, rule.deadband);
                
                if (cmd_speed > 0.0 && pump.input.has_power) {
                    if (state.pcv_phase == "idle" || state.pcv_phase == "closing" || state.pcv_phase == "off") {
                        state.pcv_phase = "opening";
                        state.pcv_timer = 0.0;
                    }
                    
                    if (state.pcv_phase == "opening") {
                        state.pcv_timer += dt_;
                        double frac = state.pcv_timer / ramp_open;
                        valve.input.current_setting = std::clamp(frac * 100.0, 0.0, 100.0);
                        if (state.pcv_timer >= ramp_open) {
                            valve.input.current_setting = 100.0;
                            state.pcv_phase = "running";
                        }
                    } else if (state.pcv_phase == "running") {
                        valve.input.current_setting = 100.0;
                    }
                    pump.input.current_speed = cmd_speed;
                    pump.command_speed = cmd_speed;
                } else {
                    if (state.pcv_phase == "running" || state.pcv_phase == "opening") {
                        state.pcv_phase = "closing";
                        state.pcv_timer = 0.0;
                    }
                    
                    if (state.pcv_phase == "closing") {
                        state.pcv_timer += dt_;
                        double frac = 1.0 - (state.pcv_timer / ramp_close);
                        valve.input.current_setting = std::clamp(frac * 100.0, 0.0, 100.0);
                        if (state.pcv_timer >= ramp_close || valve.input.current_setting <= 0.0) {
                            valve.input.current_setting = 0.0;
                            state.pcv_phase = "idle";
                            if (pump.input.inertia_wr2 <= 0.0) {
                                pump.input.current_speed = 0.0;
                                pump.command_speed = 0.0;
                            }
                        } else if (pump.input.has_power) {
                            pump.input.current_speed = 100.0;
                            // Keep pump.command_speed at 0.0 (user's target) to allow PCV to closing state
                        } else if (pump.input.inertia_wr2 <= 0.0) {
                            pump.input.current_speed = 0.0;
                            pump.command_speed = 0.0;
                        }
                    } else if (state.pcv_phase == "idle" || state.pcv_phase == "off") {
                        valve.input.current_setting = 0.0;
                        if (pump.input.inertia_wr2 <= 0.0) {
                            pump.input.current_speed = 0.0;
                            pump.command_speed = 0.0;
                        }
                    }
                }
            }
        }
    }
}

std::vector<float> MOCSolver::capture_pipe_profile(const std::vector<std::string>& pipe_ids, bool envelope) const {
    std::vector<float> out;
    for (const auto& id : pipe_ids) {
        const auto it = pipe_idx_map_.find(id);
        if (it == pipe_idx_map_.end()) {
            out.push_back(0.0f);
            continue;
        }
        const PipeState& ps = pipes_[it->second];
        out.push_back(static_cast<float>(ps.H.size()));
        out.insert(out.end(), ps.H.begin(), ps.H.end());
        if (envelope) {
            out.insert(out.end(), ps.max_H.begin(), ps.max_H.end());
            out.insert(out.end(), ps.min_H.begin(), ps.min_H.end());
        }
    }
    return out;
}

StepSnapshot MOCSolver::capture_step_snapshot() const {
    StepSnapshot snapshot;
    snapshot.time_s = t_now_;
    snapshot.nodes.reserve(nodes_.size());
    snapshot.links.reserve(pipe_inputs_.size());

    for (const auto& ns : nodes_) {
        const auto& n = ns.input;
        NodeStepSnapshot node;
        node.id = n.id;
        node.type = nodeTypeToStr(n.type);

        const auto& in_pipes = ns.inflow_pipes;
        const auto& out_pipes = ns.outflow_pipes;

        double upH = getInitialHead(ns);
        double downH = getInitialHead(ns);
        double h = upH;
        double node_flow_gpm = 0.0;
        if (ns.has_resolved_ports && ns.up_port.pipe_idx >= 0) {
            upH = portHeadFt(ns.up_port);
            downH = (ns.dn_port.pipe_idx >= 0) ? portHeadFt(ns.dn_port) : upH;
            h = ((n.type == NodeType::PRV || n.type == NodeType::PBV) && ns.dn_port.pipe_idx >= 0)
                ? downH : upH;
            const auto& ps_up = pipes_[ns.up_port.pipe_idx];
            const double v_in = ns.up_port.is_pipe_end ? ps_up.V.back() : -ps_up.V.front();
            node_flow_gpm = v_in * ps_up.area / GPM_TO_CFS;
        } else {
            if (!in_pipes.empty()) {
                int pi = in_pipes[0];
                upH = pipes_[pi].H.back();
                h = upH;
            }
            if (!out_pipes.empty()) {
                int pi = out_pipes[0];
                downH = pipes_[pi].H.front();
                if (in_pipes.empty()) {
                    h = downH;
                }
            }
            if (!out_pipes.empty()) {
                int pi = out_pipes[0];
                node_flow_gpm = pipes_[pi].V.front() * pipes_[pi].area / GPM_TO_CFS;
            } else if (!in_pipes.empty()) {
                int pi = in_pipes[0];
                node_flow_gpm = pipes_[pi].V.back() * pipes_[pi].area / GPM_TO_CFS;
            }
        }

        node.upstream_head_ft = upH;
        node.downstream_head_ft = downH;
        node.upstream_pressure_psi = (upH - n.elevation) / psi_to_ft_;
        node.downstream_pressure_psi = (downH - n.elevation) / psi_to_ft_;
        node.pressure_psi = (h - n.elevation) / psi_to_ft_;

        if (n.type == NodeType::CheckValve && n.flipped) {
            node_flow_gpm = -node_flow_gpm;
        }
        node.flow_gpm = node_flow_gpm;

        if (n.type == NodeType::Junction || n.type == NodeType::InflowNode || n.type == NodeType::OutflowNode) {
            node.actual_demand_gpm = ns.actual_demand;
        }

        node.reverse_flow_blocked =
            n.type == NodeType::CheckValve &&
            (n.flipped ? (upH > downH + 1e-9) : (downH > upH + 1e-9)) &&
            std::abs(node_flow_gpm) <= 1e-6;

        node.cavitation = upH <= n.elevation + p_vapor_ || downH <= n.elevation + p_vapor_;
        node.cavity_active = ns.cavity_active;
        node.cavity_volume_ft3 = ns.cavity_volume_ft3;
        node.cavity_collapse_flag = ns.cavity_collapsed_this_step;
        node.cavity_collapse_count = ns.cavity_collapse_count;
        node.current_speed = ns.input.current_speed;
        node.current_setting = ns.input.current_setting;

        if (n.type == NodeType::Pump || n.type == NodeType::Turbine) {
            node.has_power = ns.input.has_power;
        }
        if (n.type == NodeType::Standpipe) {
            node.surge_level_ft = ns.surge_level_ft;
        }
        if (n.type == NodeType::HydropneumaticTank || n.type == NodeType::AirValve) {
            node.gas_volume_ft3 = ns.gas_volume_ft3;
            node.gas_pressure_psi = ns.gas_pressure_psi;
        }
        if (n.type == NodeType::AirValve) {
            node.air_loss_rate_gpm = ns.air_loss_rate_gpm;
            node.air_cumulative_loss_gal = ns.air_cumulative_loss_gal;
        }
        if (n.type == NodeType::HydropneumaticTank) {
            node.tank_flow_gpm = ns.tank_flow_gpm;
        }
        if (n.type == NodeType::CheckValve ||
            n.type == NodeType::SurgeReliefValve ||
            n.type == NodeType::SurgeAnticipationValve) {
            node.valve_position = ns.valve_position;
        }
        node.min_head_ft = ns.envelope_initialized ? ns.min_head_ft : h;
        node.max_head_ft = ns.envelope_initialized ? ns.max_head_ft : h;
        node.min_pressure_psi = ns.envelope_initialized ? ns.min_pressure_psi : node.pressure_psi;
        node.max_pressure_psi = ns.envelope_initialized ? ns.max_pressure_psi : node.pressure_psi;
        node.min_head_time_s = ns.min_head_time_s;
        node.max_head_time_s = ns.max_head_time_s;

        snapshot.nodes.push_back(std::move(node));
    }

    for (size_t i = 0; i < pipe_inputs_.size(); ++i) {
        const auto& p = pipe_inputs_[i];
        const auto& ps = pipes_[i];

        double avg_v = 0.0;
        for (double val : ps.V) {
            avg_v += val;
        }
        if (!ps.V.empty()) {
            avg_v /= static_cast<double>(ps.V.size());
        }

        LinkStepSnapshot link;
        link.id = p.id;
        link.flow_gpm = avg_v * ps.area / GPM_TO_CFS;
        link.headloss_ft = std::abs(ps.H.front() - ps.H.back());
        snapshot.links.push_back(std::move(link));
    }

    return snapshot;
}

} // namespace rthym
