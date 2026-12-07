import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { api, apiBuffer } from './api';
import { b64, turbo } from './format';
import type { Axis, CfdReport, CfdStreams, Geometry, MeshPayload, Part, Results, Summary, Vec3 } from './types';

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const color = (name: string, fallback = '#888') => new THREE.Color(css(name) || fallback);

function clearGroup(g: THREE.Group) {
  for (const o of [...g.children]) {
    g.remove(o);
    o.traverse((c) => {
      const m = c as THREE.Mesh;
      m.geometry?.dispose();
      (m.material as THREE.Material | undefined)?.dispose?.();
    });
  }
}

export type ViewName = 'front' | 'back' | 'left' | 'right' | 'top' | 'bottom';
/** where the camera sits for each standard view (CAD coordinates: Z up, the front looks along +Y); top and bottom lean a hair so the up direction stays defined */
export const VIEW_DIR: Record<ViewName, Vec3> = {
  front: [0, -1, 0], back: [0, 1, 0], left: [-1, 0, 0], right: [1, 0, 0], top: [0, -1e-3, 1], bottom: [0, -1e-3, -1],
};
const ISO = new THREE.Vector3(-1.2, -1.6, 0.9).normalize();
const AXIS_INDEX: Record<Axis, number> = { x: 0, y: 1, z: 2 };
/** a section plane: cut across `axis` at `offset` mm from the nozzle, keeping the side the arrow points to (or the other, flipped) */
export interface Clip { axis: Axis; offset: number; flip: boolean }

type RigidMesh = THREE.Mesh & { userData: { rigid: Results['rigid'][number]; base: Float32Array } };

/** The 3D view: CAD parts by role in the setup tab, the animated mode shape in the results tab. */
export class Viewer {
  renderer: THREE.WebGLRenderer;
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(35, 1, 1, 5000);
  controls: OrbitControls;
  setupGroup = new THREE.Group();
  resultGroup = new THREE.Group();
  overlay = new THREE.Group();
  /** airflow tab: fan outlets, duct outlets with where they aim, the solved box */
  cfdGroup = new THREE.Group();
  private streamBox: THREE.Box3 | null = null;
  /** the solved air box, from the airflow setup report */
  private airBox: THREE.Box3 | null = null;
  /** the airflow view has not been framed on its content yet (it was built before the paths arrived) */
  private pendingFit = false;
  /** the point the section plane is measured from: the nozzle of what is shown */
  origin = new THREE.Vector3();
  private clip: Clip | null = null;
  private clipPlane = new THREE.Plane();
  /** parts the user has hidden (view only) */
  private hidden: ReadonlySet<number> = new Set();
  private selected: number | null = null;
  private selGroup = new THREE.Group();
  /** airflow tab: the air's paths, coloured by speed (one merged line geometry) */
  streamGroup = new THREE.Group();
  /** whether the paths are drawn: the parts are then fainter, so the paths inside the duct show */
  streamsShown = false;
  /** box round the solid parts, as last built (to size a shared camera distance) */
  bounds = new THREE.Box3();
  partMeshes = new Map<number, THREE.Mesh>();
  geometryFor: string | null = null;
  partGeom = new Map<number, { v: Float32Array; t: Uint32Array }>();
  tab: 'setup' | 'results' | 'cfd' = 'setup';
  playing = true;
  amp = 1;
  anim: { mesh: THREE.Mesh | null; base: Float32Array | null; shape: Float32Array | null; rigid: RigidMesh[]; t0: number; max: number; mode: number } =
    { mesh: null, base: null, shape: null, rigid: [], t0: performance.now(), max: 1, mode: 0 };
  onPick: (p: Part | null) => void = () => {};
  /** the part under the pointer (or null) with the pointer's place in the view; not called while dragging */
  onHover: (p: Part | null, x: number, y: number) => void = () => {};
  private raf = 0;
  private ro: ResizeObserver;
  private mq = matchMedia('(prefers-color-scheme: dark)');
  onTheme: () => void = () => {};
  private paint = () => { this.scene.background = color('--viewport', '#e9eaec'); this.onTheme(); };
  private geomLoading: Promise<void> | null = null;
  private geomLoadingFor: string | null = null;
  private repaintObserver: MutationObserver;

  constructor(private el: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.localClippingEnabled = true;
    this.renderer.setPixelRatio(window.devicePixelRatio);
    el.prepend(this.renderer.domElement);
    this.renderer.domElement.style.display = 'block';
    this.paint();
    // the page switches theme by a class on <html>; follow it
    this.repaintObserver = new MutationObserver(() => this.paint());
    this.repaintObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    this.mq.addEventListener('change', this.paint);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x555560, 2.2));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    this.camera.add(sun); sun.position.set(0.4, 0.6, 1);
    this.scene.add(this.camera, this.setupGroup, this.resultGroup, this.overlay, this.cfdGroup, this.streamGroup, this.selGroup);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(el);
    this.renderer.domElement.addEventListener('click', this.pick);
    this.renderer.domElement.addEventListener('pointermove', this.hoverMove);
    this.renderer.domElement.addEventListener('pointerleave', this.hoverEnd);
    this.renderer.domElement.addEventListener('pointerdown', this.hoverEnd);
    this.raf = requestAnimationFrame(this.animate);
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.repaintObserver.disconnect();
    this.mq.removeEventListener('change', this.paint);
    this.renderer.domElement.removeEventListener('click', this.pick);
    this.renderer.domElement.removeEventListener('pointermove', this.hoverMove);
    this.renderer.domElement.removeEventListener('pointerleave', this.hoverEnd);
    this.renderer.domElement.removeEventListener('pointerdown', this.hoverEnd);
    cancelAnimationFrame(this.hoverRaf);
    clearGroup(this.setupGroup); clearGroup(this.resultGroup); clearGroup(this.overlay); clearGroup(this.cfdGroup); clearGroup(this.streamGroup);
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }

  resize() {
    const w = this.el.clientWidth, h = this.el.clientHeight;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / Math.max(h, 1);
    this.camera.updateProjectionMatrix();
  }

  /** How far from its centre a camera looking along `dir` (from the target towards the camera) must sit for `box` to fill the view. */
  fitDistance(box: THREE.Box3, dir: THREE.Vector3) {
    const d = dir.clone().normalize(), c = box.getCenter(new THREE.Vector3());
    const right = new THREE.Vector3().crossVectors(this.camera.up, d);
    if (right.lengthSq() < 1e-8) right.set(1, 0, 0);
    right.normalize();
    const up = new THREE.Vector3().crossVectors(d, right);
    let w = 0, h = 0, z = 0;
    for (let i = 0; i < 8; i++) {
      const p = new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z).sub(c);
      w = Math.max(w, Math.abs(p.dot(right))); h = Math.max(h, Math.abs(p.dot(up))); z = Math.max(z, p.dot(d));
    }
    const tv = Math.tan(THREE.MathUtils.degToRad(this.camera.fov) / 2), aspect = this.el.clientWidth / Math.max(this.el.clientHeight, 1) || 1;
    return Math.max(h / tv, w / (tv * aspect)) * 1.08 + z;
  }

  /** put the camera `dist` away from `target` along `dir`, with clip planes to suit the size */
  private place(target: THREE.Vector3, dir: THREE.Vector3, dist: number, r: number) {
    this.controls.target.copy(target);
    this.camera.position.copy(target).addScaledVector(dir.clone().normalize(), dist);
    this.camera.near = Math.max(r / 50, 0.05); this.camera.far = (dist + r) * 10;
    this.camera.updateProjectionMatrix();
    this.controls.update();
  }

  /** frame `box` from `dir` (default: the usual three-quarter view) */
  frame(box: THREE.Box3, dir: THREE.Vector3 = ISO) {
    const r = box.getSize(new THREE.Vector3()).length() / 2 || 50;
    this.place(box.getCenter(new THREE.Vector3()), dir, this.fitDistance(box, dir), r);
  }

  /** what the current tab is about: the air paths (else the solved box) in the airflow tab, the toolhead elsewhere */
  fitBox(): THREE.Box3 {
    if (this.tab === 'cfd') {
      const b = this.streamBox ?? this.airBox;
      if (b && !b.isEmpty()) return b;
    }
    return this.bounds;
  }

  /** frame what the tab is about, keeping the viewing direction */
  fit(dir?: THREE.Vector3) {
    const box = this.fitBox();
    if (box.isEmpty()) return;
    if (this.tab === 'cfd' && (this.streamBox || this.airBox)) this.pendingFit = false;
    this.frame(box, dir ?? this.camera.position.clone().sub(this.controls.target));
  }

  /** a standard view: same target and distance, new direction */
  view(name: ViewName) {
    const t = this.controls.target, dist = this.camera.position.distanceTo(t);
    this.camera.position.copy(t).addScaledVector(new THREE.Vector3(...VIEW_DIR[name]).normalize(), dist);
    this.controls.update();
  }

  /** look at `target` from `offset` away (used to line two views up) */
  look(target: THREE.Vector3, offset: THREE.Vector3, near: number, far: number) {
    this.controls.target.copy(target);
    this.camera.position.copy(target).add(offset);
    this.camera.near = near; this.camera.far = far;
    this.camera.updateProjectionMatrix();
    this.controls.update();
  }

  setTab(tab: 'setup' | 'results' | 'cfd') {
    const was = this.tab;
    this.tab = tab;
    this.setupGroup.visible = tab !== 'results';
    this.overlay.visible = tab === 'setup';
    this.cfdGroup.visible = tab === 'cfd';
    this.streamGroup.visible = tab === 'cfd';
    this.resultGroup.visible = tab === 'results';
    this.selGroup.visible = tab !== 'results';
    this.seeThrough(tab === 'cfd');
    // the airflow view is about the ducts, the others about the toolhead
    if (was !== tab && (tab === 'cfd' || was === 'cfd')) this.fit();
  }

  /** Cut the parts by a plane (null: no cut). Cut faces stay open, so the parts are drawn double-sided to show the inside walls; the air paths and markers are not cut. */
  setClip(c: Clip | null) {
    this.clip = c;
    this.updateClipPlane();
    this.applyClip();
  }

  private updateClipPlane() {
    const c = this.clip;
    if (!c) return;
    const i = AXIS_INDEX[c.axis], at = this.origin.getComponent(i) + c.offset, n = new THREE.Vector3();
    n.setComponent(i, c.flip ? -1 : 1);
    this.clipPlane.set(n, c.flip ? at : -at);
  }

  private applyClip() {
    const on = !!this.clip;
    for (const g of [this.setupGroup, this.resultGroup]) {
      g.traverse((o) => {
        const m = (o as THREE.Mesh).material as THREE.Material | undefined;
        if (!m || !(o as THREE.Mesh).isMesh) return;
        m.clippingPlanes = on ? [this.clipPlane] : null;
        m.side = on ? THREE.DoubleSide : THREE.FrontSide;
        m.needsUpdate = true;
      });
    }
  }

  /** hide these parts (view only) */
  setHidden(ids: ReadonlySet<number>) {
    this.hidden = ids;
    this.select(this.selected);
  }

  /** parts faded in the airflow tab, so the fans, outlets and arrows inside show */
  private seeThrough(on: boolean) {
    for (const m of this.partMeshes.values()) {
      const mat = m.material as THREE.MeshStandardMaterial, ghost = m.userData.part.role === 'ignore';
      // parts the airflow leaves out (unused alternates, the frame) are not drawn there: a CPAP duct shown
      // next to the blower ducts makes the air's paths look wrong
      let far = false;
      if (on && this.streamBox) {
        // with the air's paths shown, only the parts they pass: the rest of the toolhead hides the ducts
        if (!m.geometry.boundingBox) m.geometry.computeBoundingBox();
        far = !this.streamBox.intersectsBox(m.geometry.boundingBox!.clone().applyMatrix4(m.matrixWorld));
      }
      m.visible = !(on && (ghost || far || m.userData.part.role === 'ground')) && !this.hidden.has(m.userData.part.id);
      mat.transparent = on || ghost;
      mat.opacity = ghost ? 0.12 : on ? (this.streamsShown ? 0.22 : 0.28) : 1;
      mat.depthWrite = !(on || ghost);
      // a selected part stands out: solid and bright, with everything else faded so it shows through them
      const sel = this.selected != null && m.userData.part.id === this.selected;
      if (sel) {
        m.visible = !this.hidden.has(m.userData.part.id); mat.transparent = false; mat.opacity = 1; mat.depthWrite = true;
      } else if (this.selected != null && !on) {
        mat.transparent = true; mat.opacity = ghost ? 0.05 : 0.22; mat.depthWrite = false;
      }
      mat.emissive?.set(sel ? 0xff6a00 : 0x000000);
      mat.emissiveIntensity = sel ? 0.85 : 1;
      m.renderOrder = sel ? 5 : 0;
      mat.needsUpdate = true;
    }
    this.applyClip();
  }

  /** The air's paths as one set of line segments with a colour per vertex (speed on the turbo scale, 0 to `scale`, by default the paths' own max_speed); null or hidden clears them. */
  buildStreams(st: CfdStreams | null, show: boolean, scale?: number) {
    clearGroup(this.streamGroup);
    this.streamsShown = !!st && show;
    this.streamBox = null;
    if (st && show) {
      const box = new THREE.Box3();
      for (const l of st.lines) for (const p of l.points) box.expandByPoint(new THREE.Vector3(p[0], p[1], p[2]));
      if (!box.isEmpty()) this.streamBox = box.expandByScalar(2);
    }
    this.seeThrough(this.tab === 'cfd');
    if (this.pendingFit && this.tab === 'cfd' && this.streamBox) this.fit();
    if (!st || !show) return;
    let n = 0;
    for (const l of st.lines) n += Math.max(0, l.points.length - 1);
    const pos = new Float32Array(n * 6), col = new Float32Array(n * 6), top = scale || st.max_speed || 1;
    let k = 0;
    for (const l of st.lines) {
      for (let i = 0; i + 1 < l.points.length; i++) {
        for (const j of [i, i + 1]) {
          const p = l.points[j], [r, g, b] = turbo((l.speed[j] ?? 0) / top);
          pos.set(p, 3 * k); col[3 * k] = r; col[3 * k + 1] = g; col[3 * k + 2] = b;
          k++;
        }
      }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.BufferAttribute(col, 3));
    const lines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true, depthTest: false, transparent: true }));
    lines.renderOrder = 11;
    lines.frustumCulled = false;
    this.streamGroup.add(lines);
  }

  /** Fan outlets (arrows into the duct), duct outlets (arrows out, a line to where they meet the bed), the solved box and seals. */
  buildCfd(rep: CfdReport | null) {
    clearGroup(this.cfdGroup);
    this.airBox = null;
    if (!rep) return;
    if (rep.box_corners?.length === 8) this.airBox = new THREE.Box3().setFromPoints(rep.box_corners.map((p) => new THREE.Vector3(p[0], p[1], p[2])));
    if (this.pendingFit && this.tab === 'cfd' && !this.streamBox) this.fit();
    const V = (p: number[]) => new THREE.Vector3(p[0], p[1], p[2]);
    const onTop = (o: THREE.Object3D) => {
      o.traverse((c) => {
        const m = (c as THREE.Mesh).material as THREE.Material | undefined;
        if (m) { m.depthTest = false; m.transparent = true; }
        c.renderOrder = 12;
      });
      this.cfdGroup.add(o);
    };
    const arrow = (from: number[], dir: number[], len: number, c: THREE.Color) =>
      onTop(new THREE.ArrowHelper(V(dir).normalize(), V(from), len, c, Math.min(4, len * 0.35), Math.min(2.6, len * 0.22)));
    const fanC = color('--series-1'), outC = color('--series-2'), boxC = color('--muted-foreground', '#888'), sealC = color('--role-fastener');
    for (const f of rep.fans) arrow(f.centre, f.normal, 12, fanC);
    for (const o of rep.outlets) {
      const len = Math.max(4, Math.min(12, Math.sqrt(o.area_mm2) * 1.5));
      arrow(o.centre, o.normal, len, outC);
      if (o.aim.every((x) => x != null)) {
        // a shallow outlet aims far away: draw at most 40 mm of the line
        const a = V(o.centre), b = V(o.aim as number[]), far = a.distanceTo(b) > 40;
        if (far) b.copy(a).add(V(o.normal).normalize().multiplyScalar(40));
        const g = new THREE.BufferGeometry().setFromPoints([a, b]);
        const l = new THREE.Line(g, new THREE.LineDashedMaterial({ color: outC, dashSize: 1.5, gapSize: 1 }));
        l.computeLineDistances();
        onTop(l);
        if (!far) {
          const dot = new THREE.Mesh(new THREE.SphereGeometry(0.8, 10, 8), new THREE.MeshBasicMaterial({ color: outC }));
          dot.position.copy(b);
          onTop(dot);
        }
      }
    }
    const box = (c: Vec3[], col: THREE.Color) => {
      // corners ordered x, y, z with z fastest: edges join corners one index bit apart
      const pts: THREE.Vector3[] = [];
      for (let i = 0; i < 8; i++) for (const b of [1, 2, 4]) if (!(i & b)) pts.push(V(c[i]), V(c[i | b]));
      onTop(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: col, opacity: 0.8 })));
    };
    if (rep.box_corners?.length === 8) box(rep.box_corners, boxC);
    for (const [lo, hi] of rep.seals || []) {
      const c: Vec3[] = [];
      for (const x of [lo[0], hi[0]]) for (const y of [lo[1], hi[1]]) for (const z of [lo[2], hi[2]]) c.push([x, y, z]);
      box(c, sealC);
    }
  }

  clear() {
    clearGroup(this.setupGroup); clearGroup(this.overlay); clearGroup(this.resultGroup);
    this.partMeshes.clear();
    this.anim.mesh = null; this.anim.rigid = []; this.anim.shape = null;
  }

  loadGeometry(id: string): Promise<void> {
    if (this.geometryFor === id) return Promise.resolve();
    if (this.geomLoadingFor === id && this.geomLoading) return this.geomLoading;
    this.geomLoadingFor = id;
    this.geomLoading = api<Geometry>(`projects/${id}/geometry`).then((g) => {
      if (this.geomLoadingFor !== id) return;
      this.partGeom = new Map(g.parts.map((p) => [p.id, { v: b64(p.v, Float32Array), t: b64(p.t, Uint32Array) }]));
      this.geometryFor = id;
    }).finally(() => { if (this.geomLoadingFor === id) this.geomLoading = null; });
    return this.geomLoading;
  }

  partGeometry(id: number) {
    const g = this.partGeom.get(id);
    if (!g || !g.t.length) return null;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(g.v, 3));
    geo.setIndex(new THREE.BufferAttribute(g.t, 1));
    geo.computeVertexNormals();
    return geo;
  }

  buildSetup(s: Summary | null, reframe: boolean) {
    clearGroup(this.setupGroup); clearGroup(this.overlay); this.partMeshes.clear();
    if (!s) return;
    const box = new THREE.Box3();
    for (const p of s.parts) {
      if (p.role === 'ground') continue;   // rails and frame are far bigger than the toolhead
      const geo = this.partGeometry(p.id);
      if (!geo) continue;
      const ghost = p.role === 'ignore';
      const mat = new THREE.MeshStandardMaterial({
        color: color(`--role-${p.role}`), roughness: 0.75, metalness: 0.05,
        transparent: ghost, opacity: ghost ? 0.12 : 1, depthWrite: !ghost,
      });
      const m = new THREE.Mesh(geo, mat);
      m.userData.part = p;
      this.setupGroup.add(m); this.partMeshes.set(p.id, m);
      if (!ghost) { geo.computeBoundingBox(); box.union(geo.boundingBox!); }
    }
    // detected features, drawn on top of the parts
    const line = (a: number[], b: number[], c: THREE.Color) => {
      const g = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...a), new THREE.Vector3(...b)]);
      const l = new THREE.Line(g, new THREE.LineBasicMaterial({ color: c, depthTest: false }));
      l.renderOrder = 10; this.overlay.add(l);
    };
    const marker = (geo: THREE.BufferGeometry, p: number[], c: THREE.Color | number) => {
      const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: c, depthTest: false }));
      m.position.set(p[0], p[1], p[2]); m.renderOrder = 11; this.overlay.add(m);
    };
    const red = color('--role-fastener');
    for (const f of s.fasteners) line(f.head, f.tip, red);
    marker(new THREE.SphereGeometry(1.6, 16, 12), s.nozzle, color('--marker-nozzle', '#ffd400'));
    if (s.frame) {
      const o = s.frame.origin, a = s.frame.axis, L = 60;
      line(o.map((x, i) => x - a[i] * L), o.map((x, i) => x + a[i] * L), color('--role-carriage'));
      marker(new THREE.SphereGeometry(1.6, 16, 12), o, color('--role-carriage'));
    }
    if (s.sensor?.point) marker(new THREE.BoxGeometry(3.2, 3.2, 3.2), s.sensor.point, color('--marker-sensor', '#a347e0'));
    this.bounds = box;
    this.origin.set(s.nozzle[0], s.nozzle[1], s.nozzle[2]);
    this.updateClipPlane();
    this.seeThrough(this.tab === 'cfd');
    if (reframe && !box.isEmpty()) {
      this.pendingFit = this.tab === 'cfd';
      this.frame(this.fitBox());
    }
  }

  select(id: number | null) {
    this.selected = id;
    clearGroup(this.selGroup);
    const m = id == null ? undefined : this.partMeshes.get(id);
    if (m && !this.hidden.has(id!)) {
      // its edges drawn over everything, so a part buried inside the toolhead is still found
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry, 25),
        new THREE.LineBasicMaterial({ color: 0xff3d00, depthTest: false, transparent: true }));
      edges.renderOrder = 20;
      this.selGroup.add(edges);
    }
    this.seeThrough(this.tab === 'cfd');
  }

  /** the part under a screen point: drawn parts only (not hidden, not cut away), nearest first */
  private partAt(clientX: number, clientY: number): Part | null {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1), this.camera);
    const drawn = this.setupGroup.children.filter((m) => m.visible && m.userData.part.role !== 'ignore');
    const cut = this.clip ? this.clipPlane : null;
    const hit = ray.intersectObjects(drawn).find((h) => !cut || cut.distanceToPoint(h.point) >= 0);
    return hit ? hit.object.userData.part : null;
  }

  private pick = (ev: MouseEvent) => {
    if (this.tab === 'results') return;
    this.onPick(this.partAt(ev.clientX, ev.clientY));
  };

  private hoverRaf = 0;
  private hoverAt: PointerEvent | null = null;
  private hoverEnd = () => {
    cancelAnimationFrame(this.hoverRaf); this.hoverRaf = 0; this.hoverAt = null;
    this.onHover(null, 0, 0);
  };
  /** at most one look-up per frame, and none while a button is down (orbiting) */
  private hoverMove = (ev: PointerEvent) => {
    if (ev.buttons || this.tab === 'results') { if (this.hoverAt || this.hoverRaf) this.hoverEnd(); return; }
    this.hoverAt = ev;
    if (this.hoverRaf) return;
    this.hoverRaf = requestAnimationFrame(() => {
      this.hoverRaf = 0;
      const e = this.hoverAt;
      if (!e) return;
      const r = this.renderer.domElement.getBoundingClientRect();
      this.onHover(this.partAt(e.clientX, e.clientY), e.clientX - r.left, e.clientY - r.top);
    });
  };

  async buildResults(id: string, res: Results | null) {
    clearGroup(this.resultGroup);
    this.anim.mesh = null; this.anim.rigid = []; this.anim.shape = null;
    if (!res) return;
    const m = await api<MeshPayload>(`projects/${id}/mesh`);
    const nodes = b64(m.nodes, Float32Array), tris = b64(m.tris, Uint32Array);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(nodes), 3));
    geo.setAttribute('color', new THREE.BufferAttribute(new Float32Array(nodes.length), 3));
    geo.setIndex(new THREE.BufferAttribute(tris, 1));
    geo.computeVertexNormals();
    this.anim.mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.8, flatShading: true }));
    this.anim.base = nodes;
    this.resultGroup.add(this.anim.mesh);
    this.applyClip();
    for (const r of res.rigid) {
      for (const pid of r.part_ids) {
        const g = this.partGeometry(pid);
        if (!g) continue;
        const mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: 0x9a9a9a, roughness: 0.6, metalness: 0.3 })) as unknown as RigidMesh;
        mesh.userData = { rigid: r, base: new Float32Array(this.partGeom.get(pid)!.v) };
        mesh.geometry = g.clone();
        this.resultGroup.add(mesh); this.anim.rigid.push(mesh);
      }
    }
    this.applyClip();
  }

  async showMode(id: string, res: Results, k: number) {
    if (!this.anim.mesh) return;
    const shape = new Float32Array(await apiBuffer(`projects/${id}/mode/${k}`));
    if (!this.anim.mesh) return;
    // colour by how much each point moves: one hue, light to dark
    const n = shape.length / 3, mag = new Float32Array(n);
    let max = 0;
    for (let i = 0; i < n; i++) {
      mag[i] = Math.hypot(shape[3 * i], shape[3 * i + 1], shape[3 * i + 2]);
      if (mag[i] > max) max = mag[i];
    }
    for (const body of res.rigid) max = Math.max(max, Math.hypot(...body.translation[k]));
    this.anim.max = max || 1;
    const lo = new THREE.Color('#cfe1f7'), hi = new THREE.Color('#0d366b'), c = new THREE.Color();
    const col = this.anim.mesh.geometry.attributes.color as THREE.BufferAttribute;
    for (let i = 0; i < n; i++) { c.lerpColors(lo, hi, mag[i] / this.anim.max); col.setXYZ(i, c.r, c.g, c.b); }
    col.needsUpdate = true;
    this.anim.shape = shape;
    this.anim.mode = k;
    this.anim.t0 = performance.now();
  }

  private animate = (now: number) => {
    this.raf = requestAnimationFrame(this.animate);
    this.controls.update();
    const a = this.anim;
    if (this.tab === 'results' && a.mesh && a.shape && a.base) {
      const phase = this.playing ? Math.sin((now - a.t0) / 1000 * Math.PI * 1.6) : 1;
      const s = phase * this.amp * 8 / a.max;   // peak travel of about 8 mm on screen
      const pos = a.mesh.geometry.attributes.position as THREE.BufferAttribute, arr = pos.array as Float32Array;
      for (let i = 0; i < arr.length; i++) arr[i] = a.base[i] + s * a.shape[i];
      pos.needsUpdate = true;
      for (const m of a.rigid) {
        const { rigid, base } = m.userData, t = rigid.translation[a.mode], w = rigid.rotation[a.mode], c = rigid.center;
        const p = (m.geometry.attributes.position as THREE.BufferAttribute).array as Float32Array;
        for (let i = 0; i < p.length; i += 3) {
          const x = base[i] - c[0], y = base[i + 1] - c[1], z = base[i + 2] - c[2];
          p[i] = base[i] + s * (t[0] + w[1] * z - w[2] * y);
          p[i + 1] = base[i + 1] + s * (t[1] + w[2] * x - w[0] * z);
          p[i + 2] = base[i + 2] + s * (t[2] + w[0] * y - w[1] * x);
        }
        m.geometry.attributes.position.needsUpdate = true;
      }
    }
    this.renderer.render(this.scene, this.camera);
  };
}

/**
 * Two views of two toolheads that move together: whatever one camera does (orbit, zoom, pan) the other does
 * the same, each measured from its own nozzle, so the nozzles stay at the same place on screen.
 * Both start at the same distance, wide enough for the bigger of the two, and centred on what they show. Returns `frame` (re-centre, keeping or setting the viewing direction) and the undo.
 */
export function linkViews(a: Viewer, b: Viewer, na: Vec3, nb: Vec3) {
  const A = new THREE.Vector3(...na), B = new THREE.Vector3(...nb);
  /** both views look at the same spot measured from their nozzle, at the same distance: the one that centres what both show */
  const frame = (dir?: THREE.Vector3) => {
    const ba = a.fitBox(), bb = b.fitBox();
    if (ba.isEmpty() || bb.isEmpty()) return;
    const u = ba.clone().translate(A.clone().negate()).union(bb.clone().translate(B.clone().negate()));
    const d = dir ?? a.camera.position.clone().sub(a.controls.target);
    const dist = a.fitDistance(u, d), t = u.getCenter(new THREE.Vector3()), r = u.getSize(new THREE.Vector3()).length() / 2 || 20;
    const offset = d.clone().normalize().multiplyScalar(dist);
    a.look(A.clone().add(t), offset, Math.max(r / 50, 0.05), (dist + r) * 10);
    b.look(B.clone().add(t), offset, Math.max(r / 50, 0.05), (dist + r) * 10);
  };
  frame(ISO);
  let busy = false;
  const follow = (from: Viewer, to: Viewer, nf: THREE.Vector3, nt: THREE.Vector3) => () => {
    if (busy) return;
    busy = true;
    const off = from.camera.position.clone().sub(from.controls.target);
    to.look(from.controls.target.clone().sub(nf).add(nt), off, from.camera.near, from.camera.far);
    busy = false;
  };
  const ab = follow(a, b, A, B), ba = follow(b, a, B, A);
  a.controls.addEventListener('change', ab);
  b.controls.addEventListener('change', ba);
  return { frame, unlink: () => { a.controls.removeEventListener('change', ab); b.controls.removeEventListener('change', ba); } };
}
