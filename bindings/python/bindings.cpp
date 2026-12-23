// bindings.cpp
// Copyright (c) 2026 Jason Lillywhite <jason@lillywhitewater.com>
// SPDX-License-Identifier: MIT
// Author: Jason Lillywhite <jason@lillywhitewater.com>
// PyBind11 Python bindings for the rthym MOC solver.
//
// Python API example (NodeInput / PipeInput: default ctor, then set fields):
//
//   import rthym_moc
//
//   solver = rthym_moc.MOCSolver()
//   r1 = rthym_moc.NodeInput()
//   r1.id = "R1"; r1.type = "Tank"; r1.elevation = 0.0; r1.head = 100.0
//   solver.add_node(r1)
//   j1 = rthym_moc.NodeInput()
//   j1.id = "J1"; j1.type = "Junction"; j1.elevation = 50.0; j1.demand = 100.0
//   solver.add_node(j1)
//   p1 = rthym_moc.PipeInput()
//   p1.id = "P1"; p1.from_node = "R1"; p1.to_node = "J1"
//   p1.length = 2000.0; p1.diameter = 12.0; p1.roughness = 130.0; p1.flow_gpm = 200.0
//   solver.add_pipe(p1)
//   results = solver.run(total_time=10.0, dt=0.01)
//
//   import numpy as np
//   time     = np.array(results["time"])
//   head_J1  = np.array(results["node_head"]["J1"])
//   flow_P1  = np.array(results["pipe_flow_gpm"]["P1"])

#include <cctype>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <pybind11/numpy.h>

#include "moc_solver.hpp"

namespace py = pybind11;
using namespace rthym;

// Helper: convert std::vector<double> → 1-D numpy array (zero-copy via capsule)
static py::array_t<double> to_numpy(std::vector<double>&& v) {
    auto* ptr = new std::vector<double>(std::move(v));
    auto capsule = py::capsule(ptr, [](void* p) {
        delete reinterpret_cast<std::vector<double>*>(p);
    });
    return py::array_t<double>(
        {static_cast<py::ssize_t>(ptr->size())},
        {sizeof(double)},
        ptr->data(),
        capsule
    );
}

static py::array_t<int> to_numpy_int(std::vector<int>&& v) {
    auto* ptr = new std::vector<int>(std::move(v));
    auto capsule = py::capsule(ptr, [](void* p) {
        delete reinterpret_cast<std::vector<int>*>(p);
    });
    return py::array_t<int>(
        {static_cast<py::ssize_t>(ptr->size())},
        {sizeof(int)},
        ptr->data(),
        capsule
    );
}

static py::array_t<int> to_numpy_2d_int(std::vector<std::vector<int>>&& rows) {
    const py::ssize_t nrows = static_cast<py::ssize_t>(rows.size());
    const py::ssize_t ncols = rows.empty() ? 0 : static_cast<py::ssize_t>(rows[0].size());
    auto* data = new std::vector<int>(static_cast<std::size_t>(nrows * ncols));
    for (py::ssize_t r = 0; r < nrows; ++r) {
        for (py::ssize_t c = 0; c < ncols; ++c) {
            (*data)[static_cast<std::size_t>(r * ncols + c)] = rows[r][static_cast<std::size_t>(c)];
        }
    }
    auto capsule = py::capsule(data, [](void* p) {
        delete reinterpret_cast<std::vector<int>*>(p);
    });
    return py::array_t<int>(
        {nrows, ncols},
        {ncols * static_cast<py::ssize_t>(sizeof(int)), static_cast<py::ssize_t>(sizeof(int))},
        data->data(),
        capsule
    );
}

static py::array_t<double> to_numpy_2d(std::vector<std::vector<double>>&& rows) {
    const py::ssize_t nrows = static_cast<py::ssize_t>(rows.size());
    const py::ssize_t ncols = rows.empty() ? 0 : static_cast<py::ssize_t>(rows[0].size());
    auto* data = new std::vector<double>(static_cast<std::size_t>(nrows * ncols));
    for (py::ssize_t r = 0; r < nrows; ++r) {
        for (py::ssize_t c = 0; c < ncols; ++c) {
            (*data)[static_cast<std::size_t>(r * ncols + c)] = rows[r][static_cast<std::size_t>(c)];
        }
    }
    auto capsule = py::capsule(data, [](void* p) {
        delete reinterpret_cast<std::vector<double>*>(p);
    });
    return py::array_t<double>(
        {nrows, ncols},
        {ncols * static_cast<py::ssize_t>(sizeof(double)), static_cast<py::ssize_t>(sizeof(double))},
        data->data(),
        capsule
    );
}

// Convert SimResults → Python dict of numpy arrays
static py::dict results_to_dict(SimResults&& r) {
    py::dict out;

    // time vector
    out["time"] = to_numpy(std::move(r.time));

    // node_head dict
    py::dict nh;
    for (auto& [k, v] : r.node_head) nh[k.c_str()] = to_numpy(std::move(v));
    out["node_head"] = nh;

    // node_pressure dict
    py::dict np_;
    for (auto& [k, v] : r.node_pressure) np_[k.c_str()] = to_numpy(std::move(v));
    out["node_pressure"] = np_;

    // node_cavitation dict
    py::dict nc;
    for (auto& [k, v] : r.node_cavitation) nc[k.c_str()] = to_numpy_int(std::move(v));
    out["node_cavitation"] = nc;

    // node_cavity_volume dict
    py::dict ncv;
    for (auto& [k, v] : r.node_cavity_volume) ncv[k.c_str()] = to_numpy(std::move(v));
    out["node_cavity_volume"] = ncv;

    // node_cavity_active dict
    py::dict nca;
    for (auto& [k, v] : r.node_cavity_active) nca[k.c_str()] = to_numpy_int(std::move(v));
    out["node_cavity_active"] = nca;

    // node_cavity_collapse_flag dict
    py::dict nccf;
    for (auto& [k, v] : r.node_cavity_collapse_flag) nccf[k.c_str()] = to_numpy_int(std::move(v));
    out["node_cavity_collapse_flag"] = nccf;

    // node_cavity_collapse_count dict
    py::dict nccc;
    for (auto& [k, v] : r.node_cavity_collapse_count) nccc[k.c_str()] = to_numpy_int(std::move(v));
    out["node_cavity_collapse_count"] = nccc;

    // pipe_flow_gpm dict
    py::dict pf;
    for (auto& [k, v] : r.pipe_flow_gpm) pf[k.c_str()] = to_numpy(std::move(v));
    out["pipe_flow_gpm"] = pf;

    // valve_position dict
    py::dict vp;
    for (auto& [k, v] : r.valve_position) vp[k.c_str()] = to_numpy(std::move(v));
    out["valve_position"] = vp;

    // valve_velocity dict
    py::dict vv;
    for (auto& [k, v] : r.valve_velocity) vv[k.c_str()] = to_numpy(std::move(v));
    out["valve_velocity"] = vv;

    // valve_setting dict (% open for Valve / Turbine)
    py::dict vs;
    for (auto& [k, v] : r.valve_setting) vs[k.c_str()] = to_numpy(std::move(v));
    out["valve_setting"] = vs;

    // pump_speed dict (% rated speed for Pump)
    py::dict ps;
    for (auto& [k, v] : r.pump_speed) ps[k.c_str()] = to_numpy(std::move(v));
    out["pump_speed"] = ps;

    // turbine_speed dict (% rated speed for Turbine)
    py::dict ts;
    for (auto& [k, v] : r.turbine_speed) ts[k.c_str()] = to_numpy(std::move(v));
    out["turbine_speed"] = ts;

    if (!r.pipe_profile_chainage_ft.empty()) {
        py::dict chainage;
        for (auto& [k, v] : r.pipe_profile_chainage_ft) {
            chainage[k.c_str()] = to_numpy(std::move(v));
        }
        out["pipe_profile_chainage_ft"] = chainage;

        py::dict head_profiles;
        for (auto& [k, v] : r.pipe_profile_head_ft) {
            head_profiles[k.c_str()] = to_numpy_2d(std::move(v));
        }
        out["pipe_profile_head"] = head_profiles;

        py::dict pressure_profiles;
        for (auto& [k, v] : r.pipe_profile_pressure_psi) {
            pressure_profiles[k.c_str()] = to_numpy_2d(std::move(v));
        }
        out["pipe_profile_pressure"] = pressure_profiles;

        py::dict velocity_profiles;
        for (auto& [k, v] : r.pipe_profile_velocity_fps) {
            velocity_profiles[k.c_str()] = to_numpy_2d(std::move(v));
        }
        out["pipe_profile_velocity_fps"] = velocity_profiles;

        py::dict cavitation_profiles;
        for (auto& [k, v] : r.pipe_profile_cavitation) {
            cavitation_profiles[k.c_str()] = to_numpy_2d_int(std::move(v));
        }
        out["pipe_profile_cavitation"] = cavitation_profiles;

        if (!r.pipe_profile_cavity_volume.empty()) {
            py::dict cavity_volume_profiles;
            for (auto& [k, v] : r.pipe_profile_cavity_volume) {
                cavity_volume_profiles[k.c_str()] = to_numpy_2d(std::move(v));
            }
            out["pipe_profile_cavity_volume"] = cavity_volume_profiles;
        }

        if (!r.pipe_profile_cavity_active.empty()) {
            py::dict cavity_active_profiles;
            for (auto& [k, v] : r.pipe_profile_cavity_active) {
                cavity_active_profiles[k.c_str()] = to_numpy_2d_int(std::move(v));
            }
            out["pipe_profile_cavity_active"] = cavity_active_profiles;
        }
    }

    if (!r.pipe_wave_speed_design_fps.empty()) {
        py::dict design_a;
        for (const auto& [k, v] : r.pipe_wave_speed_design_fps) {
            design_a[k.c_str()] = v;
        }
        out["pipe_wave_speed_design_fps"] = design_a;

        py::dict adjusted_a;
        for (const auto& [k, v] : r.pipe_wave_speed_adjusted_fps) {
            adjusted_a[k.c_str()] = v;
        }
        out["pipe_wave_speed_adjusted_fps"] = adjusted_a;

        py::dict distortion;
        for (const auto& [k, v] : r.pipe_distortion_pct) {
            distortion[k.c_str()] = v;
        }
        out["pipe_distortion_pct"] = distortion;

        py::dict num_segments;
        for (const auto& [k, v] : r.pipe_num_segments) {
            num_segments[k.c_str()] = v;
        }
        out["pipe_num_segments"] = num_segments;

        py::dict courant;
        for (const auto& [k, v] : r.pipe_courant_number) {
            courant[k.c_str()] = v;
        }
        out["pipe_courant_number"] = courant;
    }

    if (!r.node_max_head_ft.empty()) {
        py::dict n_min_h, n_max_h, n_min_p, n_max_p;
        for (const auto& [k, v] : r.node_min_head_ft) n_min_h[k.c_str()] = v;
        for (const auto& [k, v] : r.node_max_head_ft) n_max_h[k.c_str()] = v;
        for (const auto& [k, v] : r.node_min_pressure_psi) n_min_p[k.c_str()] = v;
        for (const auto& [k, v] : r.node_max_pressure_psi) n_max_p[k.c_str()] = v;
        out["node_min_head_ft"] = n_min_h;
        out["node_max_head_ft"] = n_max_h;
        out["node_min_pressure_psi"] = n_min_p;
        out["node_max_pressure_psi"] = n_max_p;
    }
    if (!r.pipe_max_head_ft.empty()) {
        py::dict p_min_h, p_max_h;
        for (auto& [k, v] : r.pipe_min_head_ft) p_min_h[k.c_str()] = to_numpy(std::move(v));
        for (auto& [k, v] : r.pipe_max_head_ft) p_max_h[k.c_str()] = to_numpy(std::move(v));
        out["pipe_min_head_ft"] = p_min_h;
        out["pipe_max_head_ft"] = p_max_h;
    }

    if (!r.pipe_interior_dvcm_grid_indices.empty()) {
        py::dict dvcm_indices;
        for (const auto& [k, v] : r.pipe_interior_dvcm_grid_indices) {
            dvcm_indices[k.c_str()] = v;
        }
        out["pipe_interior_dvcm_grid_indices"] = dvcm_indices;
    }

    return out;
}

static py::dict grid_report_to_dict(GridReport&& report) {
    py::dict out;
    out["dt"] = report.dt_s;

    auto dict_from_map = [](const auto& m) {
        py::dict d;
        for (const auto& [k, v] : m) {
            d[k.c_str()] = v;
        }
        return d;
    };

    if (!report.pipe_wave_speed_design_fps.empty()) {
        out["pipe_length_ft"] = dict_from_map(report.pipe_length_ft);
        out["pipe_wave_speed_design_fps"] = dict_from_map(report.pipe_wave_speed_design_fps);
        out["pipe_wave_speed_adjusted_fps"] = dict_from_map(report.pipe_wave_speed_adjusted_fps);
        out["pipe_distortion_pct"] = dict_from_map(report.pipe_distortion_pct);
        out["pipe_num_segments"] = dict_from_map(report.pipe_num_segments);
        out["pipe_dx_ft"] = dict_from_map(report.pipe_dx_ft);
        out["pipe_courant_number"] = dict_from_map(report.pipe_courant_number);
    }

    if (!report.pipe_interior_dvcm_grid_indices.empty()) {
        py::dict dvcm_indices;
        for (const auto& [k, v] : report.pipe_interior_dvcm_grid_indices) {
            dvcm_indices[k.c_str()] = v;
        }
        out["pipe_interior_dvcm_grid_indices"] = dvcm_indices;
    }

    out["distortion_warning"] = report.distortion_warning;
    out["distortion_limit_exceeded"] = report.distortion_limit_exceeded;
    return out;
}

PYBIND11_MODULE(_rthym_moc, m) {
    m.doc() = R"pbdoc(
        rthym_moc – High-performance 1-D Method of Characteristics transient
        hydraulic solver.  C++ core with Python bindings via PyBind11.

        Units on all API boundaries:
          Lengths / heads  : ft
          Pressures        : psi
          Flows            : GPM
          Wave speed       : ft/s
          Time             : s
    )pbdoc";

    py::enum_<ValveCurve>(m, "ValveCurve")
        .value("Linear",    ValveCurve::Linear)
        .value("Gate",      ValveCurve::Gate)
        .value("Butterfly", ValveCurve::Butterfly)
        .value("Globe",     ValveCurve::Globe)
        .value("PowerLaw",  ValveCurve::PowerLaw)
        .value("Custom",    ValveCurve::Custom)
        .export_values();

    py::enum_<CheckValveType>(m, "CheckValveType")
        .value("Ideal",       CheckValveType::Ideal)
        .value("Swing",       CheckValveType::Swing)
        .value("TiltingDisc", CheckValveType::TiltingDisc)
        .value("DualPlate",   CheckValveType::DualPlate)
        .value("Nozzle",      CheckValveType::Nozzle)
        .value("Custom",      CheckValveType::Custom)
        .export_values();

    // ── NodeInput ──────────────────────────────────────────────────────────
    py::class_<NodeInput>(m, "NodeInput",
        R"pbdoc(
        Describes one node (junction, reservoir, valve, pump, surge tank, etc.).

        Parameters
        ----------
        id : str
        type : str
            One of: "Junction", "Tank", "PressureBoundary",
                "AirValve", "CheckValve",
                    "Valve", "Turbine", "Pump",
                    "Standpipe" (open surge tank — R-THYM SurgeControl),
                    "HydropneumaticTank" (closed pressurized vessel — R-THYM SurgeTank),
                    "InflowNode", "OutflowNode", "SurgeReliefValve" (or "SRV"),
                    "SurgeAnticipationValve" (or "SAV")
        elevation : float, ft
        head : float, ft
            For Tank/PressureBoundary: HGL.
                        For Standpipe: initial water-surface elevation (ft HGL).
            For HydropneumaticTank: steady-state pipeline head at the
              connection point (used to compute the initial gas constant).
        level : float, %
            Tank fill level 0–100. Retained for compatibility; when both are
            present, ``head`` is treated as the authoritative tank HGL.
        max_level : float, ft
            Tank depth at 100% full. Used with ``level`` only to derive a
            display/compatibility value; imported steady-state initialisation
            uses ``head`` directly.
        demand : float, GPM
        current_speed : float, %   (Pump)
        current_setting : float, % open   (Valve / Turbine)
        design_head : float, ft   (Pump BEP head)
        design_flow : float, GPM  (Pump BEP flow)
        k_open : float
            Valve residual fully-open loss coefficient (0 = legacy).
        diameter : float, inches
            Valve/Turbine: orifice diameter.
            HydropneumaticTank: connection orifice diameter.
            AirValve: large-orifice air-admission diameter.
        air_release_head : float, ft
            AirValve: gauge head offset applied to the vent reference.
            Default 0.0, so the vent references atmosphere at the node elevation.
        air_release_diameter : float, inches
            AirValve: small-orifice air-release diameter used during repressurisation.
        design_velocity : float, ft/s  (Turbine; computed from design_flow if 0)
        tank_area : float, ft²  (Standpipe cross-sectional area)
        gas_volume : float, ft³
            HydropneumaticTank: initial trapped gas volume. Default 10.
            AirValve: initial trapped air-pocket volume inside the valve body.
        tank_volume : float, ft³
            HydropneumaticTank: total vessel volume (gas + water). Default 30.
            AirValve: maximum local air-pocket chamber volume.
        polytropic_n : float
            HydropneumaticTank: polytropic exponent (1.0=isothermal, 1.4=adiabatic).
            Default 1.2 (typical for air-charged vessels).
        loss_coeff_in : float
            HydropneumaticTank: orifice discharge coefficient C_d for inflow
            (water entering the tank, gas compresses). Default 0.7.
            AirValve: large-orifice admission discharge coefficient.
        loss_coeff_out : float
            HydropneumaticTank: orifice discharge coefficient C_d for outflow
            (water leaving the tank, gas expands). Default 0.7.
            AirValve: small-orifice release discharge coefficient.
        )pbdoc")
        .def(py::init<>())
        .def_readwrite("id",               &NodeInput::id)
        // type is exposed as string property (converts to/from NodeType enum)
        .def_property("type",
            [](const NodeInput& self) { return nodeTypeToStr(self.type); },
            [](NodeInput& self, const std::string& s) {
                const auto parsed = parseNodeType(s);
                if (parsed == NodeType::Junction && s != "Junction") {
                    throw py::value_error("Unknown node type: " + s);
                }
                self.type = parsed;
            })
        .def_readwrite("elevation",        &NodeInput::elevation)
        .def_readwrite("head",             &NodeInput::head)
        .def_readwrite("level",            &NodeInput::level)
        .def_readwrite("max_level",        &NodeInput::max_level)
        .def_readwrite("demand",           &NodeInput::demand)
        .def_readwrite("pressure_dependent_demand", &NodeInput::pressure_dependent_demand)
        .def_readwrite("current_speed",    &NodeInput::current_speed)
        .def_readwrite("has_power",        &NodeInput::has_power)
        .def_readwrite("inertia_wr2",      &NodeInput::inertia_wr2)
        .def_readwrite("speed_rpm",        &NodeInput::speed_rpm)
        .def_readwrite("efficiency",       &NodeInput::efficiency)
        .def_readwrite("ramp_time",        &NodeInput::ramp_time)
        .def_readwrite("specific_speed",   &NodeInput::specific_speed)
        .def_readwrite("current_setting",  &NodeInput::current_setting)
        .def_readwrite("design_head",      &NodeInput::design_head)
        .def_readwrite("design_flow",      &NodeInput::design_flow)
        .def_readwrite("pump_curve",       &NodeInput::pump_curve)
        .def_readwrite("k_open",           &NodeInput::k_open)
        .def_readwrite("valve_curve",      &NodeInput::valve_curve)
        .def_readwrite("valve_curve_exponent", &NodeInput::valve_curve_exponent)
        .def_readwrite("valve_tau_curve",  &NodeInput::valve_tau_curve)
        .def_readwrite("set_head",         &NodeInput::set_head)
        .def_readwrite("low_set_head",     &NodeInput::low_set_head)
        .def_readwrite("sav_hold_time",    &NodeInput::sav_hold_time)
        .def_readwrite("opening_time",     &NodeInput::opening_time)
        .def_readwrite("closing_time",     &NodeInput::closing_time)
        .def_readwrite("tailwater_depth",  &NodeInput::tailwater_depth)
        .def_readwrite("diameter",         &NodeInput::diameter)
        .def_readwrite("air_release_head", &NodeInput::air_release_head)
        .def_readwrite("air_release_diameter", &NodeInput::air_release_diameter)
        .def_readwrite("air_polytropic_n", &NodeInput::air_polytropic_n)
        .def_readwrite("air_anti_slam_diameter", &NodeInput::air_anti_slam_diameter)
        .def_readwrite("air_float_switch_psi", &NodeInput::air_float_switch_psi)
        .def_readwrite("design_velocity",  &NodeInput::design_velocity)
        .def_readwrite("tank_area",        &NodeInput::tank_area)
        .def_readwrite("overflow_elevation", &NodeInput::overflow_elevation)
        // Hydropneumatic tank fields
        .def_readwrite("gas_volume",       &NodeInput::gas_volume)
        .def_readwrite("tank_volume",      &NodeInput::tank_volume)
        .def_readwrite("polytropic_n",     &NodeInput::polytropic_n)
        .def_readwrite("loss_coeff_in",    &NodeInput::loss_coeff_in)
        .def_readwrite("loss_coeff_out",   &NodeInput::loss_coeff_out)
        // CheckValve closure dynamics & orientation-free device topology (F5)
        .def_readwrite("closure_time",     &NodeInput::closure_time)
        .def_readwrite("flipped",          &NodeInput::flipped)
        .def_readwrite("check_valve_type", &NodeInput::check_valve_type)
        .def_readwrite("check_valve_thorley_coeff", &NodeInput::check_valve_thorley_coeff)
        .def_readwrite("check_valve_thorley_exp",   &NodeInput::check_valve_thorley_exp)
        .def_readwrite("check_valve_thorley_curve", &NodeInput::check_valve_thorley_curve)
        .def_readwrite("upstream_pipe",    &NodeInput::upstream_pipe);

    py::enum_<FrictionFormula>(m, "FrictionFormula")
        .value("HazenWilliams", FrictionFormula::HazenWilliams)
        .value("DarcyWeisbach", FrictionFormula::DarcyWeisbach)
        .value("ChezyManning",  FrictionFormula::ChezyManning)
        .export_values();

    // ── PipeInput ──────────────────────────────────────────────────────────
    py::class_<PipeInput>(m, "PipeInput",
        R"pbdoc(
        Describes one pipe segment.

        Parameters
        ----------
        id : str
        from_node : str   upstream node id
        to_node : str     downstream node id
        length : float, ft
        diameter : float, inches
        roughness : float   Hazen-Williams C (default 120)
        minor_loss : float
            Dimensionless local-loss coefficient K distributed across the pipe.
        flow_gpm : float, GPM   initial steady-state flow (+ = from→to)
        wall_thickness : float, inches   (for elastic wave speed; default 0.25)
        youngs_modulus : float, psi      (0 = rigid pipe → default 4000 ft/s)
        poissons_ratio : float           (default 0.3)
        elevation_profile : list[tuple[float, float]]
            Optional piecewise-linear survey as (chainage_ft, elevation_ft) from
            the upstream pipe end. Empty → linear between from_node and to_node
            elevations (default).
        creep_compliance : list[float]
            Viscoelastic wall (PVC, HDPE): Kelvin-Voigt creep coefficients J_k in 1/Pa.
            Empty (default) = elastic wall. Same length as retardation_times.
        retardation_times : list[float]
            Kelvin-Voigt retardation times tau_k in seconds.
        interior_dvcm_chainages_ft : list[float]
            Sparse interior DVCM watchpoints (chainage ft from from_node). When
            non-empty and enable_interior_dvcm is on, cavity physics runs only at
            the nearest MOC grid index for each chainage.
        )pbdoc")
        .def(py::init<>())
        .def_readwrite("id",             &PipeInput::id)
        .def_readwrite("from_node",      &PipeInput::from_node)
        .def_readwrite("to_node",        &PipeInput::to_node)
        .def_readwrite("length",         &PipeInput::length)
        .def_readwrite("diameter",       &PipeInput::diameter)
        .def_readwrite("roughness",      &PipeInput::roughness)
        .def_readwrite("friction_formula", &PipeInput::friction_formula)
        .def_readwrite("minor_loss",     &PipeInput::minor_loss)
        .def_readwrite("flow_gpm",       &PipeInput::flow_gpm)
        .def_readwrite("wall_thickness", &PipeInput::wall_thickness)
        .def_readwrite("youngs_modulus", &PipeInput::youngs_modulus)
        .def_readwrite("poissons_ratio", &PipeInput::poissons_ratio)
        .def_readwrite("elevation_profile", &PipeInput::elevation_profile)
        .def_readwrite("interior_dvcm_chainages_ft", &PipeInput::interior_dvcm_chainages_ft)
        .def_readwrite("creep_compliance", &PipeInput::creep_compliance)
        .def_readwrite("retardation_times", &PipeInput::retardation_times)
        .def("add_creep_element", &PipeInput::add_creep_element,
             py::arg("compliance_per_pa"), py::arg("retardation_time_s"))
        .def("clear_creep", &PipeInput::clear_creep);

    // ── CavitationModel Enum ─────────────────────────────────────────────
    py::enum_<CavitationModel>(m, "CavitationModel")
        .value("LegacyClamp", CavitationModel::LegacyClamp)
        .value("DVCM", CavitationModel::DVCM)
        .export_values();

    // ── TransientFrictionModel Enum ──────────────────────────────────────
    py::enum_<TransientFrictionModel>(m, "TransientFrictionModel")
        .value("Steady", TransientFrictionModel::Steady)
        .value("QuasiSteady", TransientFrictionModel::QuasiSteady)
        .value("BrunoneIIR", TransientFrictionModel::BrunoneIIR)
        .value("Vitkovsky", TransientFrictionModel::Vitkovsky)
        .value("VardyBrownIIR", TransientFrictionModel::VardyBrownIIR)
        .value("VitkovskyCorrected", TransientFrictionModel::VitkovskyCorrected)
        .export_values();

    // ── ControlType Enum ───────────────────────────────────────────────────
    py::enum_<ControlType>(m, "ControlType")
        .value("Threshold", ControlType::Threshold)
        .value("Deadband", ControlType::Deadband)
        .value("PID", ControlType::PID)
        .value("PCV", ControlType::PCV)
        .export_values();

    // ── ControlRuleInput ───────────────────────────────────────────────────
    py::class_<ControlRuleInput>(m, "ControlRuleInput")
        .def(py::init<>())
        .def_readwrite("id", &ControlRuleInput::id)
        .def_readwrite("type", &ControlRuleInput::type)
        .def_readwrite("monitored_node", &ControlRuleInput::monitored_node)
        .def_readwrite("controlled_node", &ControlRuleInput::controlled_node)
        .def_readwrite("monitored_quantity", &ControlRuleInput::monitored_quantity)
        .def_readwrite("monitored_pipe", &ControlRuleInput::monitored_pipe)
        .def_readwrite("condition", &ControlRuleInput::condition)
        .def_readwrite("threshold", &ControlRuleInput::threshold)
        .def_readwrite("target", &ControlRuleInput::target)
        .def_readwrite("deadband", &ControlRuleInput::deadband)
        .def_readwrite("action", &ControlRuleInput::action)
        .def_readwrite("kp", &ControlRuleInput::kp)
        .def_readwrite("ki", &ControlRuleInput::ki)
        .def_readwrite("kd", &ControlRuleInput::kd);

    // ── MOCSolver ──────────────────────────────────────────────────────────
    py::class_<MOCSolver>(m, "MOCSolver",
        R"pbdoc(
        1-D Method of Characteristics (MOC) transient hydraulic solver.

        Workflow
        --------
        1. Build the network topology by calling add_node() and add_pipe().
        2. Call run() to execute the full transient simulation.
        3. Inspect the returned dict of numpy arrays.

        For scripted transients (e.g. valve closure), call run() with a short
        total_time, then update settings via set_valve_setting() / set_pump_speed(),
        then call run() again.  The solver state persists between calls.

        Note: run() calls initGrid() internally each time, which resets the MOC
        grid from the steady-state initial conditions provided in the node/pipe
        inputs.  To continue from a prior transient state, use the step-based API
        (not yet exposed – extend stepMOC() binding as needed).
        )pbdoc")
        .def(py::init<>())
        .def("add_node", &MOCSolver::add_node,
            py::arg("node"),
            "Append a node to the network topology.")
        .def("add_pipe", &MOCSolver::add_pipe,
            py::arg("pipe"),
            "Append a pipe to the network topology.")
        .def("clear", &MOCSolver::clear,
            "Remove all nodes and pipes from the solver.")
        .def("add_control_rule", &MOCSolver::add_control_rule,
            py::arg("rule"),
            "Register an operational control rule.")
        .def("clear_control_rules", &MOCSolver::clear_control_rules,
            "Clear all registered operational control rules.")
        .def("get_node_head", &MOCSolver::get_node_head,
            py::arg("id"),
            "Query the current piezometric HGL head (ft) of a node.")
        .def("get_node_pressure", &MOCSolver::get_node_pressure,
            py::arg("id"),
            "Query the current gauge pressure (psi) of a node.")
        .def("get_node_gas_volume", &MOCSolver::get_node_gas_volume,
            py::arg("id"),
            "Query the current gas volume (ft3) of a hydropneumatic tank or air valve.")
        .def("get_node_tank_flow_gpm", &MOCSolver::get_node_tank_flow_gpm,
            py::arg("id"),
            "Query the current transient flow (GPM) into/out of a hydropneumatic tank.")
        .def("set_valve_setting", &MOCSolver::set_valve_setting,
            py::arg("id"), py::arg("pct_open"),
            "Update a valve's opening (0=closed, 100=fully open) mid-simulation.")
        .def("set_node_type", &MOCSolver::set_node_type,
            py::arg("id"), py::arg("type_str"),
            "Update a node's type mid-simulation.")
        .def("set_pump_speed", &MOCSolver::set_pump_speed,
            py::arg("id"), py::arg("pct_speed"),
            "Update a pump's speed (0=off, 100=rated speed) mid-simulation.")
        .def("set_pump_command_speed", &MOCSolver::set_pump_command_speed,
            py::arg("id"), py::arg("pct_speed"),
            "Update a pump's commanded target speed mid-simulation for VFD ramping.")
        .def("set_pump_power", &MOCSolver::set_pump_power,
            py::arg("id"), py::arg("has_power"),
            "Set whether a pump has electrical power (affects PCV shutdown hold logic).")
        .def("set_pump_curve", &MOCSolver::set_pump_curve,
            py::arg("id"), py::arg("curve"),
            "Set custom (flow_gpm, head_ft) pump curve points for a Pump node.")
        .def("clear_pump_curve", &MOCSolver::clear_pump_curve,
            py::arg("id"),
            "Clear custom pump curve points on a Pump node (reverts to 1-point design curve).")
        .def("add_pump_curve_point", &MOCSolver::add_pump_curve_point,
            py::arg("id"), py::arg("flow_gpm"), py::arg("head_ft"),
            "Append a (flow_gpm, head_ft) point to a Pump node's custom curve.")
        .def("set_psi_to_ft", &MOCSolver::set_psi_to_ft,
            py::arg("psi_to_ft"),
            "Configure the psi-to-ft head conversion constant (e.g. PSI_TO_FT_EXACT = 2.3066587).")
        .def("get_psi_to_ft", &MOCSolver::get_psi_to_ft,
            "Return the currently configured psi-to-ft head conversion constant.")
        .def("set_pressure_dependent_demand", &MOCSolver::set_pressure_dependent_demand,
            py::arg("enable"),
            "Enable global pressure-dependent orifice demands Q(t) = Q0 * sqrt((H - z)/(H0 - z)).")
        .def("get_pressure_dependent_demand", &MOCSolver::get_pressure_dependent_demand,
            "Return whether global pressure-dependent demand mode is enabled.")
        .def("set_cavitation_model", &MOCSolver::set_cavitation_model,
            py::arg("cavitation_model"),
            "Select the cavitation model used by subsequent run() calls.")
        .def("get_cavitation_model", &MOCSolver::get_cavitation_model,
            "Return the currently configured cavitation model.")
        .def("set_friction_model", &MOCSolver::set_friction_model,
            py::arg("friction_model"),
            "Select the transient friction model used by subsequent run() calls.")
        .def("get_friction_model", &MOCSolver::get_friction_model,
            "Return the currently configured transient friction model.")
        .def("set_enable_interior_dvcm", &MOCSolver::set_enable_interior_dvcm,
            py::arg("enable"),
            "Enable interior-point DVCM on uninterrupted pipe reaches (default off).")
        .def("get_enable_interior_dvcm", &MOCSolver::get_enable_interior_dvcm,
            "Return whether interior-point DVCM is enabled for subsequent run() calls.")
        .def("set_interpolation_mode", &MOCSolver::set_interpolation_mode,
            py::arg("enable"),
            "Enable spatial interpolation-based variable grid MOC solver.")
        .def("get_interpolation_mode", &MOCSolver::get_interpolation_mode,
            "Return whether spatial interpolation mode is enabled.")
        .def("set_max_segments_per_pipe", &MOCSolver::set_max_segments_per_pipe,
            py::arg("max_segments"),
            "Cap MOC segments per pipe (0 = uncapped). Minimum 2 segments enforced in initGrid().")
        .def("get_max_segments_per_pipe", &MOCSolver::get_max_segments_per_pipe,
            "Return the per-pipe MOC segment cap (0 = uncapped).")
        .def("set_max_wave_speed_distortion", &MOCSolver::set_max_wave_speed_distortion,
            py::arg("max_fraction"),
            "Set max |a'-a|/a fraction before warn/error (e.g. 0.15); negative disables.")
        .def("get_max_wave_speed_distortion", &MOCSolver::get_max_wave_speed_distortion,
            "Return the wave-speed distortion limit fraction (<0 = disabled).")
        .def("set_wave_speed_distortion_action",
            [](MOCSolver& self, const std::string& action) {
                std::string lowered = action;
                for (char& ch : lowered) {
                    ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
                }
                if (lowered == "warn") {
                    self.set_wave_speed_distortion_action(WaveSpeedDistortionAction::Warn);
                } else if (lowered == "error") {
                    self.set_wave_speed_distortion_action(WaveSpeedDistortionAction::Error);
                } else {
                    throw std::invalid_argument(
                        "wave_speed_distortion_action must be 'warn' or 'error'");
                }
            },
            py::arg("action"),
            "Select warn vs error when distortion exceeds set_max_wave_speed_distortion().")
        .def("get_grid_distortion_warning", &MOCSolver::get_grid_distortion_warning,
            "Return the warning message from the last run() or get_grid_report(), or empty if none.")
        .def("get_standpipe_warnings", &MOCSolver::get_standpipe_warnings,
            "Return any standpipe drain/overflow warnings recorded during the last run().")
        .def("get_steady_head_warnings", &MOCSolver::get_steady_head_warnings,
            "Return any steady-state head-consistency warnings (> 0.5 ft residual) from initGrid().")
        .def("get_standpipe_level", &MOCSolver::get_standpipe_level,
            py::arg("id"),
            "Return the current free-surface elevation (ft HGL) of a Standpipe node.")
        .def("set_site_elevation", &MOCSolver::set_site_elevation,
            py::arg("elev_ft"),
            "Set site elevation (ft above sea level) to compute barometric atmospheric head (F13).")
        .def("get_site_elevation", &MOCSolver::get_site_elevation,
            "Return configured site elevation in feet.")
        .def("get_atmospheric_head_ft", &MOCSolver::get_atmospheric_head_ft,
            "Return barometric atmospheric pressure head (ft of water) at configured site elevation.")
        .def("get_pipe_friction_factor", &MOCSolver::get_pipe_friction_factor,
            py::arg("pipe_id"),
            "Return the active Darcy-Weisbach friction factor f for a pipe.")
        .def("get_pipe_vb_b_star", &MOCSolver::get_pipe_vb_b_star,
            py::arg("pipe_id"),
            "Return the active Vardy-Brown kernel decay parameter B* for a pipe.")
        .def("get_grid_report",
            [](MOCSolver& self, double dt) {
                return grid_report_to_dict(self.get_grid_report(dt));
            },
            py::arg("dt"),
            R"pbdoc(
            Build the MOC grid for ``dt`` and return Courant-adjusted wave speeds without
            time integration.

            Returns a dict with per-pipe ``pipe_wave_speed_design_fps``,
            ``pipe_wave_speed_adjusted_fps``, ``pipe_distortion_pct``,
            ``pipe_num_segments``, ``pipe_dx_ft``, and ``pipe_courant_number``
            (expected ≈ 1.0). When ``set_max_wave_speed_distortion()`` is active,
            ``distortion_warning`` / ``distortion_limit_exceeded`` reflect the policy;
            ``error`` action raises ``RuntimeError`` here as in ``run()``.
            )pbdoc")
        .def("set_generator_connected", &MOCSolver::set_pump_power,
            py::arg("id"), py::arg("connected"),
            "Set whether a turbine's generator is connected to the grid (equivalent to has_power).")
        .def("set_node_demand", &MOCSolver::set_node_demand,
            py::arg("id"), py::arg("demand_gpm"),
            "Update a junction demand mid-simulation.")
        .def("set_node_head", &MOCSolver::set_node_head,
            py::arg("id"), py::arg("head_ft"),
            "Update a fixed-head boundary node's stored head between runs.")
        .def("initGrid", &MOCSolver::initGrid,
            "Initialize the MOC grid and reset running envelopes for step-by-step execution.")
        .def("stepMOC", &MOCSolver::stepMOC,
            "Advance the MOC solver by one timestep dt and update every-step running extremes.")
        .def("set_dt", &MOCSolver::set_dt,
            py::arg("dt"),
            "Configure timestep dt (s) for step-by-step execution.")
        .def("get_dt", &MOCSolver::get_dt,
            "Return the currently configured timestep dt (s).")
        .def("capture_step_snapshot",
            [](const MOCSolver& self) {
                const StepSnapshot snap = self.capture_step_snapshot();
                py::dict nodes_out;
                for (const auto& nd : snap.nodes) {
                    py::dict d;
                    d["type"] = nd.type;
                    d["pressure_psi"] = nd.pressure_psi;
                    d["upstream_head_ft"] = nd.upstream_head_ft;
                    d["downstream_head_ft"] = nd.downstream_head_ft;
                    d["flow_gpm"] = nd.flow_gpm;
                    d["min_head_ft"] = nd.min_head_ft;
                    d["max_head_ft"] = nd.max_head_ft;
                    d["min_pressure_psi"] = nd.min_pressure_psi;
                    d["max_pressure_psi"] = nd.max_pressure_psi;
                    d["min_head_time_s"] = nd.min_head_time_s;
                    d["max_head_time_s"] = nd.max_head_time_s;
                    if (nd.valve_position.has_value()) {
                        d["valve_position"] = *nd.valve_position;
                    }
                    if (nd.surge_level_ft.has_value()) {
                        d["surge_level_ft"] = *nd.surge_level_ft;
                    }
                    if (nd.gas_volume_ft3.has_value()) {
                        d["gas_volume_ft3"] = *nd.gas_volume_ft3;
                    }
                    if (nd.gas_pressure_psi.has_value()) {
                        d["gas_pressure_psi"] = *nd.gas_pressure_psi;
                    }
                    if (nd.tank_flow_gpm.has_value()) {
                        d["tank_flow_gpm"] = *nd.tank_flow_gpm;
                    }
                    nodes_out[nd.id.c_str()] = d;
                }
                py::dict out;
                out["time_s"] = snap.time_s;
                out["nodes"] = nodes_out;
                return out;
            },
            "Capture current step snapshot including exact every-micro-step running extremes.")
        .def("set_valve_schedule",
            [](MOCSolver& self,
               const std::string& id,
               const std::vector<std::pair<double,double>>& schedule) {
                self.set_valve_schedule(id, schedule);
            },
            py::arg("id"), py::arg("schedule"),
            R"pbdoc(
            Register a time-varying opening schedule for a Valve node.

            Parameters
            ----------
            id : str
                Valve node id (must already be added via add_node).
            schedule : list[tuple[float, float]]
                List of (time_s, pct_open) pairs in ascending time order.
                pct_open is 0 (closed) … 100 (fully open).
                Values are linearly interpolated during run().
                Outside the schedule range the nearest endpoint value is held.

            Examples
            --------
            # Linear closure from 100 % to 0 % over 3 seconds
            solver.set_valve_schedule("V1",
                [(t, max(0.0, 100.0 - 100.0/3.0 * t))
                 for t in [i * 0.01 for i in range(301)]])
            )pbdoc")
        .def("set_pump_schedule",
            [](MOCSolver& self,
               const std::string& id,
               const std::vector<std::pair<double,double>>& schedule) {
                self.set_pump_schedule(id, schedule);
            },
            py::arg("id"), py::arg("schedule"),
            R"pbdoc(
            Register a time-varying speed schedule for a Pump node.

            Parameters
            ----------
            id : str
                Pump node id (must already be added via add_node).
            schedule : list[tuple[float, float]]
                List of (time_s, pct_speed) pairs in ascending time order.
                pct_speed is 0 (off) … 100 (rated speed).
                Values are linearly interpolated during run().
                Outside the schedule range the nearest endpoint value is held.
            )pbdoc")
        .def("set_demand_schedule",
            [](MOCSolver& self,
               const std::string& id,
               const std::vector<std::pair<double,double>>& schedule) {
                self.set_demand_schedule(id, schedule);
            },
            py::arg("id"), py::arg("schedule"),
            R"pbdoc(
            Register a time-varying demand schedule for a Junction-like node.

            Parameters
            ----------
            id : str
                Node id (typically Junction, OutflowNode, or InflowNode).
            schedule : list[tuple[float, float]]
                List of (time_s, demand_gpm) pairs in ascending time order.
                Values are linearly interpolated during run().
            )pbdoc")
        .def("set_head_schedule",
            [](MOCSolver& self,
               const std::string& id,
               const std::vector<std::pair<double,double>>& schedule) {
                self.set_head_schedule(id, schedule);
            },
            py::arg("id"), py::arg("schedule"),
            R"pbdoc(
            Register a time-varying head schedule for a fixed-head node.

            Parameters
            ----------
            id : str
                Node id (typically PressureBoundary or Tank).
            schedule : list[tuple[float, float]]
                List of (time_s, head_ft) pairs in ascending time order.
                Values are linearly interpolated during run().
            )pbdoc")
        .def("run",
            [](MOCSolver& self,
               double total_time,
               double dt,
               double p_vapor_psi,
               double usf_tau,
               double k_bru,
               py::object cavitation_model,
               bool record_pipe_profiles,
               int profile_stride,
               bool enable_interior_dvcm,
               py::object friction_model) -> py::dict {
                std::optional<CavitationModel> cavitation_model_opt = std::nullopt;
                if (!cavitation_model.is_none()) {
                    cavitation_model_opt = cavitation_model.cast<CavitationModel>();
                }
                std::optional<TransientFrictionModel> friction_model_opt = std::nullopt;
                if (!friction_model.is_none()) {
                    friction_model_opt = friction_model.cast<TransientFrictionModel>();
                }
                return results_to_dict(
                    self.run(total_time, dt, p_vapor_psi, usf_tau, k_bru, cavitation_model_opt,
                             record_pipe_profiles, profile_stride, enable_interior_dvcm,
                             friction_model_opt));
            },
            py::arg("total_time"),
            py::arg("dt")          = 0.01,
            py::arg("p_vapor_psi") = -14.0,
            py::arg("usf_tau")     = 0.5,
            py::arg("k_bru")       = -1.0,
            py::arg("cavitation_model") = py::none(),
            py::arg("record_pipe_profiles") = false,
            py::arg("profile_stride") = 1,
            py::arg("enable_interior_dvcm") = false,
            py::arg("friction_model") = py::none(),
            R"pbdoc(
            Run the transient simulation and return results.

            Parameters
            ----------
            total_time : float
                Simulation duration in seconds.
            dt : float
                Time step in seconds (default 0.01 s = 10 ms).
                The Courant condition is enforced automatically by adjusting
                each pipe's wave speed to the nearest integer-segment solution.
            p_vapor_psi : float
                Vapour pressure threshold for cavitation detection (default −14 psi).
            usf_tau : float
                Boundary-layer relaxation time constant τ for the IIR unsteady
                friction filter (default 0.5 s).
            k_bru : float
                Brunone (1991) dimensionless unsteady-friction coefficient.

                **-1 (default)** — Dynamic Vardy-Brown (1996): k_Bru is computed
                automatically each timestep from the instantaneous pipe Reynolds
                number using ``k_Bru = C*/sqrt(π)``, ``C* = 7.41/Re^0.352``.
                This provides physically realistic damping without calibration.

                **0** — Steady friction only (no USF).

                **> 0** — User-supplied static value (calibrated). Typical
                turbulent pipe flow range: 0.02–0.15.
            cavitation_model : CavitationModel | None
                Optional cavitation model selector. When omitted, run() uses
                the solver's current setting from ``set_cavitation_model()``.
                The default solver setting is ``LegacyClamp``.
            friction_model : TransientFrictionModel | None
                Optional transient friction model selector. When omitted, run()
                uses the solver's current setting from ``set_friction_model()``.
                Default is ``BrunoneIIR`` (IIR Brunone / Vardy-Brown unsteady
                friction). ``Steady`` disables the unsteady term. ``Vitkovsky``
                uses local and convective acceleration (Bergant et al.).
                ``QuasiSteady`` updates Darcy ``f`` from Hazen–Williams at each
                characteristic foot from instantaneous local velocity (no USF).

            Returns
            -------
            dict with keys:
              "time"             : numpy.ndarray (num_steps,)  seconds
              "node_head"        : dict[node_id] → numpy.ndarray (num_steps,)  ft
              "node_pressure"    : dict[node_id] → numpy.ndarray (num_steps,)  psi
              "node_cavitation"  : dict[node_id] → numpy.ndarray (num_steps,)  0/1
              "pipe_flow_gpm"    : dict[pipe_id] → numpy.ndarray (num_steps,)  GPM

              Optional pipe-profile keys (when record_pipe_profiles=True):
                  "pipe_profile_chainage_ft" : dict[pipe_id] → numpy.ndarray (num_profile_points,)  ft
                  "pipe_profile_head"        : dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  ft
                  "pipe_profile_pressure"    : dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  psi
                  "pipe_profile_velocity_fps": dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  ft/s
                  "pipe_profile_cavitation"  : dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  0/1
                      (gauge pressure <= vapor pressure at local z(x); pre-DVCM screening)
                  "pipe_profile_cavity_volume" : dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  ft³
                      (interior DVCM cavity volume; only when enable_interior_dvcm=True)
                  "pipe_profile_cavity_active" : dict[pipe_id] → numpy.ndarray (num_steps, num_profile_points)  0/1
                      (interior DVCM active flag; only when enable_interior_dvcm=True)

              Diagnostic keys (populated when simulating with DVCM):
                  "node_cavity_volume" : dict[node_id] → numpy.ndarray (num_steps,)  ft³
                  "node_cavity_active" : dict[node_id] → numpy.ndarray (num_steps,)  0/1
                  "node_cavity_collapse_flag" : dict[node_id] → numpy.ndarray (num_steps,)  0/1 this step
                  "node_cavity_collapse_count" : dict[node_id] → numpy.ndarray (num_steps,)  cumulative count
            )pbdoc");

    m.def("evaluate_valve_tau", &MOCSolver::evaluate_valve_tau,
          py::arg("node"), py::arg("setting_pct"),
          "Evaluate dimensionless effective discharge opening tau in [0, 1] from stroke %.");

    m.def("evaluate_check_valve_vr", &MOCSolver::evaluate_check_valve_vr,
          py::arg("node"), py::arg("decel_fps2"),
          "Evaluate Thorley reverse closure velocity V_R (ft/s) from liquid deceleration |dV/dt| (ft/s^2).");

    m.def("atmospheric_head_ft_at_elevation", &MOCSolver::atmospheric_head_ft_at_elevation,
          py::arg("elev_ft"),
          "Return barometric atmospheric head (ft of water) at site elevation elev_ft.");

    m.def("vapor_pressure_psig_at_elevation", &MOCSolver::vapor_pressure_psig_at_elevation,
          py::arg("elev_ft"), py::arg("temp_f") = 68.0,
          "Return water vapor gauge pressure (psig) at site elevation elev_ft and water temperature temp_f.");

    // ── Module-level convenience constants ────────────────────────────────
    m.attr("G_FT_S2")          = G_FT_S2;
    m.attr("GPM_TO_CFS")       = GPM_TO_CFS;
    m.attr("PSI_TO_FT")        = PSI_TO_FT;
    m.attr("PSI_TO_FT_EXACT")  = PSI_TO_FT_EXACT;
}
