
from typing import Any, TypedDict

import numpy as np
from numpy.typing import NDArray

class _SimResultsRequired(TypedDict):
    time: NDArray[np.float64]
    node_head: dict[str, NDArray[np.float64]]
    node_pressure: dict[str, NDArray[np.float64]]
    node_cavitation: dict[str, NDArray[np.int_]]
    pipe_flow_gpm: dict[str, NDArray[np.float64]]


class SimResultsDict(_SimResultsRequired, total=False):
    node_cavity_volume: dict[str, NDArray[np.float64]]
    node_cavity_active: dict[str, NDArray[np.int_]]
    node_cavity_collapse_flag: dict[str, NDArray[np.int_]]
    node_cavity_collapse_count: dict[str, NDArray[np.int_]]
    valve_position: dict[str, NDArray[np.float64]]
    valve_velocity: dict[str, NDArray[np.float64]]
    pump_speed: dict[str, NDArray[np.float64]]
    pipe_profile_chainage_ft: dict[str, NDArray[np.float64]]
    pipe_profile_head: dict[str, NDArray[np.float64]]
    pipe_profile_pressure: dict[str, NDArray[np.float64]]
    pipe_profile_velocity_fps: dict[str, NDArray[np.float64]]
    pipe_profile_cavitation: dict[str, NDArray[np.int_]]
    pipe_profile_cavity_volume: dict[str, NDArray[np.float64]]
    pipe_profile_cavity_active: dict[str, NDArray[np.int_]]
    pipe_wave_speed_design_fps: dict[str, float]
    pipe_wave_speed_adjusted_fps: dict[str, float]
    pipe_distortion_pct: dict[str, float]
    pipe_num_segments: dict[str, int]
    pipe_courant_number: dict[str, float]
    pipe_interior_dvcm_grid_indices: dict[str, list[int]]
    node_min_head: dict[str, float]
    node_max_head: dict[str, float]
    node_min_pressure: dict[str, float]
    node_max_pressure: dict[str, float]
    pipe_min_head: dict[str, NDArray[np.float64]]
    pipe_max_head: dict[str, NDArray[np.float64]]


class GridReportDict(TypedDict, total=False):
    dt: float
    pipe_length_ft: dict[str, float]
    pipe_wave_speed_design_fps: dict[str, float]
    pipe_wave_speed_adjusted_fps: dict[str, float]
    pipe_distortion_pct: dict[str, float]
    pipe_num_segments: dict[str, int]
    pipe_dx_ft: dict[str, float]
    pipe_courant_number: dict[str, float]
    pipe_interior_dvcm_grid_indices: dict[str, list[int]]
    distortion_warning: str
    distortion_limit_exceeded: bool


class ValveCurve:
    Linear: ValveCurve
    Gate: ValveCurve
    Butterfly: ValveCurve
    Globe: ValveCurve
    PowerLaw: ValveCurve
    Custom: ValveCurve


class CheckValveType:
    Ideal: CheckValveType
    Swing: CheckValveType
    TiltingDisc: CheckValveType
    DualPlate: CheckValveType
    Nozzle: CheckValveType
    Custom: CheckValveType


class NodeInput:
    id: str
    type: str
    elevation: float
    head: float
    level: float
    max_level: float
    demand: float
    pressure_dependent_demand: bool
    current_speed: float
    has_power: bool
    current_setting: float
    design_head: float
    design_flow: float
    pump_curve: list[tuple[float, float]]
    k_open: float
    valve_curve: ValveCurve
    valve_curve_exponent: float
    valve_tau_curve: list[tuple[float, float]]
    set_head: float
    low_set_head: float
    sav_hold_time: float
    opening_time: float
    closing_time: float
    tailwater_depth: float
    diameter: float
    air_release_head: float
    air_release_diameter: float
    air_polytropic_n: float
    air_anti_slam_diameter: float
    air_float_switch_psi: float
    design_velocity: float
    tank_area: float
    overflow_elevation: float
    gas_volume: float
    tank_volume: float
    polytropic_n: float
    loss_coeff_in: float
    loss_coeff_out: float
    closure_time: float
    closure_damping: float
    flipped: bool
    check_valve_type: CheckValveType
    check_valve_thorley_coeff: float
    check_valve_thorley_exp: float
    check_valve_thorley_curve: list[tuple[float, float]]
    upstream_pipe: str
    inertia_wr2: float
    speed_rpm: float
    efficiency: float
    ramp_time: float
    specific_speed: float

    def __init__(self) -> None: ...


class FrictionFormula:
    HazenWilliams: FrictionFormula
    DarcyWeisbach: FrictionFormula
    ChezyManning: FrictionFormula


class PipeInput:
    id: str
    from_node: str
    to_node: str
    length: float
    diameter: float
    roughness: float
    friction_formula: FrictionFormula
    minor_loss: float
    flow_gpm: float
    wall_thickness: float
    youngs_modulus: float
    poissons_ratio: float
    elevation_profile: list[tuple[float, float]]
    interior_dvcm_chainages_ft: list[float]
    creep_compliance: list[float]
    retardation_times: list[float]
    def add_creep_element(self, compliance_per_pa: float, retardation_time_s: float) -> None: ...
    def clear_creep(self) -> None: ...

    def __init__(self) -> None: ...


class ControlType:
    Threshold: ControlType
    Deadband: ControlType
    PID: ControlType
    PCV: ControlType


class CavitationModel:
    LegacyClamp: CavitationModel
    DVCM: CavitationModel


class TransientFrictionModel:
    Steady: TransientFrictionModel
    QuasiSteady: TransientFrictionModel
    BrunoneIIR: TransientFrictionModel
    Vitkovsky: TransientFrictionModel
    VardyBrownIIR: TransientFrictionModel
    VitkovskyCorrected: TransientFrictionModel


class ControlRuleInput:
    id: str
    type: ControlType
    monitored_node: str
    controlled_node: str
    monitored_quantity: str
    monitored_pipe: str
    condition: str
    threshold: float
    target: float
    deadband: float
    action: str
    kp: float
    ki: float
    kd: float

    def __init__(self) -> None: ...


class MOCSolver:
    def __init__(self) -> None: ...
    def add_node(self, node: NodeInput) -> None: ...
    def add_pipe(self, pipe: PipeInput) -> None: ...
    def clear(self) -> None: ...
    def add_control_rule(self, rule: ControlRuleInput) -> None: ...
    def clear_control_rules(self) -> None: ...
    def get_node_head(self, id: str) -> float: ...
    def get_node_pressure(self, id: str) -> float: ...
    def get_node_gas_volume(self, id: str) -> float: ...
    def get_node_tank_flow_gpm(self, id: str) -> float: ...
    def set_valve_setting(self, id: str, pct_open: float) -> None: ...
    def set_pump_speed(self, id: str, pct_speed: float) -> None: ...
    def set_cavitation_model(self, cavitation_model: CavitationModel) -> None: ...
    def get_cavitation_model(self) -> CavitationModel: ...
    def set_friction_model(self, friction_model: TransientFrictionModel) -> None: ...
    def get_friction_model(self) -> TransientFrictionModel: ...
    def set_psi_to_ft(self, psi_to_ft: float) -> None: ...
    def get_psi_to_ft(self) -> float: ...
    def set_pressure_dependent_demand(self, enable: bool) -> None: ...
    def get_pressure_dependent_demand(self) -> bool: ...
    def set_pump_curve(self, id: str, curve: list[tuple[float, float]]) -> None: ...
    def clear_pump_curve(self, id: str) -> None: ...
    def add_pump_curve_point(self, id: str, flow_gpm: float, head_ft: float) -> None: ...
    def set_enable_interior_dvcm(self, enable: bool) -> None: ...
    def get_enable_interior_dvcm(self) -> bool: ...
    def set_interpolation_mode(self, enable: bool) -> None: ...
    def get_interpolation_mode(self) -> bool: ...
    def set_max_segments_per_pipe(self, max_segments: int) -> None: ...
    def get_max_segments_per_pipe(self) -> int: ...
    def set_max_wave_speed_distortion(self, max_fraction: float) -> None: ...
    def get_max_wave_speed_distortion(self) -> float: ...
    def set_wave_speed_distortion_action(self, action: str) -> None: ...
    def get_grid_distortion_warning(self) -> str: ...
    def get_standpipe_warnings(self) -> list[str]: ...
    def get_steady_head_warnings(self) -> list[str]: ...
    def get_standpipe_level(self, id: str) -> float: ...
    def set_site_elevation(self, elev_ft: float) -> None: ...
    def get_site_elevation(self) -> float: ...
    def get_atmospheric_head_ft(self) -> float: ...
    def get_pipe_friction_factor(self, pipe_id: str) -> float: ...
    def get_pipe_vb_b_star(self, pipe_id: str) -> float: ...
    def get_grid_report(self, dt: float) -> GridReportDict: ...
    def initGrid(self) -> None: ...
    def stepMOC(self) -> None: ...
    def set_dt(self, dt: float) -> None: ...
    def get_dt(self) -> float: ...
    def get_running_extremes(self) -> dict[str, Any]: ...
    def capture_step_snapshot(self) -> dict[str, Any]: ...
    def set_pump_power(self, id: str, has_power: bool) -> None: ...
    def set_node_demand(self, id: str, demand_gpm: float) -> None: ...
    def set_node_head(self, id: str, head_ft: float) -> None: ...
    def set_valve_schedule(self, id: str, schedule: list[tuple[float, float]]) -> None: ...
    def set_pump_schedule(self, id: str, schedule: list[tuple[float, float]]) -> None: ...
    def set_demand_schedule(self, id: str, schedule: list[tuple[float, float]]) -> None: ...
    def set_head_schedule(self, id: str, schedule: list[tuple[float, float]]) -> None: ...
    def run(
        self,
        total_time: float,
        dt: float = 0.01,
        p_vapor_psi: float = -14.0,
        usf_tau: float = 0.5,
        k_bru: float = -1.0,
        cavitation_model: CavitationModel | None = None,
        record_pipe_profiles: bool = False,
        profile_stride: int = 1,
        enable_interior_dvcm: bool = False,
        friction_model: TransientFrictionModel | None = None,
    ) -> SimResultsDict: ...


def evaluate_valve_tau(node: NodeInput, setting_pct: float) -> float: ...
def evaluate_check_valve_vr(node: NodeInput, decel_fps2: float) -> float: ...
def atmospheric_head_ft_at_elevation(elev_ft: float) -> float: ...
def vapor_pressure_psig_at_elevation(elev_ft: float, temp_f: float = 68.0) -> float: ...


G_FT_S2: float
GPM_TO_CFS: float
PSI_TO_FT: float
PSI_TO_FT_EXACT: float