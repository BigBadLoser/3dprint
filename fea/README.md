# Toolhead FEA

Upload a toolhead assembly as STEP, get its resonances. The point is to compare
design variants (stiffer mount, lighter shroud, different carriage) before printing
any of them.

It does not contain an FEA solver. It automates the setup around existing ones:
OpenCascade reads the CAD, gmsh meshes it, CalculiX solves it.

## Run it

Needs Python 3.10 to 3.12 and the CalculiX solver (`ccx`) on the PATH.

```
sudo apt install calculix-ccx libglu1-mesa      # Debian / Ubuntu
cd fea
pip install -e .
python -m tfea                                  # http://127.0.0.1:8765
```

Projects are stored in `~/.tfea` (change with `--data DIR`).

Tests: `pip install pytest && pytest tests`. They run a clamped printed bar through
the whole pipeline and compare it with beam theory.

## What it works out from the STEP file

| Thing | How |
|---|---|
| What each part is | Part and assembly names (`NEMA14`, `MGN12H`, `M3x8 SHCS`, `Hotend`, fans, PCBs, inserts). Anything unrecognised and bigger than 1 cm³ is assumed to be a printed part. Every decision is shown in the parts list and can be changed there. |
| Screws | Axis, head end and thread diameter from the screw's cylindrical faces. |
| What a screw clamps | Mesh nodes within the head radius along the screw's length are tied together, across every part the screw passes through. |
| Rail and travel direction | The rail block is the part named like `MGN12H`; the rail is the long part next to it. The short side of the rail's cross-section is the mounting normal. |
| Nozzle | Lowest point of the hotend. |
| Alternate versions of a part | Parts occupying the same space (the Stealthburner CAD ships two carriages and two extruder bodies) are detected and the later one is ignored. |

## How the model is built

- **Printed parts** are meshed with second-order tetrahedra and one material
  (default: E = 1900 MPa, 0.89 g/cm³, standing in for ABS/ASA with walls and infill).
  A part whose CAD surfaces self-intersect cannot be meshed that way and is meshed
  with 1.25 mm bricks instead. You get a note when that happens.
- **Motor and hotend** are rigid bodies with their mass and inertia, joined to the
  printed parts by their screws.
- **Fans, PCBs, inserts, gears** carry mass but no stiffness. Their mass is spread
  over the nodes they sit on.
- **The rail block** is rigid and held by springs at four points of its footprint,
  normal to and across the rail, so its pitch, yaw and roll stiffness follow from
  the block's size. Along the rail it is held by one spring: the belt.

Each run gives the natural frequencies, an animation of every mode, where the
strain energy of each mode sits (which part or joint is doing the flexing), and
the nozzle's response to shaking the rail in X and in Y. That response is the
closest thing here to an input shaper graph.

## What to trust

Compare designs; do not read absolute frequencies as predictions. Three inputs are
guesses until they are fitted to a measured resonance test:

| Assumption | Default | Mostly affects |
|---|---|---|
| Belt stiffness | 60 N/mm | the main X peak |
| Rail block stiffness | 20 000 / 15 000 N/mm | rocking of the toolhead on the rail |
| Printed modulus and density | 1900 MPa, 0.89 g/cm³ | every structural mode |

They are editable under "Model assumptions". Keep them identical between the
designs you compare; then their error largely cancels.

Known simplifications:

- A screw ties everything along its length rigidly. Real joints are softer.
- Parts that press together without a screw are not connected. A part with no
  screw at all is bonded where it touches a neighbour, and the notes say so.
- The belt is attached at the rail block, not at the real belt clamps.
- Y shaking moves the rail itself. The gantry and its belts are not modelled, so
  the Y response shows toolhead modes only.
- Damping is one number (3 %), so peak heights are indicative only.
- "Up" is assumed to be +Z in the CAD.

Results are reproducible: the same model gives the same numbers every run, and a
part that did not change between two uploads reuses its mesh. The linear solver
runs on one thread because CalculiX's multithreaded SPOOLES factorisation gave
different answers from run to run.

## Stock Stealthburner + Clockwork 2 as a baseline

`Stealthburner_CW2.5_Assembly.step` from the Voron repository, default assumptions,
about 280 000 nodes, several minutes on four cores:

| Mode | Hz | What moves |
|---|---|---|
| 1 | 51 | whole toolhead on the belt (X) |
| 2 | 97 | toolhead rocking on the rail block; nozzle moves in Y and Z |
| 4 | 195 | extruder body and motor plate bending, shroud following |
| 6, 7 | 250, 265 | nozzle swinging in X: extruder body, shroud and rail block |

Modes 3 and 5 are the extruder's tension latch moving on its own.
