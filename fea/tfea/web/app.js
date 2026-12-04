import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';

const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const ROLES = ['mesh', 'rigid', 'mass', 'fastener', 'carriage', 'ground', 'ignore'];
const ROLE_LABEL = {
  mesh: 'Structural (meshed)', rigid: 'Rigid component', mass: 'Mass only', fastener: 'Screws',
  carriage: 'Rail block', ground: 'Rail / frame', ignore: 'Ignored',
};
const PARAMS = [
  ['printed_fill', 'How solid the prints are (0.8 = 4 walls, 40 % infill)'],
  ['printed_E', 'Printed part modulus, as meshed (MPa)'],
  ['printed_density', 'Printed part density, as meshed (g/cm³)'],
  ['belt_width', 'Belt width (mm)'],
  ['k_belt', 'Belt stiffness at the toolhead (N/mm)'],
  ['k_rail_radial', 'Rail block stiffness, into rail (N/mm)'],
  ['k_rail_lateral', 'Rail block stiffness, across rail (N/mm)'],
  ['beam_span', 'X beam span (mm)'],
  ['gantry_extra_mass_g', 'Gantry mass besides beam and rail (g)'],
  ['clamp_cone_deg', 'Screw grip spread (°, 0 = under the head only, 30 = ideal joint)'],
  ['damping', 'Damping ratio'],
  ['mesh_size', 'Mesh size (mm)'],
  ['n_modes', 'Number of modes'],
];
// values worked out from the assembly or from data sheets are shown as placeholders
const FILAMENTS = ['ASA', 'ABS', 'PETG', 'PLA', 'PC'];

const state = {
  projects: [], id: null, compareId: null, summary: null, setup: null, results: null, compare: null,
  tab: 'setup', mode: 0, playing: true, selected: null, lastState: null,
};

// ---------------------------------------------------------------- api
async function api(path, opts) {
  const r = await fetch('/api/' + path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || r.statusText);
  return body;
}
function toast(msg) {
  const t = $('toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, 5000);
}
const b64 = (s, T) => {
  const bin = atob(s), u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return new T(u8.buffer);
};
const fmt = (x, d = 1) => Number(x).toFixed(d);
const axisName = (v) => ['X', 'Y', 'Z'][v.findIndex((x) => Math.abs(x) > 0.9)] || `(${v.map((x) => fmt(x, 2)).join(', ')})`;

// ---------------------------------------------------------------- 3D scene
const view = (() => {
  const el = $('viewport');
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  el.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const paint = () => { scene.background = new THREE.Color(css('--viewport') || '#e9eaec'); };
  paint();
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', paint);
  const camera = new THREE.PerspectiveCamera(35, 1, 1, 5000);
  camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, renderer.domElement);
  scene.add(new THREE.HemisphereLight(0xffffff, 0x555560, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  camera.add(sun); sun.position.set(0.4, 0.6, 1); scene.add(camera);
  const setupGroup = new THREE.Group(), resultGroup = new THREE.Group(), overlay = new THREE.Group();
  scene.add(setupGroup, resultGroup, overlay);
  const resize = () => {
    const w = el.clientWidth, h = el.clientHeight;
    renderer.setSize(w, h); camera.aspect = w / Math.max(h, 1); camera.updateProjectionMatrix();
  };
  new ResizeObserver(resize).observe(el);
  const frame = (box) => {
    const c = box.getCenter(new THREE.Vector3()), r = box.getSize(new THREE.Vector3()).length() / 2 || 50;
    controls.target.copy(c);
    camera.position.copy(c).add(new THREE.Vector3(-1.2, -1.6, 0.9).normalize().multiplyScalar(r * 3.2));
    camera.near = r / 50; camera.far = r * 40; camera.updateProjectionMatrix();
  };
  return { el, renderer, scene, camera, controls, setupGroup, resultGroup, overlay, frame, resize };
})();

function clearGroup(g) {
  for (const o of [...g.children]) {
    g.remove(o);
    o.traverse?.((c) => { c.geometry?.dispose(); c.material?.dispose?.(); });
  }
}

const partMeshes = new Map();   // part id -> THREE.Mesh (setup view)
let geometryFor = null;         // project id the cached CAD geometry belongs to
let partGeom = new Map();       // part id -> {v, t}

async function loadGeometry() {
  if (geometryFor === state.id) return;
  const g = await api(`projects/${state.id}/geometry`);
  partGeom = new Map(g.parts.map((p) => [p.id, { v: b64(p.v, Float32Array), t: b64(p.t, Uint32Array) }]));
  geometryFor = state.id;
}

function partGeometry(id) {
  const g = partGeom.get(id);
  if (!g || !g.t.length) return null;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(g.v, 3));
  geo.setIndex(new THREE.BufferAttribute(g.t, 1));
  geo.computeVertexNormals();
  return geo;
}

function roleColor(role) { return new THREE.Color(css(`--role-${role}`) || '#888'); }

function buildSetupScene(reframe) {
  clearGroup(view.setupGroup); clearGroup(view.overlay); partMeshes.clear();
  const s = state.summary;
  if (!s) return;
  const box = new THREE.Box3();
  for (const p of s.parts) {
    if (p.role === 'ground') continue;   // rails and frame are far bigger than the toolhead
    const geo = partGeometry(p.id);
    if (!geo) continue;
    const ghost = p.role === 'ignore';
    const mat = new THREE.MeshStandardMaterial({
      color: roleColor(p.role), roughness: 0.75, metalness: 0.05,
      transparent: ghost, opacity: ghost ? 0.12 : 1, depthWrite: !ghost,
    });
    const m = new THREE.Mesh(geo, mat);
    m.userData.part = p;
    view.setupGroup.add(m); partMeshes.set(p.id, m);
    if (!ghost) { geo.computeBoundingBox(); box.union(geo.boundingBox); }
  }
  // detected features
  const line = (a, b, color) => {
    const g = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...a), new THREE.Vector3(...b)]);
    const l = new THREE.Line(g, new THREE.LineBasicMaterial({ color, depthTest: false }));
    l.renderOrder = 10; view.overlay.add(l);
  };
  const red = roleColor('fastener');
  for (const f of s.fasteners) line(f.head, f.tip, red);
  const ball = (p, r, color) => {
    const m = new THREE.Mesh(new THREE.SphereGeometry(r, 16, 12), new THREE.MeshBasicMaterial({ color, depthTest: false }));
    m.position.set(...p); m.renderOrder = 11; view.overlay.add(m);
  };
  ball(s.nozzle, 1.6, 0xffd400);
  if (s.frame) {
    const o = s.frame.origin, a = s.frame.axis, L = 60;
    line(o.map((x, i) => x - a[i] * L), o.map((x, i) => x + a[i] * L), roleColor('carriage'));
    ball(o, 1.6, roleColor('carriage'));
  }
  if (reframe && !box.isEmpty()) view.frame(box);
  applySelection();
  $('legend').innerHTML = ROLES.filter((r) => r !== 'ground' && s.parts.some((p) => p.role === r))
    .map((r) => `<div><span class="swatch" style="background:var(--role-${r})"></span>${ROLE_LABEL[r]}</div>`).join('')
    + '<div><span class="swatch" style="background:#ffd400;border-radius:50%"></span>Nozzle</div>';
}

function applySelection() {
  for (const [id, m] of partMeshes) {
    m.material.emissive?.set(id === state.selected ? 0x444400 : 0x000000);
  }
  document.querySelectorAll('.part').forEach((el) => el.classList.toggle('sel', Number(el.dataset.id) === state.selected));
}

// picking in the setup view
view.renderer.domElement.addEventListener('click', (ev) => {
  if (state.tab !== 'setup') return;
  const r = view.renderer.domElement.getBoundingClientRect();
  const ray = new THREE.Raycaster();
  ray.setFromCamera(new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1), view.camera);
  const hit = ray.intersectObjects(view.setupGroup.children.filter((m) => m.userData.part.role !== 'ignore'))[0];
  state.selected = hit ? hit.object.userData.part.id : null;
  applySelection();
  if (hit) {
    const p = hit.object.userData.part;
    $('hint').textContent = `${p.name} · ${ROLE_LABEL[p.role]} · ${fmt(p.mass_g)} g · ${p.reason}`;
    const row = document.querySelector(`.part[data-id="${p.id}"]`);
    if (row) { row.closest('details').open = true; row.scrollIntoView({ block: 'nearest' }); }
  } else $('hint').textContent = '';
});

// ---------------------------------------------------------------- results scene
const anim = { mesh: null, base: null, shape: null, rigid: [], t0: performance.now(), amp: 1 };

async function buildResultScene() {
  clearGroup(view.resultGroup);
  anim.mesh = null; anim.rigid = [];
  const res = state.results;
  if (!res) return;
  const m = await api(`projects/${state.id}/mesh`);
  const nodes = b64(m.nodes, Float32Array), tris = b64(m.tris, Uint32Array);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(nodes), 3));
  geo.setAttribute('color', new THREE.BufferAttribute(new Float32Array(nodes.length), 3));
  geo.setIndex(new THREE.BufferAttribute(tris, 1));
  geo.computeVertexNormals();
  anim.mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.8, flatShading: true }));
  anim.base = nodes;
  view.resultGroup.add(anim.mesh);
  for (const r of res.rigid) {
    for (const id of r.part_ids) {
      const g = partGeometry(id);
      if (!g) continue;
      const mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: 0x9a9a9a, roughness: 0.6, metalness: 0.3 }));
      mesh.userData = { rigid: r, base: new Float32Array(partGeom.get(id).v) };
      mesh.geometry = g.clone();
      view.resultGroup.add(mesh); anim.rigid.push(mesh);
    }
  }
  await selectMode(Math.min(state.mode, res.modes.length - 1));
}

async function selectMode(k) {
  state.mode = k;
  const buf = await (await fetch(`/api/projects/${state.id}/mode/${k}`)).arrayBuffer();
  anim.shape = new Float32Array(buf);
  // colour by how much each point moves: one hue, light to dark
  const n = anim.shape.length / 3, mag = new Float32Array(n);
  let max = 0;
  for (let i = 0; i < n; i++) {
    mag[i] = Math.hypot(anim.shape[3 * i], anim.shape[3 * i + 1], anim.shape[3 * i + 2]);
    if (mag[i] > max) max = mag[i];
  }
  const r = state.results.rigid;
  for (const body of r) max = Math.max(max, Math.hypot(...body.translation[k]));
  anim.max = max || 1;
  const lo = new THREE.Color('#cfe1f7'), hi = new THREE.Color('#0d366b'), c = new THREE.Color();
  const col = anim.mesh.geometry.attributes.color;
  for (let i = 0; i < n; i++) { c.lerpColors(lo, hi, mag[i] / anim.max); col.setXYZ(i, c.r, c.g, c.b); }
  col.needsUpdate = true;
  anim.t0 = performance.now();
  renderModes();
  const mode = state.results.modes[k];
  $('hint').textContent = `Mode ${mode.index}: ${fmt(mode.freq_hz)} Hz — motion exaggerated`;
}

function animate(now) {
  requestAnimationFrame(animate);
  view.controls.update();
  if (state.tab === 'results' && anim.mesh && anim.shape) {
    const phase = state.playing ? Math.sin((now - anim.t0) / 1000 * Math.PI * 1.6) : 1;
    const s = phase * anim.amp * 8 / anim.max;   // peak travel of about 8 mm on screen
    const pos = anim.mesh.geometry.attributes.position, a = pos.array;
    for (let i = 0; i < a.length; i++) a[i] = anim.base[i] + s * anim.shape[i];
    pos.needsUpdate = true;
    for (const m of anim.rigid) {
      const { rigid, base } = m.userData, t = rigid.translation[state.mode], w = rigid.rotation[state.mode], c = rigid.center;
      const p = m.geometry.attributes.position.array;
      for (let i = 0; i < p.length; i += 3) {
        const x = base[i] - c[0], y = base[i + 1] - c[1], z = base[i + 2] - c[2];
        p[i] = base[i] + s * (t[0] + w[1] * z - w[2] * y);
        p[i + 1] = base[i + 1] + s * (t[1] + w[2] * x - w[0] * z);
        p[i + 2] = base[i + 2] + s * (t[2] + w[0] * y - w[1] * x);
      }
      m.geometry.attributes.position.needsUpdate = true;
    }
  }
  view.renderer.render(view.scene, view.camera);
}

// ---------------------------------------------------------------- panels
function renderProjects() {
  const opt = (p) => `<option value="${p.id}">${escapeHtml(p.name || p.id)}</option>`;
  $('project').innerHTML = state.projects.map(opt).join('');
  $('project').value = state.id || '';
  $('compare').innerHTML = '<option value="">—</option>' +
    state.projects.filter((p) => p.id !== state.id && p.has_results).map(opt).join('');
  $('compare').value = state.compareId || '';
  $('empty').hidden = state.projects.length > 0;
  $('work').hidden = state.projects.length === 0;
  if (!$('work').hidden) view.resize();
}
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function renderParts() {
  const s = state.summary, box = $('parts');
  if (!s) { box.innerHTML = ''; return; }
  const q = $('filter').value.trim().toLowerCase();
  const open = new Set([...box.querySelectorAll('details[open]')].map((d) => d.dataset.role));
  const first = box.children.length === 0;
  box.innerHTML = ROLES.map((role) => {
    const all = s.parts.filter((p) => p.role === role);
    const rows = all.filter((p) => !q || p.name.toLowerCase().includes(q));
    if (!all.length) return '';
    const mass = all.reduce((a, p) => a + p.mass_g, 0);
    const isOpen = q ? rows.length > 0 : (first ? (role === 'mesh' || role === 'rigid') : open.has(role));
    return `<details class="group" data-role="${role}" ${isOpen ? 'open' : ''}>
      <summary><span class="swatch" style="background:var(--role-${role})"></span>${ROLE_LABEL[role]}
        <span class="count">${all.length} · ${fmt(mass, 0)} g</span></summary>
      ${rows.map((p) => `<div class="part" data-id="${p.id}" title="${escapeHtml(p.path.join(' / '))}\n${escapeHtml(p.reason)}">
        <span class="name">${escapeHtml(p.name)}</span><span class="mass">${fmt(p.mass_g)} g</span>
        <select aria-label="Role of ${escapeHtml(p.name)}">${ROLES.map((r) => `<option value="${r}" ${r === role ? 'selected' : ''}>${r}</option>`).join('')}</select>
      </div>`).join('')}
    </details>`;
  }).join('');
  applySelection();
}

$('parts').addEventListener('click', (ev) => {
  const row = ev.target.closest('.part');
  if (!row || ev.target.tagName === 'SELECT' || ev.target.tagName === 'OPTION') return;
  state.selected = Number(row.dataset.id);
  applySelection();
  const p = state.summary.parts.find((x) => x.id === state.selected);
  $('hint').textContent = `${p.name} · ${ROLE_LABEL[p.role]} · ${fmt(p.mass_g)} g · ${p.reason}`;
});
$('parts').addEventListener('change', async (ev) => {
  const row = ev.target.closest('.part');
  if (!row) return;
  const id = row.dataset.id, role = ev.target.value, r = state.setup.roles[id];
  r.role = role; r.reason = 'set by you'; r.group = null; r.group_mass_g = null;
  if (role === 'mesh') { r.material = r.material || 'printed'; r.kind = 'printed part'; }
  else if (!r.density) r.density = role === 'mass' ? 1.05 : 7.85;
  if (role === 'carriage') r.kind = 'rail block';
  if (role === 'ground') r.kind = 'linear rail';
  await saveSetup();
});
$('filter').addEventListener('input', renderParts);

async function saveSetup() {
  try {
    await api(`projects/${state.id}/setup`, { method: 'PUT', body: JSON.stringify(state.setup) });
    poll();
  } catch (e) { toast(e.message); }
}

function renderDetected() {
  const s = state.summary, el = $('detected');
  if (!s) { el.innerHTML = ''; return; }
  const live = s.parts.filter((p) => !['ground', 'ignore'].includes(p.role));
  const mass = live.reduce((a, p) => a + p.mass_g, 0);
  const f = s.frame;
  const warn = [...s.warnings, ...(state.results?.warnings || [])];
  el.innerHTML = `<h2>Detected</h2><dl class="kv">
    <dt>Moving mass</dt><dd>${fmt(mass, 0)} g</dd>
    ${s.com_offset ? `<dt title="Where the moving mass is centred, measured from the middle of the rail block. The further out, the harder the toolhead levers on the rail.">Centre of mass</dt>
      <dd>${fmt(s.com_offset.distance, 0)} mm from the rail block (${fmt(s.com_offset.out, 0)} out, ${fmt(Math.abs(s.com_offset.up), 0)} ${s.com_offset.up < 0 ? 'below' : 'above'})</dd>` : ''}
    <dt>Structural parts</dt><dd>${s.parts.filter((p) => p.role === 'mesh').length}</dd>
    <dt>Screws</dt><dd>${s.fasteners.length}</dd>
    <dt>Rail</dt><dd>${f ? `travels along ${axisName(f.axis)}, block ${fmt(f.block_length, 0)} mm long` : 'not found'}</dd>
    <dt>Nozzle</dt><dd>${s.nozzle.map((x) => fmt(x)).join(', ')} mm</dd>
    ${state.results?.gantry ? `<dt>X beam</dt><dd>${escapeHtml(state.results.gantry.source)}; ${fmt(state.results.gantry.span, 0)} mm span, ${fmt(state.results.gantry.mass, 0)} g moving in Y</dd>` : ''}</dl>
    ${variantsHtml()}
    ${warn.length ? `<details class="warnings"><summary>${warn.length} note${warn.length > 1 ? 's' : ''} about this model</summary>
      <ul class="warnings">${warn.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}</ul></details>` : ''}`;
}

// Alternates: options that overlap in the CAD file, of which one is analysed.
function variantsHtml() {
  const vs = state.setup?.variants || [];
  if (!vs.length) return '';
  const can = !!state.setup.auto_roles;
  return `<details class="alts" ${state.tab === 'setup' ? 'open' : ''}><summary>${vs.length} alternate${vs.length > 1 ? 's' : ''} in this file</summary><ul class="variants">${vs.map((v, i) => `<li>
    <span>Using <b>${escapeHtml(v.kept)}</b>, not <b>${escapeHtml(v.dropped)}</b></span>
    ${can ? `<button class="quiet" data-variant="${i}" data-act="swap" title="Analyse ${escapeHtml(v.dropped)} instead">Swap</button>
    <button class="quiet" data-variant="${i}" data-act="both" title="These are not alternates: analyse both">Keep both</button>` : ''}
  </li>`).join('')}</ul></details>`;
}
$('detected').addEventListener('click', async (ev) => {
  const b = ev.target.closest('button[data-variant]');
  if (!b) return;
  const setup = state.setup, k = Number(b.dataset.variant), v = setup.variants[k];
  // parts set aside by another choice stay set aside
  const elsewhere = new Set(setup.variants.filter((_, i) => i !== k).flatMap((x) => x.dropped_ids));
  for (const id of v.dropped_ids) if (!elsewhere.has(id)) setup.roles[id] = { ...setup.auto_roles[id] };
  if (b.dataset.act === 'swap') {
    for (const id of v.kept_ids) {
      setup.roles[id] = { ...setup.auto_roles[id], role: 'ignore', kind: 'alternate', group: null,
        reason: `alternate to ${v.dropped}, which is used instead` };
    }
    setup.variants[k] = { kept: v.dropped, kept_ids: v.dropped_ids, dropped: v.kept, dropped_ids: v.kept_ids };
  } else setup.variants.splice(k, 1);
  await saveSetup();
});

function renderParams() {
  if (!state.setup) return;
  const p = state.setup.params, sum = state.summary || {};
  const auto = { printed_E: sum.materials?.printed?.E, printed_density: sum.materials?.printed?.density,
    ...(sum.assumed || {}), beam_span: state.results?.gantry?.span };
  const num = (v) => (typeof v === 'number' ? +v.toPrecision(4) : '');
  $('params').innerHTML = `<label for="p-printed_material">Printed material</label>
    <select id="p-printed_material">${FILAMENTS.map((m) => `<option ${m === (p.printed_material || 'ASA') ? 'selected' : ''}>${m}</option>`).join('')}</select>
    <label for="p-gantry">X beam</label>
    <select id="p-gantry"><option value="auto" ${p.gantry !== 'fixed' ? 'selected' : ''}>flexes (from the CAD, or a 2020 + MGN12)</option>
      <option value="fixed" ${p.gantry === 'fixed' ? 'selected' : ''}>held rigid</option></select>`
    + PARAMS.map(([k, label]) =>
      `<label for="p-${k}">${label}</label><input id="p-${k}" type="number" step="any" value="${p[k] ?? ''}" placeholder="${num(auto[k])}">`).join('')
    + '<div class="note">Empty fields use the value shown in grey: from the filament data sheet, the rail maker\'s catalogue, the belt maker\'s data or the CAD. Type a number to override, clear it to go back. Use the same values for every design you compare.</div>';
}
$('apply-params').addEventListener('click', async () => {
  const p = state.setup.params;
  for (const [k] of PARAMS) {
    const raw = $(`p-${k}`).value.trim(), v = parseFloat(raw);
    if (raw === '') p[k] = k in AUTO_PARAMS ? null : p[k];
    else if (Number.isFinite(v) && (v > 0 || (k === 'clamp_cone_deg' && v === 0))) p[k] = k === 'n_modes' ? Math.round(v) : v;
  }
  p.printed_material = $('p-printed_material').value;
  p.gantry = $('p-gantry').value;
  await saveSetup();
  toast('Assumptions saved. Run the analysis to see their effect.');
});
const AUTO_PARAMS = { printed_E: 1, printed_density: 1, k_belt: 1, k_rail_radial: 1, k_rail_lateral: 1, beam_span: 1 };

function renderStatus(st) {
  const line = $('status-line'), running = st.state === 'running';
  line.className = st.state === 'error' ? 'error' : '';
  const label = { ingest: 'Reading the assembly', refresh: 'Updating detection', run: 'Analysing' }[st.job] || '';
  line.textContent = running ? `${label}: ${st.message} (${fmt(st.elapsed_s, 0)} s)`
    : st.state === 'error' ? `Failed: ${st.error}`
    : state.results ? `Analysed in ${fmt(state.results.timing_s.total, 0)} s · ${state.results.n_nodes.toLocaleString()} nodes`
    : state.summary ? 'Ready to analyse.' : '';
  $('run-btn').disabled = running || !state.summary;
  $('run-btn').textContent = state.results ? 'Run again' : 'Run analysis';
  $('log').hidden = !running; $('log').textContent = (st.log || []).join('\n');
  $('log').scrollTop = 1e6;
}

// ---------------------------------------------------------------- charts
function peaks(y, x, n = 3) {
  const out = [];
  for (let i = 1; i < y.length - 1; i++) if (y[i] > y[i - 1] && y[i] >= y[i + 1] && y[i] > 1.3) out.push([y[i], x[i]]);
  return out.sort((a, b) => b[0] - a[0]).slice(0, n);
}

function chart(title, f, series) {
  const W = 376, H = 170, m = { l: 34, r: 8, t: 12, b: 22 };
  const ymax = Math.max(2, ...series.flatMap((s) => s.y)) * 1.12, xmax = f[f.length - 1];
  const X = (v) => m.l + (v / xmax) * (W - m.l - m.r), Y = (v) => H - m.b - (v / ymax) * (H - m.t - m.b);
  const ticksX = [], stepX = xmax > 400 ? 100 : 50;
  for (let v = 0; v <= xmax; v += stepX) ticksX.push(v);
  const stepY = [1, 2, 5, 10, 20, 50, 100].find((s) => ymax / s <= 5) || 200, ticksY = [];
  for (let v = 0; v <= ymax; v += stepY) ticksY.push(v);
  const path = (y) => y.map((v, i) => `${i ? 'L' : 'M'}${X(f[i]).toFixed(1)},${Y(v).toFixed(1)}`).join('');
  const wrap = document.createElement('div');
  wrap.className = 'chart';
  wrap.innerHTML = `<div class="title">${title}</div>
    ${series.length > 1 ? `<div class="legend">${series.map((s) => `<span><i style="border-color:${s.color}"></i>${escapeHtml(s.name)}</span>`).join('')}</div>` : ''}
    <div class="plot"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${title}">
      <g class="axis">
        ${ticksY.map((v) => `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${m.l - 5}" y="${Y(v) + 3}" text-anchor="end">${v}×</text>`).join('')}
        ${ticksX.map((v) => `<text x="${X(v)}" y="${H - 6}" text-anchor="middle">${v}${v === ticksX[ticksX.length - 1] ? ' Hz' : ''}</text>`).join('')}
      </g>
      ${series.map((s) => `<path d="${path(s.y)}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round"/>`).join('')}
      ${series.map((s) => peaks(s.y, f).map(([py, px]) => `<text class="peak" x="${X(px)}" y="${Y(py) - 4}" text-anchor="middle">${fmt(px, 0)}</text>`).join('')).join('')}
      <line class="cross" y1="${m.t}" y2="${H - m.b}" stroke="var(--text-secondary)" stroke-width="1" visibility="hidden"/>
      <rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/>
    </svg><div class="tip" hidden></div></div>`;
  const svg = wrap.querySelector('svg'), tip = wrap.querySelector('.tip'), cross = wrap.querySelector('.cross');
  svg.addEventListener('pointermove', (ev) => {
    const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * W;
    const i = Math.max(0, Math.min(f.length - 1, Math.round((px - m.l) / (W - m.l - m.r) * (f.length - 1))));
    cross.setAttribute('x1', X(f[i])); cross.setAttribute('x2', X(f[i])); cross.setAttribute('visibility', 'visible');
    tip.hidden = false;
    tip.innerHTML = `<b>${fmt(f[i], 0)} Hz</b><br>` + series.map((s) => `${escapeHtml(s.name)}: ${fmt(s.y[i], 2)}×`).join('<br>');
    const left = X(f[i]) / W * r.width;
    tip.style.left = `${left > r.width / 2 ? left - tip.offsetWidth - 8 : left + 8}px`; tip.style.top = '8px';
  });
  svg.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); });
  return wrap;
}

function renderResults() {
  const res = state.results, box = $('results');
  box.hidden = !res;
  if (!res) return;
  const cmp = state.compare, name = (id) => state.projects.find((p) => p.id === id)?.name || '';
  const charts = $('charts');
  charts.innerHTML = '';
  const ax = axisName(res.frame.axis), across = axisName(res.frame.travel || res.frame.radial);
  const yLabel = res.gantry ? `Gantry move (${across})` : `Rail shaken sideways (${across})`;
  for (const [key, label] of [['x', `Move along the rail (${ax})`], ['y', yLabel]]) {
    const series = [{ name: name(state.id), color: css('--series-1'), y: res.frf[key] }];
    if (cmp) series.push({ name: name(state.compareId), color: css('--series-2'), y: cmp.frf[key] });
    const meas = res.measured?.[key];
    if (meas) {
      // a measured spectrum has its own units: scale it to the model's peak to compare frequencies
      const amp = resample(meas.freq_hz, meas.psd.map(Math.sqrt), res.frf.freq_hz);
      const k = Math.max(...res.frf[key]) / (Math.max(...amp) || 1);
      series.push({ name: 'measured (scaled)', color: css('--text-secondary'), y: amp.map((v) => v * k) });
    }
    charts.append(chart(`${label}: nozzle motion ÷ commanded motion`, res.frf.freq_hz, series));
    const rows = [[name(state.id), res.shaper?.[key]]];
    if (cmp) rows.push([name(state.compareId), cmp.shaper?.[key]]);
    if (meas) rows.push(['measured', meas.shaper]);
    const box = document.createElement('div');
    box.className = 'shaper';
    box.innerHTML = `<table><caption>Suggested input shaper (Klipper's method)</caption><tbody>${rows.filter((r) => r[1]).map(([n, rec]) => {
      const sh = rec.shapers.find((x) => x.name === rec.best);
      return `<tr><th>${escapeHtml(n)}</th><td>${sh.name.toUpperCase().replace('_', ' ')} at ${fmt(sh.freq, 1)} Hz</td>
        <td class="num">up to ${Math.round(sh.max_accel).toLocaleString()} mm/s²</td></tr>`;
    }).join('')}</tbody></table>
      <div class="measure">${meas
        ? `<button class="quiet" data-unmeasure="${key}">Remove measured data</button>`
        : `<label class="quiet filebtn">Overlay a measured resonance CSV<input type="file" accept=".csv" data-measure="${key}" hidden></label>`}</div>`;
    charts.append(box);
  }
  renderModes();
}

function resample(x, y, xs) {
  let j = 0;
  return xs.map((v) => {
    if (v <= x[0] || v >= x[x.length - 1]) return 0;
    while (x[j + 1] < v) j++;
    return y[j] + (y[j + 1] - y[j]) * (v - x[j]) / (x[j + 1] - x[j]);
  });
}
async function setMeasured(axis, file) {
  try {
    await api(`projects/${state.id}/measured?axis=${axis}`, file ? { method: 'POST', body: file } : { method: 'DELETE' });
    state.results = await api(`projects/${state.id}/results`);
    renderResults();
  } catch (e) { toast(e.message); }
}
$('charts').addEventListener('change', (ev) => {
  const axis = ev.target.dataset?.measure;
  if (axis && ev.target.files[0]) setMeasured(axis, ev.target.files[0]);
});
$('charts').addEventListener('click', (ev) => {
  const axis = ev.target.dataset?.unmeasure;
  if (axis) setMeasured(axis, null);
});

function renderModes() {
  const res = state.results;
  if (!res) return;
  const cmp = state.compare;
  const dirText = (m) => {
    const d = m.nozzle_dir, v = [Math.abs(d.along_rail), Math.abs(d.across_rail), Math.abs(d.third)];
    const tot = Math.hypot(...v) || 1, f = res.frame;
    const names = [`${axisName(f.axis)} (along rail)`, axisName(f.radial), axisName(f.lateral)];
    const i = v.indexOf(Math.max(...v));
    return tot < 1e-9 ? '—' : `${names[i]} ${fmt(100 * (v[i] / tot) ** 2, 0)}%`;
  };
  const energy = (m) => Object.entries(m.energy).slice(0, 3).map(([k, v]) => `${escapeHtml(k)} ${fmt(100 * v, 0)}%`).join(" · ") || "not available";
  $('modes').innerHTML = `<table class="modes"><thead><tr><th>#</th><th>Hz</th>${cmp ? '<th>vs compare</th>' : ''}<th>Nozzle moves</th></tr></thead><tbody>
    ${res.modes.map((m, k) => {
      const other = cmp?.modes[k];
      const delta = other ? `${fmt(other.freq_hz)} <span class="delta">(${m.freq_hz >= other.freq_hz ? '+' : ''}${fmt(100 * (m.freq_hz / other.freq_hz - 1), 0)}%)</span>` : '';
      return `<tr class="mode ${k === state.mode ? 'sel' : ''}" data-k="${k}">
        <td class="num">${m.index}</td><td class="num">${fmt(m.freq_hz)}</td>${cmp ? `<td class="num">${delta}</td>` : ''}
        <td>${dirText(m)}<div class="energy">Flexing: ${energy(m)}</div></td></tr>`;
    }).join('')}</tbody></table>`;
}
$('modes').addEventListener('click', (ev) => {
  const row = ev.target.closest('tr.mode');
  if (!row) return;
  setTab('results');
  selectMode(Number(row.dataset.k));
});

// ---------------------------------------------------------------- flow
function setTab(tab) {
  state.tab = tab;
  $('tab-setup').setAttribute('aria-selected', tab === 'setup');
  $('tab-results').setAttribute('aria-selected', tab === 'results');
  view.setupGroup.visible = view.overlay.visible = tab === 'setup';
  view.resultGroup.visible = tab === 'results';
  $('legend').hidden = tab !== 'setup';
  $('scale-wrap').hidden = $('play').hidden = tab !== 'results';
  renderDetected();
  if (tab === 'setup') $('hint').textContent = '';
  else if (!state.results) $('hint').textContent = 'No results yet. Run the analysis first.';
  else if (state.results.modes[state.mode]) $('hint').textContent = `Mode ${state.mode + 1}: ${fmt(state.results.modes[state.mode].freq_hz)} Hz — motion exaggerated`;
}
$('tab-setup').addEventListener('click', () => setTab('setup'));
$('tab-results').addEventListener('click', () => setTab('results'));
$('scale').addEventListener('input', (ev) => { anim.amp = Number(ev.target.value); });
$('play').addEventListener('click', () => { state.playing = !state.playing; $('play').textContent = state.playing ? 'Pause' : 'Play'; });

async function loadProject(reframe) {
  const id = state.id;
  if (!id) return;
  const { summary, setup } = await api(`projects/${id}/summary`);
  if (id !== state.id) return;
  state.summary = summary; state.setup = setup;
  state.results = await api(`projects/${id}/results`).catch(() => null);
  if (summary) await loadGeometry();
  if (id !== state.id) return;
  renderParts(); renderDetected(); renderParams(); renderResults();
  buildSetupScene(reframe);
  await buildResultScene();
  setTab(state.tab);
}

async function loadCompare() {
  state.compare = state.compareId ? await api(`projects/${state.compareId}/results`).catch(() => null) : null;
  renderResults();
}

async function poll() {
  clearTimeout(poll.timer);
  if (!state.id) return;
  const id = state.id;
  let p;
  try { p = await api(`projects/${id}`); } catch { return; }
  if (id !== state.id) return;
  const i = state.projects.findIndex((x) => x.id === id);
  if (i >= 0) state.projects[i] = p;
  const st = p.status, was = state.lastState;
  state.lastState = st.state;
  if (was === 'running' && st.state !== 'running') {
    await loadProject(st.job === 'ingest');
    if (st.state === 'done' && st.job === 'run') setTab('results');
    renderProjects();
  }
  renderStatus(st);
  if (st.state === 'running') poll.timer = setTimeout(poll, 1000);
}

async function openProject(id) {
  state.id = id; state.summary = state.setup = state.results = null; state.selected = null; state.mode = 0;
  state.lastState = null; state.tab = 'setup';
  if (state.compareId === id) { state.compareId = null; state.compare = null; }
  localStorage.setItem('tfea-project', id);
  renderProjects(); renderParts(); renderDetected(); renderResults();
  clearGroup(view.setupGroup); clearGroup(view.overlay); clearGroup(view.resultGroup);
  await loadProject(true).catch((e) => toast(e.message));
  await poll();
}

$('project').addEventListener('change', (ev) => openProject(ev.target.value));
$('compare').addEventListener('change', (ev) => { state.compareId = ev.target.value || null; loadCompare(); });
$('upload-btn').addEventListener('click', () => $('file').click());
$('file').addEventListener('change', async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = '';
  if (!file) return;
  toast(`Uploading ${file.name}…`);
  try {
    const p = await api(`projects?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file });
    state.projects.unshift(p);
    await openProject(p.id);
  } catch (e) { toast(e.message); }
});
$('run-btn').addEventListener('click', async () => {
  try { await api(`projects/${state.id}/run`, { method: 'POST' }); state.lastState = 'running'; poll(); }
  catch (e) { toast(e.message); }
});
$('rename-btn').addEventListener('click', async () => {
  const p = state.projects.find((x) => x.id === state.id);
  const name = p && prompt('Name for this design', p.name);
  if (!name || !name.trim()) return;
  try {
    Object.assign(p, await api(`projects/${p.id}`, { method: 'PATCH', body: JSON.stringify({ name: name.trim() }) }));
    renderProjects(); renderResults();
  } catch (e) { toast(e.message); }
});
$('delete-btn').addEventListener('click', async () => {
  const p = state.projects.find((x) => x.id === state.id);
  if (!p || !confirm(`Delete "${p.name}" and its results?`)) return;
  await api(`projects/${state.id}`, { method: 'DELETE' });
  state.projects = state.projects.filter((x) => x.id !== p.id);
  state.id = null;
  if (state.projects.length) await openProject(state.projects[0].id); else renderProjects();
});

(async function init() {
  requestAnimationFrame(animate);
  state.projects = await api('projects');
  const saved = localStorage.getItem('tfea-project');
  const first = state.projects.find((p) => p.id === saved) || state.projects[0];
  if (first) await openProject(first.id); else renderProjects();
})();
