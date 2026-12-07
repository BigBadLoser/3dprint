import { toast } from 'svelte-sonner';
import { api } from './api';
import type { Axis, CfdReport, CfdResults, CfdStreams, Fit, Profile, Project, Results, Setup, Status, Summary, Role } from './types';

export type Tab = 'setup' | 'results' | 'cfd';
export type Where = 'nozzle' | 'sensor';

class AppState {
  projects = $state<Project[]>([]);
  loaded = $state(false);
  id = $state<string | null>(null);
  compareId = $state<string | null>(null);
  summary = $state.raw<Summary | null>(null);
  setup = $state<Setup | null>(null);
  results = $state.raw<Results | null>(null);
  compare = $state.raw<Results | null>(null);
  cfdReport = $state.raw<CfdReport | null>(null);
  cfdResults = $state.raw<CfdResults | null>(null);
  cfdStreams = $state.raw<CfdStreams | null>(null);
  showStreams = $state(true);   // draw the air paths in the 3D view
  compareCfd = $state.raw<CfdResults | null>(null);
  /** the other project's parts summary (for its nozzle) and air paths, for the side-by-side air paths view */
  compareSummary = $state.raw<Summary | null>(null);
  compareStreams = $state.raw<CfdStreams | null>(null);
  /** the user has switched on the side-by-side air paths view */
  compareView = $state(false);
  /** both projects have air paths to put side by side (airflow tab) */
  get canCompare() {
    return this.tab === 'cfd' && !!(this.compareId && this.cfdResults && this.cfdStreams && this.compareCfd && this.compareStreams && this.compareSummary);
  }
  get comparing() { return this.compareView && this.canCompare; }
  /** which of the two nozzle planes the airflow maps show */
  plane = $state(0);
  status = $state<Status | null>(null);
  fit = $state.raw<Fit | null>(null);
  profile = $state.raw<Profile>({});
  tab = $state<Tab>('setup');
  mode = $state(0);
  playing = $state(true);
  amp = $state(1);
  selected = $state<number | null>(null);
  /** parts hidden in the 3D view (view only: not saved, cleared when another project opens) */
  hidden = $state.raw<ReadonlySet<number>>(new Set());
  /** section plane through the 3D view: across `axis` (CAD coordinates), `offset` mm from the nozzle */
  clip = $state({ on: false, axis: 'x' as Axis, offset: 0, flip: false });
  /** which part groups are open in the parts list */
  openGroups = $state<Partial<Record<Role, boolean>>>({ mesh: true, rigid: true });
  /** width of the parts list in px (drag its right edge) */
  partsWidth = $state(Math.min(640, Math.max(280, Number(localStorage.getItem('tfea-parts-w')) || 360)));
  setPartsWidth(w: number) {
    this.partsWidth = Math.round(Math.min(640, Math.max(280, w)));
    localStorage.setItem('tfea-parts-w', String(this.partsWidth));
  }
  /** per chart: where the response is taken, when the user has chosen */
  where = $state<{ x: Where | null; y: Where | null }>({ x: null, y: null });
  logScale = $state(false);
  /** how many of the drawn parts are hidden */
  get hiddenCount() { return this.summary?.parts.filter((p) => p.role !== 'ground' && this.hidden.has(p.id)).length ?? 0; }
  hide(id: number) {
    this.hidden = new Set(this.hidden).add(id);
    if (this.selected === id) this.selected = null;
  }
  show(id: number) {
    if (!this.hidden.has(id)) return;
    const h = new Set(this.hidden); h.delete(id); this.hidden = h;
  }
  /** show only this part; again to bring the rest back */
  isolate(id: number) {
    const others = (this.summary?.parts ?? []).filter((p) => p.role !== 'ground' && p.id !== id).map((p) => p.id);
    this.hidden = others.length && others.every((x) => this.hidden.has(x)) && !this.hidden.has(id) ? new Set() : new Set(others);
  }
  showAll() { if (this.hidden.size) this.hidden = new Set(); }
  /** the section plane's reach on its axis, mm from the nozzle: across the parts of what is shown (both designs when comparing) */
  get clipRange(): [number, number] {
    const i = { x: 0, y: 1, z: 2 }[this.clip.axis];
    let lo = Infinity, hi = -Infinity;
    for (const s of [this.summary, this.comparing ? this.compareSummary : null]) {
      for (const p of s?.parts ?? []) {
        if (p.role === 'ground' || p.role === 'ignore') continue;
        lo = Math.min(lo, p.bbox[0][i] - s!.nozzle[i]); hi = Math.max(hi, p.bbox[1][i] - s!.nozzle[i]);
      }
    }
    return lo < hi ? [Math.floor(lo), Math.ceil(hi)] : [-50, 50];
  }
  /** bumps when the setup scene should re-frame the camera */
  reframe = $state(0);
  private lastState: string | null = null;
  private timer: ReturnType<typeof setTimeout> | undefined;

  get project() { return this.projects.find((p) => p.id === this.id) ?? null; }
  name(id: string | null) { return this.projects.find((p) => p.id === id)?.name || ''; }
  get running() { return this.status?.state === 'running'; }

  async init() {
    try {
      this.projects = await api<Project[]>('projects');
    } catch (e) { toast.error((e as Error).message); }
    this.profile = await api<Profile>('profile').catch(() => ({}));
    this.loaded = true;
    const saved = localStorage.getItem('tfea-project');
    const first = this.projects.find((p) => p.id === saved) || this.projects[0];
    if (first) await this.open(first.id);
  }

  async open(id: string) {
    this.id = id;
    const keepTab = this.tab === 'cfd';
    this.summary = null; this.setup = null; this.results = null; this.fit = null;
    this.cfdReport = null; this.cfdResults = null; this.cfdStreams = null;
    this.selected = null; this.hidden = new Set(); this.mode = 0; this.lastState = null; this.tab = keepTab ? 'cfd' : 'setup';
    this.status = this.project?.status ?? null;
    this.where = { x: null, y: null };
    if (this.compareId === id) { this.compareId = null; this.compare = null; this.compareCfd = null; this.compareSummary = null; this.compareStreams = null; this.compareView = false; }
    localStorage.setItem('tfea-project', id);
    await this.load(true).catch((e) => toast.error(e.message));
    await this.poll();
  }

  async load(reframe: boolean) {
    const id = this.id;
    if (!id) return;
    const { summary, setup } = await api<{ summary: Summary | null; setup: Setup | null }>(`projects/${id}/summary`);
    if (id !== this.id) return;
    const has = this.projects.find((p) => p.id === id)?.has_results ?? true;
    const results = has ? await api<Results>(`projects/${id}/results`).catch(() => null) : null;
    if (id !== this.id) return;
    this.summary = summary; this.setup = setup; this.results = results;
    this.fit = await api<Fit | null>(`projects/${id}/fit`).catch(() => null);
    await this.loadCfd();
    if (results && this.mode >= results.modes.length) this.mode = 0;
    if (reframe) this.reframe++;
  }

  /** the airflow setup report and results (the operating point follows the fan settings) */
  async loadCfd() {
    const id = this.id;
    if (!id) return;
    const c = this.projects.find((p) => p.id === id)?.cfd;
    const [rep, res, streams] = await Promise.all([
      c?.report === false ? null : api<CfdReport>(`projects/${id}/cfd/report`).catch(() => null),
      c?.results === false ? null : api<CfdResults>(`projects/${id}/cfd/results`).catch(() => null),
      c?.results === false ? null : api<CfdStreams>(`projects/${id}/cfd/streams`).catch(() => null),
    ]);
    if (id !== this.id) return;
    this.cfdReport = rep; this.cfdResults = res; this.cfdStreams = res ? streams : null;
  }

  async setCompare(id: string | null) {
    this.compareId = id;
    this.compareView = false;
    const [res, cfd, sum, streams] = id ? await Promise.all([
      api<Results>(`projects/${id}/results`).catch(() => null),
      api<CfdResults>(`projects/${id}/cfd/results`).catch(() => null),
      api<{ summary: Summary | null }>(`projects/${id}/summary`).then((r) => r.summary).catch(() => null),
      api<CfdStreams>(`projects/${id}/cfd/streams`).catch(() => null),
    ]) : [null, null, null, null];
    if (id !== this.compareId) return;
    this.compare = res; this.compareCfd = cfd; this.compareSummary = sum; this.compareStreams = cfd ? streams : null;
  }

  async poll() {
    clearTimeout(this.timer);
    const id = this.id;
    if (!id) return;
    let p: Project;
    try { p = await api<Project>(`projects/${id}`); } catch { return; }
    if (id !== this.id) return;
    const i = this.projects.findIndex((x) => x.id === id);
    if (i >= 0) this.projects[i] = p;
    const st = p.status, was = this.lastState;
    this.lastState = st.state;
    // a job finished since the last look (or before the first one, for a fresh upload)
    const finished = was === 'running' || (was === null && !this.summary && st.state === 'done');
    if (finished && st.state !== 'running') {
      await this.load(st.job === 'ingest').catch((e) => toast.error(e.message));
      if (st.state === 'done' && st.job === 'run') this.tab = 'results';
      if (st.job === 'cfd' || st.job === 'cfd_setup') this.tab = 'cfd';
    }
    this.status = st;
    if (st.state === 'running') this.timer = setTimeout(() => this.poll(), 1000);
  }

  async saveSetup() {
    if (!this.id || !this.setup) return false;
    try {
      await api(`projects/${this.id}/setup`, { method: 'PUT', body: JSON.stringify(this.setup) });
      this.lastState = 'running';
      await this.poll();
      return true;
    } catch (e) { toast.error((e as Error).message); return false; }
  }

  async run() {
    try {
      await api(`projects/${this.id}/run`, { method: 'POST' });
      this.lastState = 'running';
      await this.poll();
    } catch (e) { toast.error((e as Error).message); }
  }

  /** start a server job and follow it */
  private async job(path: string) {
    try {
      await api(`projects/${this.id}/${path}`, { method: 'POST' });
      this.lastState = 'running';
      await this.poll();
    } catch (e) { toast.error((e as Error).message); }
  }

  /** bring results up to date when that needs no new mesh */
  update() { return this.job('update'); }
  runFit() { return this.job('fit'); }
  /** airflow: the setup alone (seconds), or the whole solve */
  runCfd(full: boolean) { return this.job(full ? 'cfd/run' : 'cfd/setup'); }

  async cancel() {
    try {
      const p = await api<Project>(`projects/${this.id}/cancel`, { method: 'POST' });
      this.status = p.status;
      this.lastState = 'running';
      await this.poll();
    } catch (e) { toast.error((e as Error).message); }
  }

  /** save airflow settings; they need no refresh of the FEA setup, but the server reads the whole setup */
  async saveCfdParams(values: Record<string, unknown>) {
    const p = this.setup?.params;
    if (!p) return false;
    Object.assign(p, values);
    const ok = await this.saveSetup();
    if (ok) await this.loadCfd();
    return ok;
  }

  async discardFit() {
    this.fit = null;
    await api(`projects/${this.id}/fit`, { method: 'DELETE' }).catch(() => null);
  }

  /** take the fitted values: for this project, or as the printer profile every project falls back on */
  async applyFit(everywhere: boolean) {
    const fit = this.fit, p = this.setup?.params;
    if (!fit || !p) return;
    try {
      if (everywhere) {
        this.profile = await api<Profile>('profile', {
          method: 'PUT',
          body: JSON.stringify({ params: fit.params, source: this.name(this.id) }),
        });
      }
      for (const [k, v] of Object.entries(fit.params)) p[k] = everywhere ? null : +v.toPrecision(4);
      await this.discardFit();
      if (await this.saveSetup()) toast(everywhere ? 'Saved as the printer profile.' : 'Fitted values applied.');
    } catch (e) { toast.error((e as Error).message); }
  }

  async forgetProfile() {
    try {
      this.profile = await api<Profile>('profile', { method: 'DELETE' });
      await this.update();
    } catch (e) { toast.error((e as Error).message); }
  }

  async upload(file: File) {
    toast(`Uploading ${file.name}…`);
    try {
      const p = await api<Project>(`projects?name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file });
      this.projects.unshift(p);
      await this.open(p.id);
    } catch (e) { toast.error((e as Error).message); }
  }

  async rename(name: string) {
    const p = this.project;
    if (!p || !name.trim()) return;
    try {
      const q = await api<Project>(`projects/${p.id}`, { method: 'PATCH', body: JSON.stringify({ name: name.trim() }) });
      Object.assign(p, q);
    } catch (e) { toast.error((e as Error).message); }
  }

  async remove() {
    const p = this.project;
    if (!p) return;
    try {
      await api(`projects/${p.id}`, { method: 'DELETE' });
    } catch (e) { toast.error((e as Error).message); return; }
    this.projects = this.projects.filter((x) => x.id !== p.id);
    if (this.compareId === p.id) { this.compareId = null; this.compare = null; this.compareCfd = null; this.compareSummary = null; this.compareStreams = null; this.compareView = false; }
    this.id = null; this.summary = null; this.setup = null; this.results = null; this.status = null;
    if (this.projects.length) await this.open(this.projects[0].id);
  }

  async setMeasured(axis: 'x' | 'y', file: File | null) {
    try {
      await api(`projects/${this.id}/measured?axis=${axis}`, file ? { method: 'POST', body: file } : { method: 'DELETE' });
      this.where[axis] = null;   // back to the default for what is now shown
      this.results = await api<Results>(`projects/${this.id}/results`);
    } catch (e) { toast.error((e as Error).message); }
  }

  showMode(k: number) {
    this.tab = 'results';
    this.mode = k;
  }
}

export const app = new AppState();
