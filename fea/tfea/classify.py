"""Decide what each CAD part is for the structural model.

Roles
-----
mesh      structural solid, meshed with its material (printed parts, machined plates)
rigid     stiff purchased component: rigid body with correct mass and inertia
          (motor, hotend). Parts sharing a `group` move as one body.
mass      non-structural mass smeared onto whatever it touches (fans, PCBs, inserts)
fastener  screw: clamps the parts along its axis together
carriage  linear rail block: rigid, held to ground by the bearing springs
ground    rail / frame: not modelled, defines the rail axis
ignore    left out entirely
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

import numpy as np

from .cad import Part

# name -> (E [MPa], nu, density [g/cm^3])
MATERIALS: dict[str, tuple[float, float, float]] = {
    # Printed ABS/ASA at ~4 walls / 40% infill: solid mesh with knocked-down
    # modulus and density. These two numbers are the main calibration knobs.
    "printed": (1900.0, 0.35, 0.89),
    "abs_solid": (2200.0, 0.35, 1.05),
    "aluminum": (69000.0, 0.33, 2.70),
    "steel": (200000.0, 0.29, 7.85),
    "brass": (100000.0, 0.34, 8.50),
    "copper": (117000.0, 0.34, 8.90),
}


@dataclass
class Role:
    role: str
    material: str | None = None    # for mesh
    density: float | None = None   # g/cm^3 for rigid / mass / fastener
    group: str | None = None       # rigid parts with equal group form one body
    kind: str = ""                 # human label: "motor", "hotend", "fan", ...
    reason: str = ""               # why this role was chosen (shown in the UI)
    group_mass_g: float | None = None  # known total mass of the whole group

    def to_json(self):
        return asdict(self)


@dataclass
class Rule:
    pattern: str                   # regex searched in the lowercase full path
    role: str
    kind: str
    density: float | None = None
    material: str | None = None
    group: bool = False            # group by the ancestor assembly that matched
    group_mass_g: float | None = None
    leaf_only: bool = False        # match against the part's own name only
    max_volume: float | None = None  # mm^3; bigger parts are not this kind of thing
    _re: re.Pattern = field(init=False, repr=False)

    def __post_init__(self):
        self._re = re.compile(self.pattern)


# First match wins. Patterns see names lower-cased.
RULES: list[Rule] = [
    Rule(r"\bmgn\s*\d+\s*[hc]\b|linear[ _-]?(block|carriage)|rail[ _-]?block", "carriage", "rail block",
         density=6.0, group=True),
    Rule(r"\bmgn\s*\d+|linear[ _-]?rail|\brail\b", "ground", "linear rail"),
    Rule(r"hfs\w*\d|[23]0[24]0|extrusion|\bprofile\b", "ground", "frame extrusion"),
    Rule(r"thumb ?screw|set ?screw|grub|din ?91[3-6]|iso ?402[6-9]", "mass", "hardware", density=7.85, leaf_only=True),
    Rule(r"\bm\d+(\.\d+)?\s*x\s*\d+|shcs|bhcs|fhcs|\bscrew\b|\bbolt\b|din ?912|iso ?4762|iso ?7380|iso ?10642",
         "fastener", "screw", density=7.85, leaf_only=True),
    Rule(r"insert|heat ?set", "mass", "heat-set insert", density=8.5, leaf_only=True, max_volume=500),
    Rule(r"\bnut\b|washer|magnet|bearing|\bpin\b|stift|spring|\bdin\b|\biso\b|shaft|gear|collet|grab ring|plunger",
         "mass", "hardware", density=7.85, leaf_only=True, max_volume=4000),
    Rule(r"ptfe|bowden|\btube\b|diffuser|\bclip\b", "mass", "plastic", density=1.2, leaf_only=True, max_volume=4000),
    Rule(r"nema ?\d+|stepper|\bmotor\b(?!.*plate)", "rigid", "motor", density=6.6, group=True, leaf_only=True),
    Rule(r"hot ?end|heat ?sink|heater ?block|nozzle|\brevo\b|rapido|dragon|mosquito|\bv6\b|bambu ?hotend|\btz\b",
         "rigid", "hotend", density=3.6, group=True),
    Rule(r"5015|blower", "mass", "fan", group=True, group_mass_g=27.0),
    Rule(r"4010|3010|2510|4020|axial fan|\bfan\b", "mass", "fan", group=True, group_mass_g=12.0),
    Rule(r"pcb|kicad|toolboard|tool ?board|jst|adxl|asxl|sensor|\bled\b|leds|connector|pinsocket|pinheader",
         "mass", "electronics", density=2.0),
]

MESH_MIN_VOLUME = 1000.0   # mm^3; smaller unknown parts are carried as mass only
GROUND_LENGTH = 200.0      # mm; anything longer than this is assumed to be frame


def _group_key(part: Part, rule: Rule) -> str:
    """Name of the outermost ancestor assembly matching the rule, else the part itself."""
    for depth, name in enumerate(part.path):
        if rule._re.search(name.lower()):
            return "/".join(part.path[: depth + 1])
    return f"{part.full_name}#{part.id}"


def classify(part: Part) -> Role:
    leaf = part.name.lower()
    full = part.full_name.lower()
    extent = part.bbox[1] - part.bbox[0]
    for rule in RULES:
        if rule.max_volume is not None and part.volume > rule.max_volume:
            continue
        if rule._re.search(leaf if rule.leaf_only else full):
            role = Role(rule.role, rule.material, rule.density, kind=rule.kind,
                        reason=f"name matches {rule.kind}", group_mass_g=rule.group_mass_g)
            if rule.group:
                role.group = _group_key(part, rule)
            if rule.role == "ground" and extent.max() < 60:
                continue   # a short thing called "rail"-something is not the rail
            return role
    if extent.max() > GROUND_LENGTH:
        return Role("ground", kind="frame", reason=f"{extent.max():.0f} mm long: assumed frame")
    if part.volume >= MESH_MIN_VOLUME:
        return Role("mesh", material="printed", kind="printed part",
                    reason="unrecognised solid part: assumed printed")
    return Role("mass", density=1.05, kind="small part", reason="small unrecognised part: mass only")


def materials_for(params: dict) -> dict[str, tuple[float, float, float]]:
    """Material table with the user's printed-part overrides applied."""
    mats = dict(MATERIALS)
    E, nu, rho = mats["printed"]
    mats["printed"] = (float(params.get("printed_E") or E), nu, float(params.get("printed_density") or rho))
    return mats


def part_mass_g(part: Part, role: Role, group_volume: float | None = None,
                materials: dict | None = None) -> float:
    """Mass in grams. `group_volume` is the total volume of the role's group (mm^3)."""
    if role.role in ("ground", "ignore"):
        return 0.0
    if role.group_mass_g is not None and group_volume:
        return role.group_mass_g * part.volume / group_volume
    if role.role == "mesh":
        return (materials or MATERIALS)[role.material][2] * part.volume / 1000.0
    return (role.density or 1.0) * part.volume / 1000.0
