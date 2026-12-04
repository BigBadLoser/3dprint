import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { api, apiBuffer } from './api';
import { b64 } from './format';
import type { Geometry, MeshPayload, Part, Results, Summary } from './types';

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
  partMeshes = new Map<number, THREE.Mesh>();
  geometryFor: string | null = null;
  partGeom = new Map<number, { v: Float32Array; t: Uint32Array }>();
  tab: 'setup' | 'results' = 'setup';
  playing = true;
  amp = 1;
  anim: { mesh: THREE.Mesh | null; base: Float32Array | null; shape: Float32Array | null; rigid: RigidMesh[]; t0: number; max: number; mode: number } =
    { mesh: null, base: null, shape: null, rigid: [], t0: performance.now(), max: 1, mode: 0 };
  onPick: (p: Part | null) => void = () => {};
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
    this.scene.add(this.camera, this.setupGroup, this.resultGroup, this.overlay);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(el);
    this.renderer.domElement.addEventListener('click', this.pick);
    this.raf = requestAnimationFrame(this.animate);
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.repaintObserver.disconnect();
    this.mq.removeEventListener('change', this.paint);
    this.renderer.domElement.removeEventListener('click', this.pick);
    clearGroup(this.setupGroup); clearGroup(this.resultGroup); clearGroup(this.overlay);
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

  frame(box: THREE.Box3) {
    const c = box.getCenter(new THREE.Vector3()), r = box.getSize(new THREE.Vector3()).length() / 2 || 50;
    this.controls.target.copy(c);
    this.camera.position.copy(c).add(new THREE.Vector3(-1.2, -1.6, 0.9).normalize().multiplyScalar(r * 3.2));
    this.camera.near = r / 50; this.camera.far = r * 40;
    this.camera.updateProjectionMatrix();
  }

  setTab(tab: 'setup' | 'results') {
    this.tab = tab;
    this.setupGroup.visible = this.overlay.visible = tab === 'setup';
    this.resultGroup.visible = tab === 'results';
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
    if (reframe && !box.isEmpty()) this.frame(box);
  }

  select(id: number | null) {
    for (const [pid, m] of this.partMeshes) {
      (m.material as THREE.MeshStandardMaterial).emissive?.set(pid === id ? 0x444400 : 0x000000);
    }
  }

  private pick = (ev: MouseEvent) => {
    if (this.tab !== 'setup') return;
    const r = this.renderer.domElement.getBoundingClientRect();
    const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1), this.camera);
    const hit = ray.intersectObjects(this.setupGroup.children.filter((m) => m.userData.part.role !== 'ignore'))[0];
    this.onPick(hit ? hit.object.userData.part : null);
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
