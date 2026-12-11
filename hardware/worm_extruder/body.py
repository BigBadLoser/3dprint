"""Main body, first pass, for an HGX-Lite worm extruder (Lowboi-style drivetrain, Sherpa Mini foot).

Axes: x right-to-left seen from the front (teeth and worm at -x), y forward, z up.
Filament runs down the z axis at x = 0, y = 0. Mounting face is z = 0.
Run: python body.py   -> body.sc, body.step, body.3mf, body_*.png
"""
import math
import pathlib
import solidcraft as sc

OUT = pathlib.Path(__file__).resolve().parent

# --- drivetrain (sources: KHK catalogue, Tsunami CAD for the gear, Lowboi assembly for the motor)
M, Z_GEAR = 0.5, 37
GEAR_OD = M * (Z_GEAR + 2)             # 19.5
WORM_PD, WORM_OD = 11.0, 12.0
CD = (M * Z_GEAR + WORM_PD) / 2        # 14.75
T = math.radians(5 + 13 / 60)          # 2-start lead angle
R_EFF = 53.494 / math.pi / 2           # hob effective radius from rotation_distance
GEAR_Y = R_EFF + 0.875                 # gear axis to filament centre, 9.39
HOB_X0, HOB_X1 = -1.8, 1.8             # hob ring
TEETH_X0, TEETH_X1 = -7.0, -2.0        # POM teeth
TEETH_X = -4.5
SHAFT_X0, SHAFT_X1 = -10.7, 5.3        # 3 x 16 shaft
MOTOR_R, MOTOR_L = 18.0, 19.8
MOTOR_BOSS_R, MOTOR_BOSS_H = 8.0, 1.7  # front bearing boss
MOTOR_SHAFT = 14.4                     # from mounting face
MOTOR_HOLE_R = 33.9 / 2                # two M3 tapped holes, opposite each other
WORM_START, WORM_LEN = 3.5, 12.0       # from the motor face

# --- body
ZG = 12.5                              # gear axis above the mounting face
FACE_S = -11.0                         # motor face, along the worm axis from the mesh point
FLANGE_T = 4.5
SLOT_X0, SLOT_X1 = -7.7, 2.1           # gear slot between the walls
BLOCK_X0, BLOCK_X1 = -13.5, 8.5
BLOCK_Y0, BLOCK_Y1 = -18.0, 4.0
H = ZG + CD + 6.75 + 2.0               # 36.0
POCKET_R, IDLER_POCKET_R = 10.4, 10.6
WORM_CAV_R, WORM_CAV_END = 6.75, 5.0
FOOT_X, FOOT_Y, FOOT_T, FOOT_HOLE_X = 25.5, 6.0, 4.0, 21.8
PIVOT_Y, PIVOT_Z = 21.0, 4.0
TENSION_X, TENSION_Z = -5.6, ZG + 16.0

axis = [-math.sin(T), math.cos(T), 0.0]
perp = [math.cos(T), math.sin(T), 0.0]


def on_axis(s, u=0.0):
    return [TEETH_X + s * axis[0] + u * perp[0], -GEAR_Y + s * axis[1] + u * perp[1], ZG + CD]


with sc.session() as d:
    c = d.cmd

    def box(x0, x1, y0, y1, z0, z1, **kw):
        c.solid.box(length=x1 - x0, width=y1 - y0, height=z1 - z0,
                    center=[(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2], **kw)

    def cut_cyl(name, r, h, base, ax):
        c.solid.cylinder(radius=r, height=h, base=base, axis=ax, operation="cut",
                         targets=["Body"], name=name)

    # solid
    box(BLOCK_X0, BLOCK_X1, BLOCK_Y0, BLOCK_Y1, 0, H, body_name="Body", name="Block")
    box(-FOOT_X, FOOT_X, -FOOT_Y, FOOT_Y, 0, FOOT_T, operation="join", targets=["Body"], name="Foot")
    c.solid.cylinder(radius=19, height=FLANGE_T, base=on_axis(FACE_S), axis=axis,
                     operation="join", targets=["Body"], name="MotorFlange")
    box(BLOCK_X0, -10.9, BLOCK_Y1, 25, 0, 8, operation="join", targets=["Body"], name="RailL")
    box(5.5, BLOCK_X1, BLOCK_Y1, 25, 0, 8, operation="join", targets=["Body"], name="RailR")

    # gear slot, open to the back under the motor so the driven gear can go in
    box(SLOT_X0, SLOT_X1, -45, -GEAR_Y, ZG - POCKET_R, ZG + POCKET_R,
        operation="cut", targets=["Body"], name="GearSlot")
    cut_cyl("GearPocket", POCKET_R, SLOT_X1 - SLOT_X0, [SLOT_X0, -GEAR_Y, ZG], "X")
    cut_cyl("IdlerPocket", IDLER_POCKET_R, SLOT_X1 - SLOT_X0, [SLOT_X0, GEAR_Y, ZG], "X")
    # worm
    cut_cyl("WormCavity", WORM_CAV_R, WORM_CAV_END - FACE_S, on_axis(FACE_S), axis)
    cut_cyl("MotorBossBore", MOTOR_BOSS_R + 0.4, FLANGE_T, on_axis(FACE_S), axis)
    for i, u in enumerate((-MOTOR_HOLE_R, MOTOR_HOLE_R)):
        cut_cyl(f"MotorScrew{i+1}", 1.7, FLANGE_T, on_axis(FACE_S, u), axis)
    # shafts and pins
    cut_cyl("GearShaft", 1.55, BLOCK_X1 + 11.0, [-11.0, -GEAR_Y, ZG], "X")
    cut_cyl("PivotPin", 1.55, BLOCK_X1 - BLOCK_X0, [BLOCK_X0, PIVOT_Y, PIVOT_Z], "X")
    # filament path
    cut_cyl("FilamentBore", 1.0, H, [0, 0, 0], "Z")
    cut_cyl("InletPTFE", 2.1, 8, [0, 0, H - 8], "Z")
    cut_cyl("OutletPTFE", 2.1, 5, [0, 0, 0], "Z")
    # tension screw insert, foot screws
    cut_cyl("TensionInsert", 2.0, 5, [TENSION_X, BLOCK_Y1 - 5, TENSION_Z], "Y")
    for i, x in enumerate((-FOOT_HOLE_X, FOOT_HOLE_X)):
        cut_cyl(f"FootScrew{i+1}", 1.7, FOOT_T, [x, 0, 0], "Z")
    c.appearance.assign(bodies=["Body"], color="#e07a1f")

    body = [b for b in d.measure()["bodies"] if b["name"] == "Body"][0]
    print("Body bbox", [round(v, 1) for v in body["bbox"]["min"]], [round(v, 1) for v in body["bbox"]["max"]],
          "closed", body["closed"], "mass_g %.1f" % body["mass_g"])
    bad = [(f["name"], f["error"] or f["warning"]) for f in d.inspect_design(measure=False, sketches=False)["timeline"]
           if f["error"] or f["warning"]]
    print("feature problems:", bad)

    c.file.export(path=str(OUT / "body.step"), bodies=["Body"])
    c.file.export(path=str(OUT / "body.3mf"), bodies=["Body"])

    # mock-ups of the bought parts
    def part(name, r, h, base, ax, col):
        c.solid.cylinder(radius=r, height=h, base=base, axis=ax, operation="new", body_name=name, name=name)
        c.appearance.assign(bodies=[name], color=col)

    for n, y in (("GearDriven", -GEAR_Y), ("GearIdler", GEAR_Y)):
        part(n, 9.0, HOB_X1 - HOB_X0, [HOB_X0, y, ZG], "X", "#c9a227")
        c.solid.cylinder(radius=GEAR_OD / 2, height=TEETH_X1 - TEETH_X0, base=[TEETH_X0, y, ZG], axis="X",
                         operation="join", targets=[n], name=n + "Teeth")
        c.solid.cylinder(radius=3.75, height=HOB_X0 - TEETH_X1, base=[TEETH_X1, y, ZG], axis="X",
                         operation="join", targets=[n], name=n + "Hub")
        part(n + "Shaft", 1.5, SHAFT_X1 - SHAFT_X0, [SHAFT_X0, y, ZG], "X", "#9aa0a6")
    part("Filament", 0.875, H + 20, [0, 0, -10], "Z", "#d6336c")
    part("Worm", WORM_OD / 2, WORM_LEN, on_axis(FACE_S + WORM_START), axis, "#4a4f57")
    part("MotorShaft", 2.5, MOTOR_SHAFT, on_axis(FACE_S), axis, "#9aa0a6")
    part("Motor", MOTOR_R, MOTOR_L, on_axis(FACE_S - MOTOR_L), axis, "#2b2f36")
    part("MotorBoss", MOTOR_BOSS_R, MOTOR_BOSS_H, on_axis(FACE_S), axis, "#2b2f36")

    expected = {("GearDriven", "GearIdler"), ("GearDriven", "Worm"), ("GearDriven", "Filament"),
                ("GearIdler", "Filament"), ("GearDriven", "GearDrivenShaft"), ("GearIdler", "GearIdlerShaft"),
                ("Worm", "MotorShaft"), ("MotorBoss", "MotorShaft")}
    for i in c.inspect.interference()["interferences"]:
        pair = (i["a"], i["b"])
        if pair in expected or pair[::-1] in expected:
            continue
        print("OVERLAP %s / %s: %.2f mm3 at %s" % (i["a"], i["b"], i["volume_mm3"], [round(v, 1) for v in i["center"]]))
    c.file.save_as(path=str(OUT / "body.sc"))
    d.screenshot(view="iso", path=str(OUT / "body_iso.png"), grid=False, width=900, height=640)
