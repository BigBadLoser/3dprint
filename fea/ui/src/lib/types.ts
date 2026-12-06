// Shapes of the JSON served by tfea/server.py. Fields marked optional may be
// missing in projects analysed by older versions.
export type Vec3 = [number, number, number];
export type Role = 'mesh' | 'rigid' | 'mass' | 'fastener' | 'carriage' | 'ground' | 'ignore';

export interface Status {
  job?: 'ingest' | 'refresh' | 'run' | 'fit';
  state: 'idle' | 'running' | 'done' | 'error';
  message: string;
  error?: string | null;
  elapsed_s?: number;
  log?: string[];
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
