# Toolhead FEA

Upload a toolhead assembly as STEP, get its resonances. The point is to compare
design variants (stiffer mount, lighter shroud, different carriage) before printing
any of them.

It does not contain an FEA solver. It automates the setup around existing ones:
OpenCascade reads the CAD, gmsh meshes it (with MeshFix repairing bad surfaces), CalculiX solves it.

## Run it

Needs Python 3.10 to 3.12 and the CalculiX solver (`ccx`) on the PATH.

```
sudo apt install calculix-ccx python3-venv \
    libxft2 libxcursor1 libxinerama1 libxrender1 libxfixes3 libglu1-mesa libgl1 libgomp1   # Debian / Ubuntu
cd fea
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m tfea                        # http://127.0.0.1:8765
```

The X11 and GL libraries are for gmsh, which links against them even with no window.
The virtual environment is needed where the system Python refuses `pip install`
(Debian 12, Ubuntu 23.04 and later).

Projects are stored in `~/.tfea` (change with `--data DIR`).

The web UI is Svelte with shadcn-svelte, in `ui/`. Its built bundle is committed
in `tfea/web/`, so running the tool needs no Node. To change the UI:
`cd ui && npm install && npm run dev` (proxies `/api` to port 8770; set
`TFEA_PORT` for another), then `npm run build` to refresh `tfea/web/`.

Tests: `pip install pytest && pytest tests`. They run a clamped printed bar through
the whole pipeline and compare it with beam theory, and check the part
classification and the shaper suggestion.

## What it works out from the STEP file

| Thing | How |
|---|---|
| What each part is | Part and assembly names (`NEMA14`, `MGN12H`, `M3x8 SHCS`, `Rapido`, fans, PCBs, inserts), checked against size where a name is ambiguous. A printed part named after what it holds (`Hotend Mount`, `housing_rear_nema14`) stays a printed part. Anything unrecognised and bigger than 1 cm³ is assumed to be printed. Every decision is shown in the parts list and can be changed there. |
| Screws | Axis, head end and thread diameter from the screw's cylindrical faces. |
| What a screw clamps | In each part the screw passes through, the mesh nodes within the head radius along the screw's length. Each such patch moves as one piece; springs join the patches of neighbouring parts (see "Screw joints"). |
| Rail and travel direction | The rail block is the part named like `MGN12H`; the rail is the long part next to it. The short side of the rail's cross-section is the mounting normal. |
| Nozzle | Lowest point of the hotend. |
| Alternates | Design files often carry several options on top of each other (four hotend mounts, a probe carriage over the standard one). When two printed parts occupy the same space, the sub-assemblies they belong to are alternates: one is analysed, the other ignored with its screws and hardware. The one holding the rail block wins, otherwise the bigger one. "Alternates in this file" lists each choice with **Swap** and **Keep both**. |
| X beam | The long bar the rail is bolted to. Its cross-section is cut from the CAD, with the rail, and turned into bending and torsion stiffness. If the file has no beam, a 2020 extrusion with an MGN12 rail is assumed. |
| Accelerometer | The toolhead board (`Toolboard`, `EBB36`, `SHT36`, `Nitehawk`...), or an accelerometer chip on it if the CAD has one. Can be set by hand. |
| What is not on the toolhead | Screws and hardware that touch nothing on the toolhead (rail screws, a probe dock) are treated as frame. |

## How the model is built

- **Printed parts** are meshed with second-order tetrahedra and one material.
  CAD files often carry defects the mesher refuses: sliver faces a fraction of a
  micron wide, or surfaces that pass through each other. For such a part the
  surface alone is meshed, repaired (folded triangles removed, then MeshFix for
  self-intersections) and filled with tetrahedra. Only if that also fails is the
  part meshed with 1.25 mm bricks, which lose walls thinner than a brick; you
  get a note when that happens.
- **Motor and hotend** are rigid bodies with their mass and inertia, joined to the
  printed parts by their screws.
- **Screw joints** give a little. Where a screw presses two parts together, the
  joint is as stiff as those parts glued over the pressed area, plus the screw
  itself in tension. See "Screw joints" below.
- **Fans, PCBs, inserts, gears** carry mass but no stiffness. Their mass is spread
  over the nodes they sit on.
- **The rail block** is rigid and held to the X beam by springs at four points of
  its footprint, normal to and across the rail, so its pitch and yaw stiffness
  follow from the block's length, and its roll stiffness from ball rows a rail
  width apart (or from the roll stiffness you give). Along the rail it is held
  by the belts.
- **The X beam** is not meshed. Beam theory gives what the rail block feels at
  mid-span: bending both ways, the tilt that goes with it, and twist. The beam's
  ends cannot move vertically, and each is held against twisting by a spring
  that stands for the XY joint on its Y rail. In the gantry's travel direction the
  beam, the rail and the rest of the gantry's mass ride on the Y belts.

Each run gives the natural frequencies, an animation of every mode, where the
strain energy of each mode sits (which part, joint, belt or the beam is doing the
flexing), and the nozzle's response to a commanded move in X and in Y. That
response is the model's version of an input shaper graph.

The response is given at two places: the nozzle, which is what matters for the
print, and the accelerometer, which is what a resonance test measures. Most
toolheads are measured with the accelerometer on the toolhead board, and the two
can differ: on Xol the board's mount flaps at 70 and 117 Hz, which puts peaks of
8 and 5 times the commanded motion in the accelerometer's response that the
nozzle hardly sees. Compare a measured graph with the accelerometer response;
judge a design by the nozzle response. At the accelerometer all three axes are
summed, as Klipper does.

Under each response is the **input shaper Klipper would suggest** for it: type,
frequency and the highest acceleration that keeps smoothing in bounds. It uses
the method of Klipper's `SHAPER_CALIBRATE`, so it is one number per axis to
compare designs by. Klipper's test shakes harder the higher the frequency and
then divides the measured power by frequency; the suggestion weighs the model's
response the same way, so the two are comparable.

You can overlay a measured resonance CSV from Klipper on either chart
(`resonances_*.csv` from `TEST_RESONANCES`, or `calibration_data_*.csv` from
`SHAPER_CALIBRATE`). It is converted to motion per commanded motion, scaled to
the model's peak (a measurement has no absolute scale), and gets its own shaper
suggestion next to the model's.

### Changing assumptions takes seconds

The slow part of an analysis (meshing and the finite-element solve) is done with
the rail block clamped. Belts, rail bearing and gantry all act on the rail
block, which is rigid, so they are added afterwards to a small model: the rail
block's six freedoms plus the clamped modes. That is exact, not an
approximation, and re-solving it takes milliseconds. So after the first run,
changing belt stiffness or width, rail stiffness, the gantry, damping or the
accelerometer position updates the results in a few seconds (most of that is
reading the geometry back in). The printed parts' modulus is updated the same
way, scaling each clamped mode by how much of its flexing is in printed parts.
Screw joint stiffness is fast too: alongside the modes, the analysis solves a
few static shapes of the toolhead giving at its joints (one per low mode, run
side by side on spare cores), which lets joints be softened or stiffened
afterwards; a change of four times agrees with a full re-analysis within 1 %.
Changing parts, roles, mesh size, screw grip spread or print density needs a new
analysis; the status line says when results are behind.

### Fitting the model to your printer

With a measured CSV loaded for one or both axes, **Fit** adjusts what the CAD
cannot know until the response at the accelerometer follows the measurement
between 10 and 200 Hz:

- belt stiffness along the rail, and in the gantry's travel direction
- damping
- stiffness of the printed parts
- stiffness of the screw joints (one multiplier for all of them)
- rail block stiffness
- how firmly the beam ends and the rail block resist the toolhead nodding about the
  X beam (one multiplier for both)

It compares the curves on a log scale with the overall level left free, starts
from a spread of stiffness guesses so it does not settle on the wrong peak, and
pulls weakly towards the starting values. Anything the measurement does not
depend on is left alone and listed (the rail block usually: it is far stiffer
than everything around it). You see old and new values and how far apart the
curves were before and after, and choose: use them for this project, or save
them as the **printer profile**, which every project uses wherever its own
value is left empty. That is how a fit on the toolhead you have carries over to
the design you are thinking of printing.

The fit cannot fix what is not in the model. If a value runs to its limit, or
the gap stays large, something else is off: a joint that is softer than
modelled, a part with the wrong role, or the accelerometer in a different place.

## Where the numbers come from

Until you fit to a measurement, defaults come from published data, and every
one can be overridden under "Model assumptions":

| Input | Default | Source |
|---|---|---|
| Printed parts | ASA: 2200 MPa, 1.07 g/cm³ solid | filament data sheets (ISO 527 on printed bars: 2450 MPa flat, 2120 upright). ABS, PETG, PLA and PC are selectable. |
| How solid the prints are | 0.8 | 4 walls, 40 % infill. Scales the modulus and density of the meshed CAD volume: 1760 MPa, 0.86 g/cm³. |
| Screws, inserts | A2 stainless 8.0, brass 8.5 g/cm³; 193 000 MPa in tension | a screw's mass, and its stretch across each joint (tensile stress area over the length between head and thread) |
| Screw joints | from each screw and the parts it clamps | see "Screw joints" below; one multiplier (default 1) scales them all |
| Rail block | 63 000 N/mm (MGN12H), 44 000 (MGN12C) | HIWIN MGN catalogue, rigidity at Z0 preload |
| Belts | for 6 mm GT2 on a 370 mm beam: 102 N/mm along the rail at the toolhead, 111 N/mm in gantry travel | Gates PowerGrip GT2 2 mm tensile modulus (18 000 lbf per inch of width), both runs of both CoreXY belts. Run lengths follow from the machine: the short run of each belt is 1.1 beam lengths (half the beam, half the Y travel, the wraps), the long run 3.3. Belt stretch alone is the same in both directions; along the rail the gantry also racks (one end gets ahead of the other), resisted by the belts and by the Y carriages. 9 mm belts: 143 and 159. Four motors (all-wheel drive) shorten the long run of each belt: 171 both ways for 6 mm, 247 for 9 mm. Published tensile tests of GT2 belt show it stiffening with load, so tension matters somewhat; that is not modelled. |
| Held motors | 540 N/mm of belt each | a stepper's torque rises with rotor angle like a spring: 50 x torque per radian for a 1.8 degree motor, over the pulley radius squared. 540 is a 0.45 N m motor at full current on a 20-tooth pulley; `gantry.motor_stiffness` works it out from holding torque, rated current and run current (a 0.42 N m, 2.8 A motor run at 1.2 A gives 222). |
| Y carriages holding the beam square | 216 N/mm at each end of a 380 mm beam | an MGN12H block's yaw stiffness from its catalogue rigidity; resists racking only |
| Rail block rolling about the rail | 2.3 × 10⁶ N·mm/rad (MGN12H) | the two ball rows a rail width apart, at the catalogue stiffness. Miniature blocks are weakest this way, and it is not in the catalogue: a candidate for fitting. |
| Hold on each X beam end against twisting | 2 × 10⁶ N·mm/rad | a rough figure: an MGN9H block pitching on its Y rail. With a 2020 beam this takes about a third off the twist stiffness the toolhead feels. |
| X beam | section read from the CAD | 6063-T5 aluminium, steel rail acting with it. For a 2020 this gives I = 0.748 cm⁴ and J = 0.095 cm⁴; vendors list 0.74 and 0.087. |
| Gantry mass besides beam and rail | 300 g | a guess: XY joints, idlers, Y carriages |
| Screw grip spread | 30° | pressure cone of bolted-joint design (VDI 2230); see below |
| Damping | 10 % | what Klipper's own shaper tuning assumes; a real Voron 2.4 with 9 mm belts measured 11 to 14 %. Held motors and belts damp far more than the parts themselves. Sets peak heights only. |

### Screw joints

A screw does not weld parts together. In the model each part a screw passes
through gets a rigid patch under the screw, and neighbouring patches are joined
by springs at the face between them:

- **the pressed plastic**, squeezed and sheared: as stiff as the two parts glued
  together over the pressed area, through half the thickness of each patch.
  Spread over four points, so the joint also resists tilting and twisting like a
  glued disc of that size would.
- **the screw**, stretching: steel, tensile stress area, length from head to
  thread. It acts on the screw's axis, so it does not resist tilting.

The pressed area starts as the head's footprint and widens with depth at the
grip spread angle, but never beyond where the two faces really touch in the CAD.
Outside that area the parts do not touch in the model at all, so a real joint
with large, flat, well-seated faces is stiffer than this, and one on warped
prints or heat-set inserts standing proud is softer. That is what the joint
stiffness multiplier is for: leave it at 1 to compare designs, or let a fit to
a measurement set it. The modes list shows how much of each mode's flexing is
in which screws ("screws: part to part"), which points at the joints worth
stiffening. "Weld the parts together" under Model assumptions brings back the
old rigid joints.

Compare designs with the same assumptions, and the same X beam span: the beam
in each CAD file may differ in length, which changes belt stiffness and gantry
mass. Set "X beam span" to your printer's.

Known simplifications:

- Parts touch only where a screw presses them together. Faces that merely rest
  on each other carry nothing.
- Every joint is linear: no slipping, no gapping, the same stiffness however hard
  it is shaken.
- A part with no screw at all is bonded where it touches a neighbour, and the
  notes say so.
- The belt is attached at the rail block, not at the real belt clamps.
- The gantry is the X beam on simple supports. The Y rails and XY joints appear
  only as the spring that holds each beam end against twisting; the frame is rigid.
- The toolhead sits at mid-span.
- "Up" is assumed to be +Z in the CAD.
- In the modes table, "vs compare" pairs modes by their number, not by what moves.

Results are reproducible: the same model gives the same numbers every run, and a
part that did not change between two uploads reuses its mesh. The linear solver
runs on one thread because CalculiX's multithreaded SPOOLES factorisation gave
different answers from run to run. The response curves do not use CalculiX's
participation factors, which count the rotation of rigid bodies as translation;
they are worked out from the forces at the supports instead.

## Part-cooling airflow

The **Cooling airflow** tab solves the air a part-cooling duct delivers, to compare
duct designs. It needs OpenFOAM (openfoam.com, v2312 or later, e.g. the `openfoam2512`
package); without it the setup can still be checked.

- **Check setup** (seconds) finds the blower fans (a fan with an open flat side),
  the duct (air the fan feeds that sees out in few directions) and its outlets, on
  a voxel grid of the toolhead. It lists each fan with the fan type assumed from its
  size (5015 or 4010, changeable), each outlet with its side of the nozzle and how
  far its direction passes from the nozzle tip, and warnings. Where the duct is joined
  to a cavity it should not be (the stock Stealthburner's heatsink pocket), close
  that path with a **seal** box under Airflow settings.
- **Solve airflow** meshes the air around the duct and the nozzle with snappyHexMesh:
  cells fitted to the parts' surfaces, 0.25 mm where the cooling air runs (in and near
  the duct, around the nozzle), 1 to 2 mm elsewhere. The whole blower outlet is the
  inlet. It runs steady `simpleFoam` (k-ω SST) at fixed fan flows: 20 % and 50 % of
  free delivery, then at the operating point those two predict. The pressure each
  flow needs gives the duct curve; where it meets the fan curve is what the fan
  delivers. Jets flap a little between iterations, so the numbers are read from the
  mean of the last 40 % of them. Changing fan type or speed afterwards moves the
  operating point along the solved curve without a new solve.
- **Where the fans' air goes** comes from a dye carried with it in the solve, so no
  duct or outlet has to be recognised: the share of the fans' air that enters the
  print zone (within 10 mm of the nozzle axis, up to 4 mm above the bed), how much
  of the air there is fan air and not room air dragged along, and the same around
  the heater block. Also shown: air speed maps 1 and 3 mm above the bed, how even
  the air is around the nozzle, the air speed on the heater. The outlets found by
  shape and their left/right balance are kept as a rough extra: a duct whose mouth
  is partly open chutes (the Xol's) has most of its air leave outside them.
- **Air paths** in the 3-D view draws the air's paths from the fan outlets at the
  operating point, coloured by speed.
- Runs use the idle cores (decomposePar, `mpirun ... simpleFoam -parallel`). Cancel
  stops the solver. The Xol with two 4010 blowers is about 410 000 cells and half an
  hour on two cores.
- Under Airflow settings the mesh can be switched to **Blocks**: one cube per voxel
  of the setup grid. It needs no surface fitting and is only a rough preview: walls
  are staircases, pressure reads high, and only the part of the blower outlet that
  opens into the recognised duct is used as inlet.

On a laminar square duct the hexahedral meshes agree with theory within 3 %;
tetrahedral meshes read 27 % high and are not used for solving.

## Stealthburner + Clockwork 2 against Xol + Sherpa Mini

`Stealthburner_CW2.5_Assembly.step` from the Voron repository and
`Xol Toolhead Assembly Guide 20240615.step` from the Xol repository, both with
default assumptions on a 370 mm 2020 beam with 6 mm belts. The Xol file holds a
probe carriage, a CPAP variant and four hotend mounts on top of each other; the
alternates detection picks the standard carriage and a Rapido mount without help.
About 360 000 and 270 000 nodes, roughly seventeen and thirteen minutes on four cores.

| | Stealthburner + CW2 | Xol + Sherpa Mini |
|---|---|---|
| Toolhead mass | 554 g | 419 g |
| Centre of mass from the rail block | 35 mm | 25 mm |
| Gantry on its belts (Y) | 45 Hz | 47 Hz |
| Toolhead on its belts (X) | 61 Hz | 70 Hz |
| Toolhead rocking, X beam bending and twisting | 93, 120 Hz | 113, 114 Hz |
| First mode with the extruder flexing | 184 Hz | 167 Hz |
| Suggested shaper, X | MZV 61 Hz, 13 000 mm/s² | MZV 70 Hz, 17 200 mm/s² |
| Suggested shaper, Y | MZV 44 Hz, 6 500 mm/s² | MZV 47 Hz, 7 500 mm/s² |

Xol comes out ahead on both axes, and the reason is mass: the main peak in each
direction is the moving mass on the belts, and Xol is a quarter lighter. Flexing
inside either toolhead shows up only as bumps of 0.1 to 1 times the commanded
motion, against about 5 at the main peak. Real shaper graphs usually show more going
on above the main peak than that, which says the model's joints, damping or
gantry supports are still too kind. Fitting them to a measured resonance test
(above) is how to find out which.

How much the joints matter (numbers from an earlier run with coarser meshes and
stiffer supports): with welded joints the rocking and extruder modes
above sit at 103, 133 and 204 Hz for the Stealthburner; with joints as springs
at their worked-out stiffness, 98, 120 and 183 Hz. With every joint ten times
softer, Xol's 111 Hz mode drops to 80 Hz and its 169 Hz mode to 126 Hz. Joint
stiffness is the assumption the upper modes are most sensitive to, and the one
with the least data behind it. In a fit it partly trades off against the
stiffness of the printed parts (both soften the same modes), so trust their
combined effect more than either number alone.
