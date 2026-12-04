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
the whole pipeline and compare it with beam theory, and check the part
classification and the shaper suggestion.

## What it works out from the STEP file

| Thing | How |
|---|---|
| What each part is | Part and assembly names (`NEMA14`, `MGN12H`, `M3x8 SHCS`, `Rapido`, fans, PCBs, inserts), checked against size where a name is ambiguous. A printed part named after what it holds (`Hotend Mount`, `housing_rear_nema14`) stays a printed part. Anything unrecognised and bigger than 1 cm³ is assumed to be printed. Every decision is shown in the parts list and can be changed there. |
| Screws | Axis, head end and thread diameter from the screw's cylindrical faces. |
| What a screw clamps | Mesh nodes within the head radius along the screw's length are tied together, across every part the screw passes through. |
| Rail and travel direction | The rail block is the part named like `MGN12H`; the rail is the long part next to it. The short side of the rail's cross-section is the mounting normal. |
| Nozzle | Lowest point of the hotend. |
| Alternates | Design files often carry several options on top of each other (four hotend mounts, a probe carriage over the standard one). When two printed parts occupy the same space, the sub-assemblies they belong to are alternates: one is analysed, the other ignored with its screws and hardware. The one holding the rail block wins, otherwise the bigger one. "Alternates in this file" lists each choice with **Swap** and **Keep both**. |
| What is not on the toolhead | Screws and hardware that touch nothing on the toolhead (rail screws, a probe dock) are treated as frame. |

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

Under each response is the **input shaper Klipper would suggest** for it: type,
frequency and the highest acceleration that keeps smoothing in bounds. It uses
the method of Klipper's `SHAPER_CALIBRATE`, so it is one number per axis to
compare designs by. You can overlay a measured resonance CSV from Klipper
(`TEST_RESONANCES`) on either chart; it is scaled to the model's peak, and gets
its own shaper suggestion next to the model's.

## What to trust

Compare designs; do not read absolute frequencies as predictions. Four inputs are
guesses until they are fitted to a measured resonance test:

| Assumption | Default | Mostly affects |
|---|---|---|
| Belt stiffness | 60 N/mm | the main X peak |
| Rail block stiffness | 20 000 / 15 000 N/mm | rocking of the toolhead on the rail |
| Printed modulus and density | 1900 MPa, 0.89 g/cm³ | every structural mode |
| Screw grip spread | 0° | modes where parts flex against each other |

Screw grip spread is how much of the mating faces around a screw its preload
holds together. At 0° a screw ties only what is under its head. At 30° (the
pressure cone of an ideal machined joint) the faces are tied over a zone that
widens along the screw. It matters a lot for designs built as a stack on long
screws: the Stealthburner's first flexing mode moves from 195 Hz at 0° to about
305 Hz at 30°, while Xol's main modes move by 3 to 7 %. Printed parts on heat-set
inserts sit near the soft end, so 0° is the default. Running a design at both
ends shows how much its result depends on joint quality.

They are editable under "Model assumptions". Keep them identical between the
designs you compare; then their error largely cancels.

Known simplifications:

- A screw ties what it clamps rigidly, and nothing else touches. Real joints are
  softer under the screw and stiffer around it.
- Parts that press together without a screw are not connected. A part with no
  screw at all is bonded where it touches a neighbour, and the notes say so.
- The belt is attached at the rail block, not at the real belt clamps.
- Y shaking moves the rail itself. The gantry and its belts are not modelled, so
  the Y response shows toolhead modes only. On a real printer the main Y peak is
  usually the gantry on its belts, so the Y shaper suggestion here is far too
  optimistic in absolute terms; use it to compare, not to configure.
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
| 2 | 96 | toolhead rocking on the rail block; nozzle moves in Y and Z |
| 4 | 195 | extruder body and motor plate bending, shroud following |
| 6, 7 | 250, 265 | nozzle swinging in X: extruder body, shroud and rail block |

Modes 3 and 5 are the extruder's tension latch moving on its own.

## Xol (Sherpa Mini, Rapido) against it

`Xol Toolhead Assembly Guide 20240615.step` from the Xol repository. The file
holds a probe carriage, a CPAP variant and four hotend mounts on top of each
other; the alternates detection picks the standard carriage and the Rapido mount
without help. Same default assumptions, about 140 000 nodes.

| | Stealthburner + CW2 | Xol + Sherpa Mini |
|---|---|---|
| Moving mass | 561 g | 422 g |
| Centre of mass from the rail block | 35 mm | 25 mm |
| Whole toolhead on the belt (X) | 51 Hz | 59 Hz |
| Toolhead rocking on the rail block (Y, Z) | 96 Hz | 119 Hz |
| First mode with the extruder and motor flexing | 195 Hz | 178 Hz |
| Suggested shaper, X | ZV 51 Hz, 10 800 mm/s² | EI 61 Hz, 8 000 mm/s² |

Xol is a quarter lighter and carries its mass closer to the rail, which is what
moves the two lowest modes up. What the model holds against it is the extruder:
a 120 g motor on the small Sherpa Mini housing swings at 178 and 200 Hz and takes
the nozzle with it, where the Clockwork's modes near 195 to 265 Hz barely move
the nozzle. That peak is why the suggested X shaper comes out more cautious for
Xol. Treat it as a pointer to look at, not a verdict: the height of a peak depends
on damping, which is a guess here, and both models leave out the gantry, which is
where a heavy toolhead with a long lever does most of its damage on a real
printer.

Xol also has a toolboard mount that flaps on its own at 71, 121 and 174 Hz
without moving the nozzle.

