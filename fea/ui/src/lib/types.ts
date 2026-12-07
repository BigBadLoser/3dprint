// Shapes of the JSON served by tfea/server.py. Fields marked optional may be
// missing in projects analysed by older versions.
export type Vec3 = [number, number, number];
export type Role = 'mesh' | 'rigid' | 'mass' | 'fastener' | 'carriage' | 'ground' | 'ignore';

export interface Status {
  job?: 'ingest' | 'refresh' | 'run' | 'fit' | 'cfd_setup' | 'cfd';
  state: 'idle' | 'running' | 'done' | 'error';
  message: string;
  error?: string | null;
  elapsed_s?: number;
  quiet_s?: number;
  log?: string[];
  console?: string[];
}

export interface Project {
  id: string;
  name?: string;
  created?: number;
  status: Status;
  has_results: boolean;
  /** results are behind the setup: 'fast' needs seconds to fix, 'full' a new analysis */
  stale?: false | 'fast' | 'full';
  headline: { mass_g: number; modes_hz: number[] } | null;
  /** airflow: what has been done, and whether it is behind the setup */
  cfd?: { report: boolean; results: boolean; report_stale: boolean; results_stale: boolean };
}

export interface Part {
  id: number;
  name: string;
  path: string[];
  role: Role;
  kind: string;
  material: string | null;
  reason: string;
  mass_g: number;
  volume_cm3: number;
  bbox: [Vec3, Vec3];
}

export interface Fastener { part_id: number; head: Vec3; tip: Vec3; diameter: number; head_radius: number }

export interface Frame {
  origin: Vec3; axis: Vec3; radial: Vec3; lateral: Vec3; travel?: Vec3;
  block_length: number; rail_width: number;
}

export interface Sensor { point: Vec3; source: string }

export interface Summary {
  parts: Part[];
  assumed?: Record<string, number>;
  from_profile?: string[];
  com_offset?: { along_rail: number; out: number; up: number; distance: number } | null;
  sensor?: Sensor | null;
  fasteners: Fastener[];
  frame: Frame | null;
  nozzle: Vec3;
  warnings: string[];
  materials?: Record<string, { E: number; nu: number; density: number }>;
}

export interface RoleEntry {
  role: Role; material: string | null; density?: number | null; group: string | null;
  kind: string; reason: string; group_mass_g: number | null;
}

export interface Variant { kept: string; kept_ids: number[]; dropped: string; dropped_ids: number[] }

export type Params = Record<string, unknown> & {
  printed_material?: string;
  gantry?: 'auto' | 'fixed';
  joints?: 'soft' | 'rigid';
  sensor_point?: Vec3 | null;
};

export interface Setup {
  roles: Record<string, RoleEntry>;
  params: Params;
  auto_roles?: Record<string, RoleEntry>;
  variants?: Variant[] | null;
}

export interface ShaperFit { name: string; freq: number; vibration: number; smoothing: number; score: number; max_accel: number }
export interface ShaperRec { best: string; shapers: ShaperFit[] }

export interface Mode {
  index: number;
  freq_hz: number;
  nozzle: Vec3;
  nozzle_dir: { along_rail: number; across_rail: number; third: number };
  energy: Record<string, number>;
  participation: Vec3;
  sensor?: Vec3;
}

export interface RigidBody { name: string; kind: string; part_ids: number[]; center: Vec3; translation: Vec3[]; rotation: Vec3[] }

export interface Measured { freq_hz: number[]; psd: number[]; shaper: ShaperRec; amp?: number[] }

export interface FitChange {
  name: string; label: string; keys: string[];
  old: Record<string, number>; new: Record<string, number>;
  factor: number; at_limit: boolean;
}
export interface Fit {
  axes: string[];
  range_hz: [number, number];
  changes: FitChange[];
  undetermined: { name: string; label: string }[];
  params: Record<string, number>;
  error: { before: number; after: number };
}
export interface Profile { params?: Record<string, number>; source?: string; saved?: number }

export interface Results {
  mass_g: number;
  n_nodes: number;
  modes: Mode[];
  frf: { freq_hz: number[]; x: number[]; y: number[] };
  shaper?: { x: ShaperRec; y: ShaperRec };
  rigid: RigidBody[];
  frame: Frame;
  gantry?: { source: string; span: number; mass: number } | null;
  warnings?: string[];
  timing_s: { total: number };
  measured?: { x?: Measured; y?: Measured };
  sensor?: Sensor | null;
  frf_sensor?: { x: number[]; y: number[] } | null;
  shaper_sensor?: { x: ShaperRec; y: ShaperRec } | null;
}

export interface Geometry { parts: { id: number; v: string; t: string }[] }
export interface MeshPayload { nodes: string; tris: string; tri_body: string; n_modes: number }

// ---- airflow (CFD) of the part-cooling duct

export interface CfdFan {
  name: string; centre: Vec3; normal: Vec3; axis: Vec3;
  width_mm: number; height_mm: number; open_fraction: number; rim: boolean;
  size_mm: Vec3; type: string; type_auto: string;
}
export interface CfdOutlet {
  centre: Vec3; normal: Vec3; area_mm2: number;
  /** where the outlet's direction meets the bed; null when it does not point down */
  aim: [number | null, number | null, number | null];
  miss_mm: number; side: 'left' | 'right' | 'centre';
}
export interface CfdReport {
  cell_mm: number; shape: Vec3; fluid_cm3: number; duct_cm3: number;
  fans: CfdFan[]; inlet_area_mm2: number[]; outlets: CfdOutlet[]; notes: string[];
  frame: number[][];
  key: string; stale?: boolean;
  solve_cells: number; solve_cell_mm: number; mesh?: string; box_corners: Vec3[]; cell_limit: number;
  cores: number; estimate_s: number; iterations: number; flows_fraction: number[];
  openfoam: boolean; refused: string | null;
  found: { duct_cm3: number; outlets: number };
  fan_types: Record<string, string>;
  seals: [Vec3, Vec3][];
}

export interface CfdOutletFlow {
  outlet: number; side: string; area_mm2: number; flow_lpm: number; share: number; mean_speed: number; backflow: number;
}
export interface CfdNozzle {
  height_mm: number; mean_speed: number; max_speed: number; mean_down: number; sector_speeds: number[]; evenness: number;
}
export interface CfdMetrics {
  inlets: { patch: string; flow_lpm: number; p_static_pa: number; p_total_pa: number; area_mm2: number }[];
  outlets: { outlets: CfdOutletFlow[]; total_m3s: number; by_side: Record<string, number>; left_right_balance: number | null };
  nozzle: CfdNozzle[];
  heater: { mean_speed: number | null; p95_speed: number | null; cells: number };
  duct: { dead_fraction: number | null; u_ref?: number; dead_centre?: Vec3 | null };
  fan_air?: CfdFanAir | null;
}
export interface CfdPlane { x0: number; y0: number; step: number; nx: number; ny: number; speed: (number | null)[][] }
export interface CfdFanResult {
  inlet: string; name: string; type: string; speed: number;
  fan_curve: [number, number][]; duct_curve: [number, number][]; solved: [number, number][];
  flow_lpm: number; pressure_pa: number; free_lpm: number; fit_error: number;
}
export interface CfdFanAir {
  to_print: number; to_print_lpm: number; entering_lpm: number; strength: number; to_heater: number | null;
  radius_mm: number; height_mm: number;
}
export interface CfdStreams {
  fraction: number; flow_lpm: number; max_speed: number;
  lines: { fan: number; points: Vec3[]; speed: number[] }[];
}
export interface CfdResults {
  fans: CfdFanResult[];
  fraction: number; extrapolated: boolean; total_flow_lpm: number;
  metrics: CfdMetrics; planes: CfdPlane[]; plane_heights: number[];
  solved: { cells: number; cell_mm: number; cores: number; turbulent: boolean; elapsed_s: number; created: number };
  points: { fraction: number; flow_lpm: number; converged: boolean; iterations: number | null; through_outlets: number | null }[];
  method: string; notes: string[]; stale?: boolean;
}

/** a coordinate axis of the CAD model */
export type Axis = 'x' | 'y' | 'z';
