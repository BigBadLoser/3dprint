"""Drivetrain layout for an HGX/LGX-Lite worm extruder: envelopes only, no housing.

Motor at the back (-Y) with its shaft pointing forward; gear shafts run left-right (X),
filament runs down -Z at x = 0, y = 0.
Run: python layout.py   -> layout.sc, layout_*.png
"""
import math
import pathlib
import solidcraft as sc

OUT = pathlib.Path(__file__).resolve().parent

# Known (KHK catalogue, klipper configs, shaft spacing in Hummingbird / RHGX CAD)
M = 0.5                    # module
Z_GEAR = 37                # teeth on each drive gear
PITCH_D = M * Z_GEAR       # 18.5, also the gear centre distance
WORM_PD, WORM_OD, WORM_BORE = 11.0, 12.0, 5.0
STARTS = 2
LEAD_ANGLE = math.radians(5 + 13 / 60) if STARTS == 2 else math.radians(2 + 36 / 60)
CD = (PITCH_D + WORM_PD) / 2          # 14.75 worm to gear
MOTOR_D, MOTOR_L = 36.0, 20.2

# HGX-Lite gear, measured from the Tsunami extruder CAD: a metal hob ring pinned to a POM spur gear
HOB_D, HOB_W = 18.0, 3.6   # hobbed ring, centred on the filament (x = 0)
TEETH_W = 5.0              # POM teeth: OD 19.5, root 17.25, straight cut
TEETH_GAP = 0.2            # between hob ring and teeth
TEETH_X = -(HOB_W / 2 + TEETH_GAP + TEETH_W / 2)   # -4.5; teeth and worm on the right seen from the front, as on the Lowboi

# Placeholders until measured on the real motor
WORM_LEN = 12.0            # cut down as on the Lowboi
SHAFT_PAST_MESH = 3.0      # motor shaft tip below the mesh point
FACE_CLEAR = 0.55          # motor face above the gear teeth

ya, yb = -PITCH_D / 2, PITCH_D / 2     # driven gear at the back, idler gear at the front
zw = CD                                # worm axis runs front-back above the driven gear
t = LEAD_ANGLE
axis = [-math.sin(t), math.cos(t), 0.0]  # points forward; same sense as the Lowboi assembly (right-hand worm)


def on_axis(s):
    """Point at distance s forward along the worm axis from the mesh point."""
    return [TEETH_X + s * axis[0], ya + s * axis[1], zw]


face = (PITCH_D / 2 + M + FACE_CLEAR) / math.cos(t)   # motor mounting face, behind the gear axis
with sc.session() as d:
    c = d.cmd
    for name, y in (("Gear_driven", ya), ("Gear_idler", yb)):
        c.solid.cylinder(diameter=HOB_D, height=HOB_W, base=[-HOB_W / 2, y, 0], axis="X",
                         operation="new", body_name=name, name=name + "_hob")
        c.solid.cylinder(diameter=PITCH_D + 2 * M, height=TEETH_W, base=[TEETH_X - TEETH_W / 2, y, 0],
                         axis="X", operation="join", targets=[name], name=name + "_teeth")
        c.solid.cylinder(diameter=3, height=16, base=[TEETH_X - TEETH_W / 2 - 3.7, y, 0], axis="X",
                         operation="new", body_name=name + "_shaft", name=name + "_shaft")
    c.solid.cylinder(diameter=1.75, height=70, base=[0, 0, -30], axis="Z",
                     operation="new", body_name="Filament", name="Filament")
    c.solid.cylinder(diameter=WORM_OD, height=WORM_LEN, base=on_axis(-face + 1.3),
                     axis=axis, operation="new", body_name="Worm", name="Worm")
    c.solid.cylinder(diameter=WORM_BORE, height=face + SHAFT_PAST_MESH,
                     base=on_axis(-face), axis=axis,
                     operation="new", body_name="Motor_shaft", name="Motor_shaft")
    c.solid.cylinder(diameter=MOTOR_D, height=MOTOR_L, base=on_axis(-face - MOTOR_L), axis=axis,
                     operation="new", body_name="Motor", name="Motor")
    for body, col in (("Gear_driven", "#c9a227"), ("Gear_idler", "#c9a227"),
                      ("Gear_driven_shaft", "#9aa0a6"), ("Gear_idler_shaft", "#9aa0a6"),
                      ("Filament", "#d6336c"), ("Worm", "#4a4f57"),
                      ("Motor_shaft", "#9aa0a6"), ("Motor", "#2b2f36")):
        c.appearance.assign(bodies=[body], color=col)

    m = d.measure(summary=True)
    lo = [min(b["bbox"]["min"][i] for b in m["bodies"] if b["name"] != "Filament") for i in range(3)]
    hi = [max(b["bbox"]["max"][i] for b in m["bodies"] if b["name"] != "Filament") for i in range(3)]
    print("centre distance worm-gear %.2f, worm axis z %.2f, tilt %.2f deg" % (CD, zw, math.degrees(t)))
    print("motor face %.2f behind gear axis, shaft needed from face %.2f" % (face, face + SHAFT_PAST_MESH))
    print("envelope X %.1f..%.1f  Y %.1f..%.1f  Z %.1f..%.1f  size %s" % (
        lo[0], hi[0], lo[1], hi[1], lo[2], hi[2], [round(hi[i] - lo[i], 1) for i in range(3)]))
    print("motor face to filament: %.2f mm" % (-(ya - face) - 0.875))
    for i in c.inspect.interference()["interferences"]:
        print("overlap %s / %s: %.1f mm3" % (i["a"], i["b"], i["volume_mm3"]))
    c.file.save_as(path=str(OUT / "layout.sc"))
    for v, n in (("iso", "iso"), ("right", "side")):
        d.screenshot(view=v, path=str(OUT / f"layout_{n}.png"), grid=False, width=800, height=560)
