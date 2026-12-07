<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { toast } from 'svelte-sonner';
  import { app } from '$lib/state.svelte';
  import { Viewer, linkViews, VIEW_DIR, type ViewName } from '$lib/viewer';
  import { fmt, ROLES, ROLE_LABEL, TURBO_CSS } from '$lib/format';
  import type { Part, Results } from '$lib/types';
  import * as Tabs from '$lib/components/ui/tabs';
  import { Slider } from '$lib/components/ui/slider';
  import { Button } from '$lib/components/ui/button';
  import { Switch } from '$lib/components/ui/switch';
  import { Label } from '$lib/components/ui/label';
  import Overlay from './parts/Overlay.svelte';
  import Swatch from './parts/Swatch.svelte';
  import ViewTools from './ViewTools.svelte';
  import PauseIcon from '@lucide/svelte/icons/pause';
  import PlayIcon from '@lucide/svelte/icons/play';

  let el: HTMLDivElement;
  let el2 = $state<HTMLDivElement | undefined>();   // the second view, only while comparing air paths
  let viewer = $state<Viewer | null>(null);
  let viewer2 = $state.raw<Viewer | null>(null);
  let linked: ReturnType<typeof linkViews> | null = null;   // the two views' shared framing, while comparing
  let theme = $state(0);
  // the part under the pointer, with where in its view (`other`: the second one)
  let hover = $state<{ part: Part; x: number; y: number; other: boolean } | null>(null);
  let lastReframe = -1;
  let setupSeq = 0, resultSeq = 0;
  let built = $state.raw<Results | null>(null);   // the results the 3D mesh was built from

  onMount(() => {
    const v = new Viewer(el);
    v.onTheme = () => theme++;
    v.onPick = (p) => {
      app.selected = p ? p.id : null;
      if (p) {
        app.openGroups[p.role] = true;
        requestAnimationFrame(() => document.querySelector(`[data-part="${p.id}"]`)?.scrollIntoView({ block: 'nearest' }));
      }
    };
    v.onHover = (p, x, y) => (hover = p ? { part: p, x, y, other: false } : null);
    viewer = v;
    return () => { v.dispose(); viewer = null; };
  });

  // setup scene: the CAD parts, coloured by role, with what was detected
  $effect(() => {
    const v = viewer, id = app.id, s = app.summary, rf = app.reframe;
    theme;
    if (!v || !id) return;
    const seq = ++setupSeq;
    if (!s) { v.buildSetup(null, false); return; }
    v.loadGeometry(id).then(() => {
      if (seq !== setupSeq) return;
      v.buildSetup(s, rf !== lastReframe);
      lastReframe = rf;
      v.select(untrack(() => app.selected));
    }).catch((e) => toast.error(e.message));
  });

  // results scene: the meshed model, animated
  $effect(() => {
    const v = viewer, id = app.id, res = app.results;
    if (!v || !id) return;
    const seq = ++resultSeq;
    built = null;
    (async () => {
      if (res) await v.loadGeometry(id);
      if (seq !== resultSeq) return;
      await v.buildResults(id, res);
      if (seq !== resultSeq) return;
      built = res;
    })().catch((e) => toast.error(e.message));
  });

  $effect(() => {
    const v = viewer, res = built, k = app.mode, id = app.id;
    if (!v || !res || !id || res !== app.results) return;
    v.showMode(id, res, Math.min(k, res.modes.length - 1)).catch((e) => toast.error(e.message));
  });

  $effect(() => { viewer?.buildCfd(app.cfdReport); theme; });
  // one colour scale for both views while comparing, so a colour means the same speed in each
  const streamTop = $derived(app.comparing ? Math.max(app.cfdStreams?.max_speed ?? 0, app.compareStreams?.max_speed ?? 0) || 1 : app.cfdStreams?.max_speed ?? 0);
  $effect(() => { viewer?.buildStreams(app.cfdResults ? app.cfdStreams : null, app.showStreams || app.comparing, app.comparing ? streamTop : undefined); });

  // the other project in a second viewer: its parts and paths, camera tied to ours, both centred on their own nozzle
  $effect(() => {
    const v = viewer, host = el2, id = app.id, sum = app.summary, oid = app.compareId, osum = app.compareSummary, ost = app.compareStreams;
    if (!v || !host || !app.comparing || !id || !sum || !oid || !osum || !ost) return;
    const top = untrack(() => streamTop);
    const v2 = new Viewer(host);
    let dead = false, unlink = () => {};
    v2.onHover = (p, x, y) => (hover = p ? { part: p, x, y, other: true } : null);
    v2.setTab('cfd');
    v2.setClip(untrack(() => clipSpec));
    viewer2 = v2;
    v2.buildStreams(ost, true, top);
    Promise.all([v.loadGeometry(id), v2.loadGeometry(oid)]).then(() => {
      if (dead) return;
      v2.buildSetup(osum, false);
      v.buildSetup(sum, false);
      linked = linkViews(v, v2, sum.nozzle, osum.nozzle);
      unlink = linked.unlink;
    }).catch((e) => toast.error(e.message));
    return () => { dead = true; unlink(); linked = null; viewer2 = null; v2.dispose(); };
  });
  $effect(() => { viewer?.select(app.selected); });

  // section plane (each view measures it from its own nozzle) and hidden parts
  const clipSpec = $derived(app.clip.on ? { axis: app.clip.axis, offset: app.clip.offset, flip: app.clip.flip } : null);
  $effect(() => { viewer?.setClip(clipSpec); viewer2?.setClip(clipSpec); });
  $effect(() => { viewer?.setHidden(app.hidden); });

  function view(name: ViewName) { viewer?.view(name); }
  function fit() { if (linked) linked.frame(); else viewer?.fit(); }

  function key(e: KeyboardEvent) {
    const t = e.target as HTMLElement | null;
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || t?.closest('input, textarea, select, [contenteditable], [role="dialog"], [role="slider"]')) return;
    if (app.tab === 'results') return;
    const k = e.key.toLowerCase();
    if (k === 'escape') app.showAll();
    else if (app.comparing) return;
    else if (app.selected != null && k === 'h') app.hide(app.selected);
    else if (app.selected != null && k === 'i') app.isolate(app.selected);
  }
  $effect(() => {
    viewer?.setTab(app.tab);
    if (viewer && app.comparing) viewer.cfdGroup.visible = false;   // the markers belong to one design only
  });
  // leaving the side-by-side view: frame the single view again
  let wasComparing = false;
  $effect(() => {
    const on = app.comparing;
    if (wasComparing && !on) app.reframe++;
    wasComparing = on;
  });
  $effect(() => { if (viewer) { viewer.playing = app.playing; viewer.amp = app.amp; } });

  const legend = $derived.by(() => {
    const s = app.summary;
    if (!s) return [];
    return ROLES.filter((r) => r !== 'ground' && s.parts.some((p) => p.role === r));
  });

  const hint = $derived.by(() => {
    if (app.tab === 'setup') {
      const p = app.selected == null ? null : app.summary?.parts.find((x) => x.id === app.selected);
      return p ? `${p.name} · ${ROLE_LABEL[p.role]} · ${fmt(p.mass_g)} g · ${p.reason}` : '';
    }
    if (app.tab === 'cfd') {
      const r = app.cfdReport;
      if (!r) return 'Check the airflow setup to see the fans and duct outlets that were found.';
      return `${r.fans.length} fan${r.fans.length === 1 ? '' : 's'} blowing in, ${r.outlets.length} duct outlet${r.outlets.length === 1 ? '' : 's'}; dashed lines run to where each outlet points at the bed${app.cfdResults && app.cfdStreams && app.showStreams ? '; coloured lines are the air\'s paths from the fans' : ''}`;
    }
    const res = app.results;
    if (!res) return 'No results yet. Run the analysis first.';
    const m = res.modes[app.mode];
    return m ? `Mode ${m.index}: ${fmt(m.freq_hz)} Hz — motion exaggerated` : '';
  });
</script>

<svelte:window onkeydown={key} />

{#snippet hoverTip(other: boolean)}
  {#if hover && hover.other === other}
    <Overlay small class="z-20 max-w-64" style="left: {hover.x + 14}px; top: {hover.y + 16}px" data-testid="hover-readout">
      <div class="truncate font-medium">{hover.part.name}</div>
      <div class="text-muted-foreground">{ROLE_LABEL[hover.part.role]} · {fmt(hover.part.mass_g)} g</div>
    </Overlay>
  {/if}
{/snippet}

<section class="flex min-h-0 min-w-0 flex-col">
  <div class="bg-card flex flex-wrap items-center gap-3 border-b px-2.5 py-1.5">
    <Tabs.Root bind:value={app.tab}>
      <Tabs.List>
        <Tabs.Trigger value="setup">Setup</Tabs.Trigger>
        <Tabs.Trigger value="results">Results</Tabs.Trigger>
        <Tabs.Trigger value="cfd">Cooling airflow</Tabs.Trigger>
      </Tabs.List>
    </Tabs.Root>
    <span class="flex-1"></span>
    {#if app.canCompare}
      <Label for="compare-paths">
        Compare air paths
        <Switch id="compare-paths" bind:checked={app.compareView} />
      </Label>
    {/if}
    {#if app.tab === 'cfd' && app.cfdStreams && app.cfdResults && !app.comparing}
      <Label for="show-streams">
        Air paths
        <Switch id="show-streams" bind:checked={app.showStreams} />
      </Label>
    {/if}
    {#if app.tab === 'results'}
      <Label for="exaggeration">
        Exaggeration
        <Slider id="exaggeration" type="single" min={0.2} max={3} step={0.1} bind:value={app.amp} class="w-32" aria-label="Exaggeration" />
      </Label>
      <Button variant="ghost" size="sm" onclick={() => (app.playing = !app.playing)}>
        {#if app.playing}<PauseIcon />Pause{:else}<PlayIcon />Play{/if}
      </Button>
    {/if}
  </div>
  <div class="relative grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-px {app.comparing ? 'grid-rows-[repeat(2,minmax(0,1fr))] md:grid-cols-[repeat(2,minmax(0,1fr))] md:grid-rows-[minmax(0,1fr)]' : 'grid-rows-[minmax(0,1fr)]'}" style="background: var(--border)">
  <div bind:this={el} class="relative min-h-0 min-w-0 overflow-hidden" style="background: var(--viewport)" data-testid="viewport">
    {#if app.comparing}
      <Overlay truncate class="top-2.5 left-2.5 max-w-[80%] font-medium" data-testid="compare-label">{app.name(app.id)}</Overlay>
    {/if}
    {@render hoverTip(false)}
    {#if app.tab === 'cfd' && app.cfdReport && !app.comparing}
      <Overlay small class="bottom-2.5 left-2.5">
        <Swatch kind="line" color="var(--series-1)">Fan outlet: air into the duct</Swatch>
        <Swatch kind="line" color="var(--series-2)">Duct outlet, and where it aims on the bed</Swatch>
        <Swatch kind="line" color="var(--muted-foreground)">Air solved for</Swatch>
        {#if app.cfdReport.seals?.length}<Swatch kind="line" color="var(--role-fastener)">Seal (closed by hand)</Swatch>{/if}
      </Overlay>
    {/if}
    {#if app.tab === 'setup' && legend.length}
      <Overlay small class="bottom-2.5 left-2.5">
        {#each legend as r (r)}
          <Swatch color="var(--role-{r})">{ROLE_LABEL[r]}</Swatch>
        {/each}
        <Swatch kind="dot" color="var(--marker-nozzle)">Nozzle</Swatch>
        {#if app.summary?.sensor}
          <Swatch color="var(--marker-sensor)">Accelerometer</Swatch>
        {/if}
      </Overlay>
    {/if}
  </div>
  {#if app.comparing}
    <div bind:this={el2} class="relative min-h-0 min-w-0 overflow-hidden" style="background: var(--viewport)" data-testid="viewport-other">
      <Overlay truncate class="top-2.5 left-2.5 max-w-[80%] font-medium" data-testid="compare-label-other">{app.name(app.compareId)}</Overlay>
      {@render hoverTip(true)}
    </div>
  {/if}
    <!-- the hint and the view tools share a row, the tools dropping below the hint when the view is narrow -->
    <div class="pointer-events-none absolute right-2.5 left-2.5 z-10 flex flex-wrap items-start gap-2 {app.comparing ? 'top-11 justify-end' : 'top-2.5'}">
      {#if hint && !app.comparing}
        <Overlay class="static max-w-[calc(100%-29rem)] min-w-64">{hint}</Overlay>
      {/if}
      <ViewTools onView={view} onFit={fit} />
    </div>
    {#if app.tab === 'cfd' && app.cfdResults && app.cfdStreams && (app.showStreams || app.comparing)}
      {@const top = streamTop}
      <Overlay small class="right-2.5 bottom-2.5 z-10 w-44" data-testid="stream-legend">
        <div>Air speed along each path{app.comparing ? ' (same scale in both views)' : ''}</div>
        <div class="h-2.5 rounded-sm" style="background: {TURBO_CSS}"></div>
        <div class="flex justify-between tabular-nums"><span>0</span><span>{fmt(top / 2, 1)}</span><span>{fmt(top, 1)} m/s</span></div>
      </Overlay>
    {/if}
  </div>
</section>
