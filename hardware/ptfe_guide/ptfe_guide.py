"""PTFE tube guide for 2020 extrusion, built with SolidCraft (pip install solidcraft).

Run: python ptfe_guide.py   -> ptfe_guide.sc / .step / .3mf / .png next to this file
"""
import json
import pathlib
import solidcraft as sc

OUT = pathlib.Path(__file__).resolve().parent

with sc.session() as d:
    c = d.cmd
    for name, expr in [
        ("base_l", "50 mm"), ("base_w", "20 mm"), ("base_t", "6 mm"),
        ("bolt_pitch", "32 mm"),          # two M5 into T-nuts along the slot
        ("tab_w", "14 mm"), ("tab_t", "8 mm"),
        ("tube_h", "11 mm"),              # bore axis above the base top
        ("bore_d", "4.3 mm"),             # 4 mm OD PTFE, sliding fit
    ]:
        c.parameters.add(name=name, expression=expr)

    c.solid.box(length="base_l", width="base_w", height="base_t",
                center=[0, 0, "base_t/2"], body_name="Guide", name="Base")
    c.solid.fillet(edges=[[25, 10, 3], [-25, 10, 3], [25, -10, 3], [-25, -10, 3]],
                   radius=3, name="BaseCorners")
    c.solid.box(length="tab_w", width="tab_t", height="tube_h + 9 mm",
                center=[0, 0, "base_t + (tube_h + 9 mm)/2"],
                operation="join", name="Tab")
    c.solid.fillet(edges=[[7, 0, 26], [-7, 0, 26]], radius=6, name="TabTop")
    c.solid.fillet(edges=[[7, 0, 6], [-7, 0, 6]], radius=2.5, name="TabRoot")
    c.solid.hole(position=[0, "-tab_t/2", "base_t + tube_h"], diameter="bore_d",
                 name="Bore")
    c.solid.chamfer(edges=[[0, -4, 17 + 2.15], [0, 4, 17 + 2.15]], distance=0.6,
                    name="BoreLeadIn")
    c.solid.hole(position=["bolt_pitch/2", 0, "base_t"], clearance="M5",
                 type="counterbore", head="ISO 7380-1", name="Bolt")
    c.solid.mirror(features=["Bolt"], plane="YZ", name="Bolts")
    c.appearance.assign(bodies=["Guide"], color="#e07a1f")

    print(json.dumps(d.measure(), indent=1)[:1500])
    print(json.dumps(d.body_topology(body="Guide", faces="cylinders"), indent=1))
    print(json.dumps(d.inspect_design(measure=False, sketches=False))[:3000])

    c.body.print_face(body="Guide", point=[20, 8, 0])
    print(c.body.print_faces())
    c.file.save_as(path=str(OUT / "ptfe_guide.sc"))
    c.file.export(path=str(OUT / "ptfe_guide.step"))
    c.file.export(path=str(OUT / "ptfe_guide.3mf"), lay_on_print_faces=True)
    d.screenshot(view="iso", path=str(OUT / "ptfe_guide.png"), grid=False)
    d.screenshot(view="top", path=str(OUT / "top.png"), width=480, height=320)
    d.screenshot(view="front", path=str(OUT / "front.png"), width=480, height=320)
