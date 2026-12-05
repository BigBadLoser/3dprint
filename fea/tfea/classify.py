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

# Filament printed solid: (E [MPa], density [g/cm^3]) from manufacturers' data
# sheets (ISO 527 on printed bars; between the flat and upright values where a
# sheet gives both, e.g. ASA 2450 / 2120 MPa).
FILAMENTS: dict[str, tuple[float, float]] = {
    "ASA": (2200.0, 1.07),
    "ABS": (2200.0, 1.04),
    "PETG": (2000.0, 1.27),
    "PLA": (3300.0, 1.24),
    "PC": (2300.0, 1.20),
}
# A part printed with 4 walls and 40 % infill holds about this fraction of the
# plastic its CAD volume would. Modulus and density of the meshed solid are
# scaled by it.
PRINT_FILL = 0.8

# name -> (E [MPa], nu, density [g/cm^3])
MATERIALS: dict[str, tuple[float, float, float]] = {
    "printed": (FILAMENTS["ASA"][0] * PRINT_FILL, 0.35, FILAMENTS["ASA"][1] * PRINT_FILL),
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
    pattern: str                   # regex, tried on the part name and on each assembly name above it
    role: str
    kind: str
    density: float | None = None
    material: str | None = None
    group: bool = False            # parts under the same matching assembly form one body
    group_mass_g: float | None = None
    scope: str = "path"            # "leaf": part name only; "near": part or its parent; "path": any level
    exclude: str | None = None     # a name containing this is not a match (e.g. a hotend *mount*)
    max_volume: float | None = None  # mm^3; bigger parts are not this kind of thing
    shape: str | None = None       # geometric sanity check: "block" or "long"
    _re: re.Pattern = field(init=False, repr=False)
    _ex: re.Pattern | None = field(init=False, repr=False)

    def __post_init__(self):
        self._re = re.compile(self.pattern)
        self._ex = re.compile(self.exclude) if self.exclude else None

    def hit(self, name: str) -> bool:
        name = name.lower()
        return bool(self._re.search(name)) and not (self._ex and self._ex.search(name))


_NOT_THE_THING = r"mount|duct|adapter|bracket|cover|shroud|cowl|plate|housing|spacer|holder|toolhead|guide"

# First match wins. Patterns see names lower-cased.
RULES: list[Rule] = [
    Rule(r"\bmgn\s*\d+\s*[hc]\b|linear[ _-]?(block|carriage)|rail[ _-]?block", "carriage", "rail block",
         density=6.0, group=True, scope="near", shape="block", exclude=r"hardware|\band\b|assembly"),
    Rule(r"\bmgn\s*\d+|linear[ _-]?rail|\brail\b", "ground", "linear rail", scope="near", shape="long"),
    Rule(r"hfs\w*\d|[23]0[24]0|extrusion|\bprofile\b|\bbelt\b", "ground", "frame", scope="near", shape="long"),
    Rule(r"thumb ?screw|set ?screw|grub|din ?91[3-6]|iso ?402[6-9]|\bpin\b|dowel", "mass", "hardware",
         density=7.85, scope="leaf", max_volume=4000),
    Rule(r"\bm\d+(\.\d+)?\s*x\s*\d+|shcs|bhcs|fhcs|\bscrews?\b|\bbolts?\b|din ?912|iso ?4762|iso ?7380|iso ?10642",
         "fastener", "screw", density=8.0, scope="leaf", max_volume=6000),   # A2 stainless
    # McMaster-Carr part numbers of machine screws (91292A115 is an M3 x 16 socket head, and so on)
    Rule(r"^9(0128|0991|1290|1292|1294|1239|1306|2095|2125|2010|2855|3395)a\d{3,4}$", "fastener", "screw",
         density=8.0, scope="leaf", max_volume=6000),
    Rule(r"insert|heat ?set", "mass", "heat-set insert", density=8.5, scope="leaf", max_volume=500),
    Rule(r"\bnut\b|hexnut|washer|magnet|bearing|stift|spring|\bdin\b|\biso\b|shaft|gear|collet|grab ring|plunger",
         "mass", "hardware", density=7.85, scope="leaf", max_volume=4000),
    Rule(r"ptfe|bowden|\btube\b|diffuser|\bclip\b|cable|wire", "mass", "plastic", density=1.2, scope="leaf",
         max_volume=4000),
    Rule(r"nema ?\d+|stepper|\bmotor\b", "rigid", "motor", density=6.6, group=True, scope="leaf",
         exclude=_NOT_THE_THING),
    Rule(r"hot ?end|heat ?sink|heater ?block|hot ?block|heat ?break|nozzle|\brevo\b|rapido|dragon|mosquito|volcano"
         r"|\bv6\b|chube|goliath|bambu ?hotend|\btz\b", "rigid", "hotend", density=3.6, group=True,
         # printed printheads and shrouds are named after the hotend they take or the nozzle they show
         exclude=_NOT_THE_THING + r"|\bfan\b|pap\b|assembly\s*-|print ?head|\bth\b|\bface\b|\bcam\b|front|rear"),
    # a bed probe is electronics in a shell: its weight rides on whatever it is screwed to
    Rule(r"beacon|cartographer|eddy|klicky|euclid", "mass", "probe", density=1.3, scope="path",
         exclude=_NOT_THE_THING + r"|carriage"),
    Rule(r"5015", "mass", "fan", group=True, group_mass_g=27.0, scope="near"),
    Rule(r"4010|3010|2510|4020|axial fan|blower|\bfan\b", "mass", "fan", group=True, group_mass_g=12.0,
         scope="near", exclude=r"mount|duct|shroud"),
    Rule(r"pcb|kicad|toolboard|tool ?board|jst|adxl|asxl|sensor|\bleds?\b|connector|pinsocket|pinheader"
         r"|\bebb\b|ebb\d|sht-?\d|\bsmd\b|capacitor|resistor",
         "mass", "electronics", density=2.0, exclude=r"mount|bracket|cover|faceplate|carriage"),
]

FAN_MAX_DENSITY = 2.3       # g/cm^3 of CAD volume
MESH_MIN_VOLUME = 1000.0   # mm^3; smaller unknown parts are carried as mass only
GROUND_LENGTH = 200.0      # mm; anything longer than this is assumed to be frame


def _shape_ok(part: Part, shape: str | None) -> bool:
    if shape is None:
        return True
    a, b, c = sorted(part.bbox[1] - part.bbox[0])
    if shape == "block":      # fits inside the envelope of a miniature guide block (up to MGN15H)
        return a <= 17 and b <= 36 and c <= 75
    if shape == "long":       # a rail, an extrusion, a belt
        return c >= 100 and c >= 4 * b
    return True


def _match(part: Part, rule: Rule) -> str | None:
    """Group key if the rule applies to the part, else None."""
    if rule.max_volume is not None and part.volume > rule.max_volume:
        return None
    if not _shape_ok(part, rule.shape):
        return None
    own = f"{part.full_name}#{part.id}"
    if rule.hit(part.name):
        return own
    if rule.scope == "leaf":
        return None
    # never the root: it names the whole design ("... Toolhead Assembly")
    levels = range(len(part.path) - 1, 0, -1)
    if rule.scope == "near":
        levels = list(levels)[:1]
    hits = [d for d in levels if rule.hit(part.path[d])]
    if not hits:
        return None
    return "/".join(part.path[: min(hits) + 1])


def classify(part: Part) -> Role:
    extent = part.bbox[1] - part.bbox[0]
    for rule in RULES:
        key = _match(part, rule)
        if key is None:
            continue
        role = Role(rule.role, rule.material, rule.density, kind=rule.kind,
                    reason=f"name matches {rule.kind}", group_mass_g=rule.group_mass_g)
        if rule.group:
            role.group = key
        if rule.group_mass_g and key.endswith(f"#{part.id}"):
            # a lone part, not a fan assembly: CAD often splits one fan into housing
            # and rotor, and each piece must not get the whole catalogue mass
            role.group_mass_g = min(rule.group_mass_g, FAN_MAX_DENSITY * part.volume / 1000.0)
        return role
    if extent.max() > GROUND_LENGTH:
        return Role("ground", kind="frame", reason=f"{extent.max():.0f} mm long: assumed frame")
    if part.volume >= MESH_MIN_VOLUME:
        return Role("mesh", material="printed", kind="printed part",
                    reason="unrecognised solid part: assumed printed")
    return Role("mass", density=1.05, kind="small part", reason="small unrecognised part: mass only")


def materials_for(params: dict) -> dict[str, tuple[float, float, float]]:
    """Material table with the chosen filament and any overrides applied."""
    mats = dict(MATERIALS)
    E, rho = FILAMENTS.get(str(params.get("printed_material") or "ASA").upper(), FILAMENTS["ASA"])
    fill = float(params.get("printed_fill") or PRINT_FILL)
    mats["printed"] = (float(params.get("printed_E") or E * fill), mats["printed"][1],
                       float(params.get("printed_density") or rho * fill))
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
