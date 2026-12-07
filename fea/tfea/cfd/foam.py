"""OpenFOAM cases: mesh files, dictionaries, running, and reading the fields back.

Written for OpenFOAM.com (ESI) v1912 and later, which Ubuntu packages as
`openfoam`; the dictionaries use only what has been in that line for years
(simpleFoam, kOmegaSST, flowRateInletVelocity, totalPressure,
snappyHexMesh). Steady, incompressible air: pressures in the solver are
kinematic (p / rho), converted back to Pa when read.
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess

import numpy as np

from .fans import NU_AIR, RHO_AIR
from .mesh import PolyMesh

HEADER = """FoamFile
{{
    version     2.0;
    format      ascii;
    class       {cls};
    location    "{loc}";
    object      {obj};
}}
"""
WALLS = ("bed", "hotend", "walls")


def _write(path: str, cls: str, obj: str, body: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    loc = os.path.basename(os.path.dirname(path))
    with open(path, "w") as f:
        f.write(HEADER.format(cls=cls, loc=loc, obj=obj))
        f.write(body)


def _list(rows, fmt) -> str:
    rows = list(rows)
    return f"{len(rows)}\n(\n" + "".join(fmt(r) for r in rows) + ")\n"


def write_polymesh(mesh: PolyMesh, case: str, scale: float = 1e-3) -> None:
    """constant/polyMesh in metres. Patch types: walls for bed/hotend/walls, patch otherwise."""
    d = os.path.join(case, "constant", "polyMesh")
    os.makedirs(d, exist_ok=True)
    pts = mesh.points * scale
    _write(f"{d}/points", "vectorField", "points", _list(pts, lambda p: f"({p[0]:.9g} {p[1]:.9g} {p[2]:.9g})\n"))
    _write(f"{d}/faces", "faceList", "faces",
           _list(mesh.faces, lambda f: f"{len(f)}(" + " ".join(map(str, f)) + ")\n"))
    n_cells = mesh.n_cells
    note = f'note "nPoints:{len(pts)} nCells:{n_cells} nFaces:{len(mesh.owner)} nInternalFaces:{len(mesh.neighbour)}";\n'
    for name, arr in (("owner", mesh.owner), ("neighbour", mesh.neighbour)):
        hdr = HEADER.format(cls="labelList", loc="polyMesh", obj=name).replace("    object", "    " + note + "    object")
        with open(f"{d}/{name}", "w") as f:
            f.write(hdr)
            f.write(f"{len(arr)}\n(\n")
            f.write("\n".join(map(str, arr.tolist())))
            f.write("\n)\n")
    body = f"{len(mesh.patches)}\n(\n"
    for name, start, n in mesh.patches:
        typ = "wall" if name in WALLS else "patch"
        body += f"    {name}\n    {{\n        type {typ};\n        nFaces {n};\n        startFace {start};\n    }}\n"
    _write(f"{d}/boundary", "polyBoundaryMesh", "boundary", body + ")\n")


# ---------------------------------------------------------------- dictionaries

def _control(iterations: int, patches: list[str]) -> str:
    fo = ""
    for p in patches:
        fo += f"""    flow_{p}
    {{
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        writeControl    timeStep;
        writeInterval   10;
        writeFields     false;
        log             false;
        regionType      patch;
        name            {p};
        operation       sum;
        fields          (phi);
    }}
"""
        if p.startswith("inlet"):
            fo += f"""    pressure_{p}
    {{
        type            surfaceFieldValue;
        libs            ("libfieldFunctionObjects.so");
        writeControl    timeStep;
        writeInterval   10;
        writeFields     false;
        log             false;
        regionType      patch;
        name            {p};
        operation       areaAverage;
        fields          (p);
    }}
"""
    # a dye carried with the fans' air: 1 in what the fans deliver, 0 in room air drawn in
    fo += """    fanAir
    {
        type            scalarTransport;
        libs            ("libsolverFunctionObjects.so");
        field           fanAir;
        schemesField    fanAir;
        nCorr           1;
        bounded01       true;
        executeControl  timeStep;
        executeInterval 1;
        writeControl    writeTime;
        log             false;
    }
"""
    # jets flap a little from iteration to iteration: the numbers are read from the mean of the last 40 %
    fo += f"""    average
    {{
        type            fieldAverage;
        libs            ("libfieldFunctionObjects.so");
        timeStart       {int(0.6 * iterations)};
        writeControl    writeTime;
        log             false;
        fields
        (
            U      {{ mean on; prime2Mean off; base time; }}
            p      {{ mean on; prime2Mean off; base time; }}
            phi    {{ mean on; prime2Mean off; base time; }}
            fanAir {{ mean on; prime2Mean off; base time; }}
        );
    }}
"""
    return f"""application     simpleFoam;
startFrom       latestTime;
startTime       0;
stopAt          endTime;
endTime         {iterations};
deltaT          1;
writeControl    timeStep;
writeInterval   {iterations};
purgeWrite      1;
writeFormat     ascii;
writePrecision  8;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;

functions
{{
{fo}}}
"""


SCHEMES = """ddtSchemes      { default steadyState; }
gradSchemes
{
    default         Gauss linear;
    grad(U)         cellLimited Gauss linear 1;
    grad(k)         cellLimited Gauss linear 1;
    grad(omega)     cellLimited Gauss linear 1;
}
divSchemes
{
    default         none;
    div(phi,U)      bounded Gauss linearUpwind grad(U);
    div(phi,k)      bounded Gauss upwind;
    div(phi,omega)  bounded Gauss upwind;
    div(phi,fanAir) bounded Gauss upwind;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.5; }
interpolationSchemes { default linear; }
snGradSchemes   { default limited corrected 0.5; }
wallDist        { method meshWave; }
"""

SOLUTION = """solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.05;
    }
    "(U|k|omega|fanAir)"
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0.1;
    }
}
SIMPLE
{
    consistent      yes;
    nNonOrthogonalCorrectors 1;
    residualControl { p 1e-4; U 1e-5; "(k|omega)" 1e-5; }
}
relaxationFactors
{
    equations { U 0.8; ".*" 0.7; }
}
"""


def _bc(patches: list[str], inlet: dict, turbulent: bool, d_h: float) -> dict[str, str]:
    """Boundary conditions per field. `inlet`: patch -> {"flow": m^3/s} or {"fan": "constant/fan_<p>"}."""
    U, p, k, om, nut, dye = [], [], [], [], [], []
    for name in patches:
        if name.startswith("inlet"):
            spec = inlet[name]
            if "flow" in spec:
                U.append(f"type flowRateInletVelocity; volumetricFlowRate constant {spec['flow']:.8g}; "
                         "extrapolateProfile no; value uniform (0 0 0);")
                p.append("type zeroGradient;")
            else:
                # the fan's pressure rise follows the flow through the patch (ESI fanPressure)
                U.append("type pressureInletOutletVelocity; value uniform (0 0 0);")
                p.append(f'type fanPressure; file "$FOAM_CASE/{spec["fan"]}"; outOfBounds clamp; '
                         "direction in; p0 uniform 0; value uniform 0;")
            k.append("type turbulentIntensityKineticEnergyInlet; intensity 0.05; value uniform 1e-3;")
            om.append(f"type turbulentMixingLengthFrequencyInlet; mixingLength {0.07 * d_h:.6g}; value uniform 100;")
            nut.append("type calculated; value uniform 0;")
            dye.append("type fixedValue; value uniform 1;")
        elif name == "open":
            U.append("type pressureInletOutletVelocity; value uniform (0 0 0);")
            p.append("type totalPressure; p0 uniform 0; value uniform 0;")
            k.append("type inletOutlet; inletValue uniform 1e-5; value uniform 1e-5;")
            om.append("type inletOutlet; inletValue uniform 10; value uniform 10;")
            nut.append("type calculated; value uniform 0;")
            dye.append("type inletOutlet; inletValue uniform 0; value uniform 0;")
        else:
            U.append("type noSlip;")
            p.append("type zeroGradient;")
            k.append("type kqRWallFunction; value uniform 1e-5;")
            om.append("type omegaWallFunction; value uniform 10;")
            nut.append("type nutUSpaldingWallFunction; value uniform 0;")
            dye.append("type zeroGradient;")
    files = {"U": ("volVectorField", "[0 1 -1 0 0 0 0]", "(0 0 0)", U),
             "p": ("volScalarField", "[0 2 -2 0 0 0 0]", "0", p),
             "fanAir": ("volScalarField", "[0 0 0 0 0 0 0]", "0", dye)}
    if turbulent:
        files.update({"k": ("volScalarField", "[0 2 -2 0 0 0 0]", "1e-5", k),
                      "omega": ("volScalarField", "[0 0 -1 0 0 0 0]", "10", om),
                      "nut": ("volScalarField", "[0 2 -1 0 0 0 0]", "0", nut)})
    out = {}
    for f, (cls, dim, init, bcs) in files.items():
        body = f"dimensions {dim};\ninternalField uniform {init};\nboundaryField\n{{\n"
        for name, bc in zip(patches, bcs):
            body += f"    {name} {{ {bc} }}\n"
        out[f] = (cls, body + "}\n")
    return out


def write_case(case: str, patches: list[str], inlet: dict, turbulent: bool = True, iterations: int = 1500,
               nu: float = NU_AIR, d_h: float = 0.006, fan_curves: dict | None = None) -> None:
    """Everything but the mesh. `inlet`: patch -> {"flow": m^3/s} or {"fan": True}.

    With {"fan": True}, `fan_curves[patch]` ((n,2), m^3/s and Pa) is written
    as the fanPressure table, in kinematic pressure. `d_h` (m) sets the
    inlet's turbulence length scale.
    """
    spec = {}
    for name, s in inlet.items():
        if s.get("fan"):
            rel = f"constant/fan_{name}"
            c = np.asarray(fan_curves[name], dtype=float)
            with open(_mk(case, rel), "w") as f:
                f.write("(\n" + "".join(f"    ({q:.8g} {dp / RHO_AIR:.8g})\n" for q, dp in c) + ")\n")
            spec[name] = {"fan": rel}
        else:
            spec[name] = s
    _write(f"{case}/system/controlDict", "dictionary", "controlDict", _control(iterations, patches))
    _write(f"{case}/system/fvSchemes", "dictionary", "fvSchemes", SCHEMES)
    _write(f"{case}/system/fvSolution", "dictionary", "fvSolution", SOLUTION)
    _write(f"{case}/constant/transportProperties", "dictionary", "transportProperties",
           f"transportModel Newtonian;\nnu {nu:.6g};\n")
    model = "simulationType RAS;\nRAS\n{\n    RASModel kOmegaSST;\n    turbulence on;\n    printCoeffs off;\n}\n" \
        if turbulent else "simulationType laminar;\n"
    _write(f"{case}/constant/turbulenceProperties", "dictionary", "turbulenceProperties", model)
    for f, (cls, body) in _bc(patches, spec, turbulent, d_h).items():
        _write(f"{case}/0/{f}", cls, f, body)


def _mk(case: str, rel: str) -> str:
    path = os.path.join(case, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


# ---------------------------------------------------------------- snappyHexMesh

def _stl_binary(path: str, verts: np.ndarray, tris: np.ndarray) -> None:
    v = verts[tris].astype(np.float32)
    n = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-30)
    rec = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, v
    with open(path, "wb") as f:
        f.write(b"tfea cfd".ljust(80, b" "))
        f.write(np.uint32(len(tris)).tobytes())
        f.write(rec.tobytes())


def _stl_ascii(path: str, solids: dict[str, np.ndarray]) -> None:
    """Several named solids (regions) in one file; each value is (m,3,3) triangle corners."""
    with open(path, "w") as f:
        for name, t in solids.items():
            f.write(f"solid {name}\n")
            for a, b, c in t:
                n = np.cross(b - a, c - a)
                n = n / max(np.linalg.norm(n), 1e-30)
                f.write(f" facet normal {n[0]:g} {n[1]:g} {n[2]:g}\n  outer loop\n")
                for p in (a, b, c):
                    f.write(f"   vertex {p[0]:.9g} {p[1]:.9g} {p[2]:.9g}\n")
                f.write("  endloop\n endfacet\n")
            f.write(f"endsolid {name}\n")


def _fan_surface(port, scale: float) -> dict[str, np.ndarray]:
    """The fan's block as triangles, its outlet face split into the inlet rectangle and a wall frame."""
    B = port.basis
    lo, hi = port.box_lo, port.box_hi
    c = B @ port.centre
    u0, u1 = c[1] - port.width / 2, c[1] + port.width / 2
    a0, a1 = c[2] - port.height / 2, c[2] + port.height / 2
    P = lambda n, u, a: np.array([n, u, a]) @ B * scale
    quad = lambda p0, p1, p2, p3: [np.array([p0, p1, p2]), np.array([p0, p2, p3])]
    wall = []
    x0, x1 = lo[0], hi[0]
    U, A = (lo[1], hi[1]), (lo[2], hi[2])
    # five closed sides (outward normals)
    wall += quad(P(x0, U[0], A[0]), P(x0, U[0], A[1]), P(x0, U[1], A[1]), P(x0, U[1], A[0]))
    wall += quad(P(x0, U[0], A[0]), P(x1, U[0], A[0]), P(x1, U[0], A[1]), P(x0, U[0], A[1]))
    wall += quad(P(x0, U[1], A[0]), P(x0, U[1], A[1]), P(x1, U[1], A[1]), P(x1, U[1], A[0]))
    wall += quad(P(x0, U[0], A[0]), P(x0, U[1], A[0]), P(x1, U[1], A[0]), P(x1, U[0], A[0]))
    wall += quad(P(x0, U[0], A[1]), P(x1, U[0], A[1]), P(x1, U[1], A[1]), P(x0, U[1], A[1]))
    # outlet face: frame around the inlet rectangle
    us, as_ = [U[0], max(u0, U[0]), min(u1, U[1]), U[1]], [A[0], max(a0, A[0]), min(a1, A[1]), A[1]]
    inlet = []
    for i in range(3):
        for j in range(3):
            q = quad(P(x1, us[i], as_[j]), P(x1, us[i + 1], as_[j]), P(x1, us[i + 1], as_[j + 1]), P(x1, us[i], as_[j + 1]))
            (inlet if (i, j) == (1, 1) else wall).extend(q)
    return {"inlet": np.array(inlet), "wall": np.array(wall)}


def _near_flow(dom, pts: np.ndarray, reach: float) -> np.ndarray:
    """Which points lie within `reach` mm of the duct's air, or in the air around the nozzle."""
    from scipy.spatial import cKDTree
    g = dom.grid
    near = np.zeros(len(pts), bool)
    ij = np.argwhere(dom.duct)
    if len(ij):
        near = cKDTree(g.centres(ij)).query(pts, distance_upper_bound=reach + g.h)[0] < np.inf
    d = pts - dom.nozzle
    return near | ((np.hypot(d[:, 0], d[:, 1]) < JET_R) & (pts[:, 2] < dom.bed_z + JET_H))


JET_R, JET_H = 14.0, 12.0     # the air around the nozzle the outlets blow into, mm


def write_snappy_case(case: str, dom, bodies: list, base: float = 2.0, level_duct: int = 3, level_far: int = 1,
                      level_jet: int = 2, reach: float = 2.0, layers: int = 0, scale: float = 1e-3) -> list[str]:
    """blockMesh + snappyHexMesh dictionaries and surfaces for the domain's box.

    Background cells of `base` mm. Only surfaces the cooling air runs along
    are refined to base / 2^level_duct (2 mm and level 3 give 0.25 mm: 8 cells
    across a 2 mm slot): those within `reach` of the duct's air or around the
    nozzle. The rest of the toolhead gets base / 2^level_far; refining all of
    it costs ten times the cells for air that hardly moves. The air around
    the nozzle is base / 2^level_jet. Returns the patch names the mesh will have.
    """
    tri = os.path.join(case, "constant", "triSurface")
    os.makedirs(tri, exist_ok=True)
    g = dom.grid
    lo, hi = g.lo, g.lo + np.array(g.shape) * g.h
    sets = {"walls": ([], []), "wallsFar": ([], []), "hotend": ([], []), "hotendFar": ([], [])}
    for b in bodies:
        if b.kind == "fan":
            continue
        if np.any(b.verts.max(0) < lo) or np.any(b.verts.min(0) > hi):
            continue
        t = b.verts[b.tris]           # corners, edge middles and centre: CAD triangles can be long
        probes = np.concatenate([t, (t + np.roll(t, 1, axis=1)) / 2, t.mean(1, keepdims=True)], axis=1)
        near = _near_flow(dom, probes.reshape(-1, 3), reach).reshape(-1, 7).any(1)
        for far, sel in ((False, near), (True, ~near)):
            if sel.any():
                vv, tt = sets[("hotend" if b.kind == "hotend" else "walls") + ("Far" if far else "")]
                tt.append(b.tris[sel] + sum(len(x) for x in vv))
                vv.append(b.verts)
    geometry, surfaces, wall_names = [], [], []
    for name, (vv, tt) in sets.items():
        if not vv:
            continue
        lv = level_far if name.endswith("Far") else level_duct
        _stl_binary(f"{tri}/{name}.stl", np.vstack(vv) * scale, np.vstack(tt))
        geometry.append(f"    {name}.stl {{ type triSurfaceMesh; name {name}; }}\n")
        surfaces.append(f"        {name} {{ level ({lv} {lv}); patchInfo {{ type wall; }} }}\n")
        wall_names.append(name)
    level_wall = level_far
    patches = []
    for k, port in enumerate(dom.ports):
        s = _fan_surface(port, scale)
        _stl_ascii(f"{tri}/fan{k}.stl", {"inlet": s["inlet"], "wall": s["wall"]})
        geometry.append(f"    fan{k}.stl {{ type triSurfaceMesh; name fan{k}; regions {{ inlet {{ name inlet{k}; }} "
                        f"wall {{ name fan{k}wall; }} }} }}\n")
        surfaces.append(f"        fan{k} {{ level ({level_wall} {level_wall}); regions {{ inlet {{ level ({level_duct} "
                        f"{level_duct}); patchInfo {{ type patch; }} }} wall {{ level ({level_wall} {level_wall}); "
                        f"patchInfo {{ type wall; }} }} }} }}\n")
        patches.append(f"inlet{k}")
    # the air the outlets blow into, around the nozzle
    jlo = np.maximum(dom.nozzle - [JET_R, JET_R, 0], lo)
    jlo[2] = lo[2]
    jhi = np.minimum(np.array([dom.nozzle[0] + JET_R, dom.nozzle[1] + JET_R, dom.bed_z + JET_H]), hi)
    geometry.append(f"    jetBox {{ type searchableBox; min ({' '.join(f'{x * scale:.6g}' for x in jlo)}); "
                    f"max ({' '.join(f'{x * scale:.6g}' for x in jhi)}); }}\n")
    regions = f"        jetBox {{ mode inside; levels ((1e15 {level_jet})); }}\n"
    # a point surely in the fluid: the middle of the first inlet's cells
    seed = g.centres(np.argwhere(dom.inlets[0])).mean(0) if dom.inlets and dom.inlets[0].any() else \
        g.centres(np.argwhere(dom.fluid)[0])
    seed = seed + 1e-3 * np.array([0.0137, 0.0071, 0.0113])   # off any face of the background mesh
    n = np.maximum(np.ceil((hi - lo) / base).astype(int), 1)
    L, H = lo * scale, hi * scale
    v = [(L[0], L[1], L[2]), (H[0], L[1], L[2]), (H[0], H[1], L[2]), (L[0], H[1], L[2]),
         (L[0], L[1], H[2]), (H[0], L[1], H[2]), (H[0], H[1], H[2]), (L[0], H[1], H[2])]
    _write(f"{case}/system/blockMeshDict", "dictionary", "blockMeshDict",
           "convertToMeters 1;\nvertices\n(\n" + "".join(f"    ({a:.9g} {b:.9g} {c:.9g})\n" for a, b, c in v) +
           f");\nblocks\n(\n    hex (0 1 2 3 4 5 6 7) ({n[0]} {n[1]} {n[2]}) simpleGrading (1 1 1)\n);\n"
           "edges ();\nboundary\n(\n    bed { type wall; faces ((0 3 2 1)); }\n"
           "    open { type patch; faces ((4 5 6 7) (0 1 5 4) (2 3 7 6) (0 4 7 3) (1 2 6 5)); }\n);\n")
    layer_block = "" if not layers else (
        f'    layers {{ "(walls|hotend|bed|fan.*wall)" {{ nSurfaceLayers {layers}; }} }}\n')
    _write(f"{case}/system/snappyHexMeshDict", "dictionary", "snappyHexMeshDict", f"""castellatedMesh true;
snap            true;
addLayers       {"true" if layers else "false"};
geometry
{{
{"".join(geometry)}}}
castellatedMeshControls
{{
    maxLocalCells   4000000;
    maxGlobalCells  20000000;
    minRefinementCells 0;
    nCellsBetweenLevels 3;
    features        ();
    refinementSurfaces
    {{
{"".join(surfaces)}    }}
    resolveFeatureAngle 30;
    refinementRegions
    {{
{regions}    }}
    locationInMesh  ({seed[0] * scale:.9g} {seed[1] * scale:.9g} {seed[2] * scale:.9g});
    allowFreeStandingZoneFaces false;
}}
snapControls
{{
    nSmoothPatch    3;
    tolerance       2.0;
    nSolveIter      50;
    nRelaxIter      5;
    nFeatureSnapIter 10;
    implicitFeatureSnap true;
    explicitFeatureSnap false;
}}
addLayersControls
{{
    relativeSizes   true;
{layer_block}    expansionRatio  1.2;
    finalLayerThickness 0.4;
    minThickness    0.1;
    nGrow           0;
    featureAngle    60;
    nRelaxIter      3;
    nSmoothSurfaceNormals 1;
    nSmoothNormals  3;
    nSmoothThickness 10;
    maxFaceThicknessRatio 0.5;
    maxThicknessToMedialRatio 0.3;
    minMedialAxisAngle 90;
    nBufferCellsNoExtrude 0;
    nLayerIter      50;
}}
meshQualityControls
{{
    maxNonOrtho     65;
    maxBoundarySkewness 20;
    maxInternalSkewness 4;
    maxConcave      80;
    minVol          1e-16;
    minTetQuality   1e-15;
    minArea         -1;
    minTwist        0.02;
    minDeterminant  0.001;
    minFaceWeight   0.05;
    minVolRatio     0.01;
    minTriangleTwist -1;
    nSmoothScale    4;
    errorReduction  0.75;
}}
mergeTolerance  1e-6;
""")
    return patches + ["bed", "open"] + wall_names + [f"fan{k}wall" for k in range(len(dom.ports))]


# ---------------------------------------------------------------- running

def find_openfoam() -> str | None:
    """The bashrc that sets up OpenFOAM, '' if it is already on the PATH, or None if not installed."""
    if shutil.which("simpleFoam"):
        return ""
    pats = ["/usr/lib/openfoam/openfoam*/etc/bashrc", "/opt/openfoam*/etc/bashrc", "/usr/share/openfoam/etc/bashrc",
            "/opt/OpenFOAM*/OpenFOAM-*/etc/bashrc", os.path.expanduser("~/OpenFOAM/OpenFOAM-*/etc/bashrc")]
    for p in pats:
        hits = sorted(glob.glob(p))
        if hits:
            return hits[-1]
    return None


def run(case: str, *commands: str, log: str = "log.foam", timeout: float | None = None) -> None:
    """Run OpenFOAM utilities in the case, in order (e.g. "blockMesh", "snappyHexMesh -overwrite", "simpleFoam")."""
    rc = find_openfoam()
    if rc is None:
        raise RuntimeError("OpenFOAM is not installed")
    src = f"source {rc} >/dev/null 2>&1; " if rc else ""
    with open(os.path.join(case, log), "a") as f:
        for cmd in commands:
            r = subprocess.run(["bash", "-c", f"{src}cd '{case}' && {cmd}"], stdout=f, stderr=subprocess.STDOUT,
                               timeout=timeout)
            if r.returncode != 0:
                raise RuntimeError(f"{cmd.split()[0]} failed (see {os.path.join(case, log)})")


# ---------------------------------------------------------------- reading results

_NUM = re.compile(rb"[-+0-9.eE]+")


def _field_block(text: bytes, start: int):
    """Parse an OpenFOAM `uniform x` or `nonuniform List<...> n ( ... )` value at text[start:]."""
    m = re.compile(rb"\s*(uniform|nonuniform)\s*").match(text, start)
    if m.group(1) == b"uniform":
        end = text.index(b";", m.end())
        return np.array([float(x) for x in _NUM.findall(text[m.end():end])]), True
    m2 = re.compile(rb"List<(\w+)>\s*(\d+)\s*\(").search(text, m.end())
    kind, n = m2.group(1), int(m2.group(2))
    depth, i = 1, m2.end()
    while depth:
        c = text[i:i + 1]
        depth += c == b"("
        depth -= c == b")"
        i += 1
    vals = np.array(_NUM.findall(text[m2.end():i - 1].replace(b"(", b" ").replace(b")", b" ")), dtype=float)
    width = {b"scalar": 1, b"vector": 3}[kind]
    return vals.reshape(n, width) if width > 1 else vals, False


def read_field(path: str) -> dict:
    """An ASCII vol/surface field: {"internal": array, "<patch>": array or uniform value}."""
    with open(path, "rb") as f:
        text = f.read()
    out = {}
    i = text.index(b"internalField")
    out["internal"], _ = _field_block(text, i + len(b"internalField"))
    j = text.index(b"boundaryField")
    for m in re.finditer(rb"\n\s*(\w+)\s*\{", text[j:]):
        name = m.group(1).decode()
        k = j + m.end()
        end = text.index(b"}", k)
        v = re.compile(rb"\bvalue\b").search(text, k, end)
        if v is not None:
            out[name], _ = _field_block(text, v.end())
        else:
            out[name] = None
    return out


def latest_time(case: str) -> str | None:
    times = [d for d in os.listdir(case) if re.fullmatch(r"[0-9.eE+-]+", d) and d != "0"]
    return max(times, key=float) if times else None


def read_polymesh(case: str, scale: float = 1e3) -> PolyMesh:
    """constant/polyMesh back, in mm (for meshes snappyHexMesh made)."""
    d = os.path.join(case, "constant", "polyMesh")

    def body(name):
        with open(f"{d}/{name}", "rb") as f:
            t = f.read()
        i = t.index(b"}")             # end of FoamFile header
        m = re.compile(rb"\n(\d+)\s*\(").search(t, i)
        return t[m.end():], int(m.group(1))
    t, n = body("points")
    pts = np.array(_NUM.findall(t.replace(b"(", b" ").replace(b")", b" ")), dtype=float)[:3 * n].reshape(n, 3)
    t, n = body("faces")
    # a face of many corners is written over several lines
    faces = [np.array(x.split(), dtype=np.int64) for x in re.findall(rb"\d+\s*\(([\d\s]+)\)", t)[:n]]
    if len(faces) != n:
        raise RuntimeError(f"the mesh file lists {n} faces but {len(faces)} could be read")
    owner = np.array(_NUM.findall(body("owner")[0]), dtype=np.int64)
    nei = np.array(_NUM.findall(body("neighbour")[0]), dtype=np.int64)
    with open(f"{d}/boundary") as f:
        b = f.read()
    patches = [(m.group(1), int(m.group(3)), int(m.group(2))) for m in
               re.finditer(r"(\w+)\s*\{[^}]*?nFaces\s+(\d+);[^}]*?startFace\s+(\d+);", b)]
    return PolyMesh(pts * scale, faces, owner[:len(faces)], nei, patches)
