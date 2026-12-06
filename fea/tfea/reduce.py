"""The toolhead as a small model that can be re-solved in milliseconds.

The expensive finite-element solve is done once with the rail block clamped
(solve.py). Because the rail block is rigid, any motion of the toolhead is then
exactly

    rigid motion with the rail block  +  a mix of the clamped modes

(Craig-Bampton reduction with the block's six freedoms as the interface). Belts,
rail bearing and the gantry all act on the rail block, so they are added to
this small model afterwards; changing them needs only a tiny eigen-solve.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
import scipy.linalg

HOLD_ALONG = 1.0e7   # N/mm: the gantry cannot move along its own beam


def _skew(r: np.ndarray) -> np.ndarray:
    """Matrices S with S @ v = r x v, for an (n, 3) array of r."""
    z = np.zeros(len(r))
    return np.stack([np.stack([z, -r[:, 2], r[:, 1]], 1),
                     np.stack([r[:, 2], z, -r[:, 0]], 1),
                     np.stack([-r[:, 1], r[:, 0], z], 1)], 1)


def rigid_mass(points: np.ndarray, masses: np.ndarray, about: np.ndarray) -> np.ndarray:
    """6x6 mass matrix of a cloud of point masses moving as one rigid body.

    Freedoms are three translations of `about` and three small rotations about it.
    """
    r = points - about
    S = _skew(r)                                   # u = u0 + theta x r = u0 - S theta
    m = masses[:, None, None]
    M = np.zeros((6, 6))
    M[:3, :3] = np.eye(3) * masses.sum()
    M[:3, 3:] = -(m * S).sum(0)
    M[3:, :3] = M[:3, 3:].T
    M[3:, 3:] = (m * np.einsum("nki,nkj->nij", S, S)).sum(0)
    return M


_TET_A, _TET_B = 0.5854101966249685, 0.1381966011250105
_TET_W = np.full((4, 4), _TET_B) + np.eye(4) * (_TET_A - _TET_B)
_g = 1 / np.sqrt(3)
_HEX_NAT = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                     [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], dtype=float)
_HEX_W = np.array([[np.prod(1 + _HEX_NAT[n] * gp * _g) / 8 for n in range(8)] for gp in _HEX_NAT])


def mass_cloud(model) -> tuple[np.ndarray, np.ndarray]:
    """Point masses (mm, tonne) with the same mass, centre and inertia as the model."""
    pts, ms = [], []
    for bi, b in enumerate(model.bodies):
        if bi in model.dropped:
            continue
        if b.etype == "C3D10":
            c = model.nodes[b.elems[:, :4]]                              # corners (e, 4, 3)
            vol = np.abs(np.einsum("ei,ei->e", c[:, 1] - c[:, 0],
                                   np.cross(c[:, 2] - c[:, 0], c[:, 3] - c[:, 0]))) / 6
            p = np.einsum("gn,eni->egi", _TET_W, c)
            w = np.repeat(vol / 4, 4)
        else:
            c = model.nodes[b.elems[:, :8]]
            ext = c.max(1) - c.min(1)
            p = np.einsum("gn,eni->egi", _HEX_W, c)
            w = np.repeat(np.prod(ext, axis=1) / 8, 8)
        pts.append(p.reshape(-1, 3))
        ms.append(w * (b.mass / w.sum()))            # exactly the body's mass
    for c in model.clusters:
        for xyz, m in c.point_masses:
            pts.append(np.asarray(xyz, dtype=float)[None, :])
            ms.append(np.array([m]))
    for _, idx, m in model.smeared:
        pts.append(model.nodes[idx])
        ms.append(np.full(len(idx), m))
    return np.vstack(pts), np.concatenate(ms)


@dataclass
class Base:
    """Everything the fast solve needs from the slow one."""
    lam: np.ndarray        # (n,) squared circular frequency of each clamped mode
    L: np.ndarray          # (n, 6) how each clamped mode couples to rail-block motion
    Mrr: np.ndarray        # (6, 6) the whole toolhead as one rigid body, about `center`
    center: np.ndarray     # (3,) reference point of the rail block
    phi_nozzle: np.ndarray  # (n, 3)
    efrac: np.ndarray      # (n, bodies) share of each clamped mode's strain energy per body
    printed: np.ndarray    # (bodies,) bool: body is a printed part
    # screw joints: stretch of every joint spring in every clamped mode, times sqrt(stiffness)
    joint_S: np.ndarray = field(default_factory=lambda: np.zeros((0, 0)))    # (n, springs)
    joint_of: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))  # spring -> joint
    # The last `n_static` rows of everything above are not modes but static shapes:
    # how the toolhead gives when its joints are loaded. They carry no mass, and
    # `lam` holds their stiffness.
    n_static: int = 0

    @property
    def n(self) -> int:
        return len(self.lam)

    @cached_property
    def KJ(self) -> np.ndarray:
        """Stiffness of the screw joints as the modes and static shapes see it."""
        return self.joint_S @ self.joint_S.T


@dataclass
class Spring:
    name: str
    k: float
    point: np.ndarray | None      # where it acts; None for a rotational spring
    dir: np.ndarray
    on: str                       # "carriage" or "gantry"
    to: str = "ground"            # "ground" or "gantry"
    rot: bool = False


def support_springs(frame, params: dict, gantry) -> list[Spring]:
    """Rail bearing, belt and (if modelled) the gantry's own supports."""
    sa = params["bearing_span"] * frame.block_length / 2
    # the ball rows sit where they give the block its stiffness against rolling about the rail
    roll = params.get("k_rail_roll")
    sl = float(np.sqrt(roll / params["k_rail_radial"])) if roll else frame.rail_width / 2
    to = "gantry" if gantry is not None else "ground"
    out = []
    for ia in (-1, 1):
        for il in (-1, 1):
            pt = frame.origin + ia * sa * frame.axis + il * sl * frame.lateral
            out.append(Spring("rail bearing", params["k_rail_radial"] / 4, pt, frame.radial, "carriage", to))
            out.append(Spring("rail bearing", params["k_rail_lateral"] / 4, pt, frame.lateral, "carriage", to))
    belt_pt = np.array(params["belt_point"], dtype=float) if params.get("belt_point") is not None else frame.origin
    out.append(Spring("belt", params["k_belt"], belt_pt, frame.axis, "carriage"))
    if gantry is not None:
        g = gantry
        along = np.cross(g.travel, g.up)
        along /= np.linalg.norm(along)
        out += [Spring("hold", HOLD_ALONG, g.point, along, "gantry"),
                Spring("gantry on its belts", g.k_travel, g.point, g.travel, "gantry"),
                Spring("X beam bending", g.k_up, g.point, g.up, "gantry"),
                Spring("X beam twisting", g.k_twist, None, along, "gantry", rot=True),
                Spring("X beam bending", g.k_tilt_travel, None, g.travel, "gantry", rot=True),
                Spring("X beam bending", g.k_tilt_up, None, g.up, "gantry", rot=True)]
    return out


@dataclass
class Reduced:
    freqs: np.ndarray          # Hz
    q_c: np.ndarray            # (modes, 6) rail-block motion
    q_g: np.ndarray | None     # (modes, 6) gantry motion
    eta: np.ndarray            # (modes, n) clamped-mode amplitudes
    gamma: np.ndarray          # (modes, 3) participation factor per shake direction
    energy: list[dict]         # per mode: spring name -> strain energy
    body_energy: np.ndarray    # (modes, bodies)
    joint_energy: np.ndarray   # (modes, joints)
    n_free: int = 0            # modes thrown away because nothing holds them
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))

    def at(self, point: np.ndarray, phi: np.ndarray) -> np.ndarray:
        """Mode shapes (modes, 3) at a point whose clamped-mode shapes are phi (n, 3)."""
        r = np.asarray(point) - self.center
        return self.q_c[:, :3] + np.cross(self.q_c[:, 3:], r) + self.eta @ phi


def solve(base: Base, springs: list[Spring], gantry=None, printed_scale: float = 1.0,
          n_modes: int | None = None, joint_scale: float = 1.0, detail: bool = True) -> Reduced:
    """Modes of the toolhead on the given supports.

    `printed_scale` multiplies the stiffness of the printed parts: each clamped
    mode stiffens by its share of flexing in printed parts (a first-order
    estimate). `joint_scale` multiplies the stiffness of the screw joints: their
    stiffness is carried in full, so the clamped modes can re-mix as they change.
    """
    n = base.n
    ng = 6 if gantry is not None else 0
    N = 6 + ng + n
    M = np.zeros((N, N))
    K = np.zeros((N, N))
    M[:6, :6] = base.Mrr
    M[6 + ng:, :6] = base.L
    M[:6, 6 + ng:] = base.L.T
    M[6 + ng:, 6 + ng:] = np.diag((np.arange(n) < n - base.n_static).astype(float))
    if gantry is not None:
        M[6:9, 6:9] = np.eye(3) * gantry.mass * 1e-6
    body_scale = np.where(base.printed, printed_scale, 1.0)
    share = base.efrac * body_scale                       # (n, bodies)
    lam = base.lam * (1.0 + (base.efrac * (body_scale - 1.0)).sum(1))
    K[6 + ng:, 6 + ng:] = np.diag(lam)
    has_joints = base.joint_S.size > 0
    if has_joints and joint_scale != 1.0:
        K[6 + ng:, 6 + ng:] += (joint_scale - 1.0) * base.KJ
        # Softer joints are worked out by taking stiffness away from what was
        # solved; far enough from there, nothing sensible is left.
        if joint_scale < 1.0 and np.linalg.eigvalsh(K[6 + ng:, 6 + ng:])[0] <= 1e-9 * lam.max():
            raise ValueError(f"screw joints {joint_scale:.2g} times as stiff as analysed is too far for a quick "
                             f"update: run the analysis again with this joint stiffness")

    centers = {"carriage": (0, base.center)}
    if gantry is not None:
        centers["gantry"] = (6, np.asarray(gantry.point, dtype=float))
    rows = []
    for s in springs:
        b = np.zeros(N)
        for who, sign in ((s.on, 1.0), (s.to, -1.0)):
            if who == "ground":
                continue
            o, c = centers[who]
            if s.rot:
                b[o + 3:o + 6] += sign * s.dir
            else:
                b[o:o + 3] += sign * s.dir
                b[o + 3:o + 6] += sign * np.cross(s.point - c, s.dir)
        rows.append(b)
        K += s.k * np.outer(b, b)

    # M psi = mu K psi with mu = 1/w^2: copes with the gantry's massless rotations
    try:
        mu, V = scipy.linalg.eigh(M, K)
    except np.linalg.LinAlgError:
        mu, V = scipy.linalg.eigh(M, K + np.eye(N) * 1e-9 * np.trace(K) / N)
    order = np.argsort(-mu)
    mu, V = mu[order], V[:, order]
    ok = mu > 1e-14
    mu, V = mu[ok], V[:, ok]
    V = V / np.sqrt(mu)                                   # unit modal mass
    freqs = 1.0 / np.sqrt(mu) / (2 * np.pi)
    keep = freqs > 1.0
    n_free = int((~keep).sum())
    freqs, V = freqs[keep], V[:, keep]
    if n_modes is not None:
        freqs, V = freqs[:n_modes], V[:, :n_modes]

    # shaking the ground moves the rail block and the gantry together
    gamma = np.zeros((len(freqs), 3))
    for d in range(3):
        r = np.zeros(N)
        r[d] = 1.0
        if gantry is not None:
            r[6 + d] = 1.0
        gamma[:, d] = V.T @ (M @ r)

    eta = V[6 + ng:].T
    if not detail:      # frequencies and shapes only: all a fit needs, and several times quicker
        return Reduced(freqs, V[:6].T, V[6:12].T if gantry is not None else None, eta, gamma,
                       [], np.zeros((0, 0)), np.zeros((0, 0)), n_free, base.center)
    energy = []
    for j in range(len(freqs)):
        e: dict[str, float] = {}
        for s, b in zip(springs, rows):
            if s.name != "hold":
                e[s.name] = e.get(s.name, 0.0) + 0.5 * s.k * float(b @ V[:, j]) ** 2
        energy.append(e)
    body_energy = 0.5 * (eta ** 2 * base.lam) @ share
    n_joints = int(base.joint_of.max()) + 1 if has_joints else 0
    joint_energy = np.zeros((len(freqs), n_joints))
    if has_joints:
        np.add.at(joint_energy.T, base.joint_of, (0.5 * joint_scale * (eta @ base.joint_S) ** 2).T)
    return Reduced(freqs, V[:6].T, V[6:12].T if gantry is not None else None, eta, gamma,
                   energy, body_energy, joint_energy, n_free, base.center)
