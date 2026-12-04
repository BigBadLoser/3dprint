import { toast } from 'svelte-sonner';
import { api } from './api';
import type { Project, Results, Setup, Status, Summary, Role } from './types';

export type Tab = 'setup' | 'results';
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
  status = $state<Status | null>(null);
  tab = $state<Tab>('setup');
  mode = $state(0);
  playing = $state(true);
  amp = $state(1);
  selected = $state<number | null>(null);
  /** which part groups are open in the parts list */
  openGroups = $state<Partial<Record<Role, boolean>>>({ mesh: true, rigid: true });
  /** per chart: where the response is taken, when the user has chosen */
  where = $state<{ x: Where | null; y: Where | null }>({ x: null, y: null });
  logScale = $state(false);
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
    this.loaded = true;
    const saved = localStorage.getItem('tfea-project');
    const first = this.projects.find((p) => p.id === saved) || this.projects[0];
    if (first) await this.open(first.id);
  }

  async open(id: string) {
    this.id = id;
    this.summary = null; this.setup = null; this.results = null;
    this.selected = null; this.mode = 0; this.lastState = null; this.tab = 'setup';
    this.status = this.project?.status ?? null;
    this.where = { x: null, y: null };
    if (this.compareId === id) { this.compareId = null; this.compare = null; }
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
    if (results && this.mode >= results.modes.length) this.mode = 0;
    if (reframe) this.reframe++;
  }

  async setCompare(id: string | null) {
    this.compareId = id;
    this.compare = id ? await api<Results>(`projects/${id}/results`).catch(() => null) : null;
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
    if (this.compareId === p.id) { this.compareId = null; this.compare = null; }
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
