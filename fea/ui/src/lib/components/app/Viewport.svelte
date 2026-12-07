<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { toast } from 'svelte-sonner';
  import { app } from '$lib/state.svelte';
  import { Viewer, linkViews } from '$lib/viewer';
  import { fmt, ROLES, ROLE_LABEL, TURBO_CSS } from '$lib/format';
  import type { Results } from '$lib/types';
  import * as Tabs from '$lib/components/ui/tabs';
  import { Slider } from '$lib/components/ui/slider';
  import { Button } from '$lib/components/ui/button';
  import { Switch } from '$lib/components/ui/switch';
  import PauseIcon from '@lucide/svelte/icons/pause';
  import PlayIcon from '@lucide/svelte/icons/play';

  let el: HTMLDivElement;
  let el2 = $state<HTMLDivElement | undefined>();   // the second view, only while comparing air paths
  let viewer = $state<Viewer | null>(null);
  let theme = $state(0);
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
    v2.setTab('cfd');
    v2.buildStreams(ost, true, top);
    Promise.all([v.loadGeometry(id), v2.loadGeometry(oid)]).then(() => {
      if (dead) return;
      v2.buildSetup(osum, false);
      v.buildSetup(sum, false);
      unlink = linkViews(v, v2, sum.nozzle, osum.nozzle);
    }).catch((e) => toast.error(e.message));
    return () => { dead = true; unlink(); v2.dispose(); };
  });
  $effect(() => { viewer?.select(app.selected); });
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
      <label class="text-muted-foreground flex items-center gap-2" for="compare-paths">
        Compare air paths
        <Switch id="compare-paths" bind:checked={app.compareView} />
      </label>
    {/if}
    {#if app.tab === 'cfd' && app.cfdStreams && app.cfdResults && !app.comparing}
      <label class="text-muted-foreground flex items-center gap-2" for="show-streams">
        Air paths
        <Switch id="show-streams" bind:checked={app.showStreams} />
      </label>
    {/if}
    {#if app.tab === 'results'}
      <label class="text-muted-foreground flex items-center gap-2" for="exaggeration">
        Exaggeration
        <Slider id="exaggeration" type="single" min={0.2} max={3} step={0.1} bind:value={app.amp} class="w-32" aria-label="Exaggeration" />
      </label>
      <Button variant="ghost" size="sm" onclick={() => (app.playing = !app.playing)}>
        {#if app.playing}<PauseIcon />Pause{:else}<PlayIcon />Play{/if}
      </Button>
    {/if}
  </div>
  <div class="relative grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)] gap-px {app.comparing ? 'grid-rows-[repeat(2,minmax(0,1fr))] md:grid-cols-[repeat(2,minmax(0,1fr))] md:grid-rows-[minmax(0,1fr)]' : 'grid-rows-[minmax(0,1fr)]'}" style="background: var(--border)">
  <div bind:this={el} class="relative min-h-0 min-w-0 overflow-hidden" style="background: var(--viewport)" data-testid="viewport">
    {#if app.comparing}
      <div class="bg-card/85 pointer-events-none absolute top-2.5 left-2.5 max-w-[80%] truncate rounded-md px-2.5 py-1.5 font-medium backdrop-blur-sm" data-testid="compare-label">{app.name(app.id)}</div>
    {:else if hint}
      <div class="bg-card/85 pointer-events-none absolute top-2.5 left-2.5 max-w-[70%] rounded-md px-2.5 py-1.5 backdrop-blur-sm">{hint}</div>
    {/if}
    {#if app.tab === 'cfd' && app.cfdReport && !app.comparing}
      <div class="bg-card/85 pointer-events-none absolute bottom-2.5 left-2.5 flex flex-col gap-1 rounded-md px-2.5 py-2 text-xs backdrop-blur-sm">
        <div class="flex items-center gap-1.5"><i class="inline-block h-0 w-3.5 border-t-2" style="border-color: var(--series-1)"></i>Fan outlet: air into the duct</div>
        <div class="flex items-center gap-1.5"><i class="inline-block h-0 w-3.5 border-t-2" style="border-color: var(--series-2)"></i>Duct outlet, and where it aims on the bed</div>
        <div class="flex items-center gap-1.5"><i class="inline-block h-0 w-3.5 border-t-2" style="border-color: var(--muted-foreground)"></i>Air solved for</div>
        {#if app.cfdReport.seals?.length}<div class="flex items-center gap-1.5"><i class="inline-block h-0 w-3.5 border-t-2" style="border-color: var(--role-fastener)"></i>Seal (closed by hand)</div>{/if}
      </div>
    {/if}
    {#if app.tab === 'setup' && legend.length}
      <div class="bg-card/85 pointer-events-none absolute bottom-2.5 left-2.5 flex flex-col gap-1 rounded-md px-2.5 py-2 text-xs backdrop-blur-sm">
        {#each legend as r (r)}
          <div class="flex items-center gap-1.5"><span class="size-2.5 rounded-[2px]" style="background: var(--role-{r})"></span>{ROLE_LABEL[r]}</div>
        {/each}
        <div class="flex items-center gap-1.5"><span class="size-2.5 rounded-full" style="background: var(--marker-nozzle)"></span>Nozzle</div>
        {#if app.summary?.sensor}
          <div class="flex items-center gap-1.5"><span class="size-2.5" style="background: var(--marker-sensor)"></span>Accelerometer</div>
        {/if}
      </div>
    {/if}
  </div>
  {#if app.comparing}
    <div bind:this={el2} class="relative min-h-0 min-w-0 overflow-hidden" style="background: var(--viewport)" data-testid="viewport-other">
      <div class="bg-card/85 pointer-events-none absolute top-2.5 left-2.5 max-w-[80%] truncate rounded-md px-2.5 py-1.5 font-medium backdrop-blur-sm" data-testid="compare-label-other">{app.name(app.compareId)}</div>
    </div>
  {/if}
    {#if app.tab === 'cfd' && app.cfdResults && app.cfdStreams && (app.showStreams || app.comparing)}
      {@const top = streamTop}
      <div class="bg-card/85 pointer-events-none absolute right-2.5 bottom-2.5 w-44 z-10 rounded-md px-2.5 py-2 text-xs backdrop-blur-sm" data-testid="stream-legend">
        <div class="mb-1">Air speed along each path{app.comparing ? ' (same scale in both views)' : ''}</div>
        <div class="h-2.5 rounded-sm" style="background: {TURBO_CSS}"></div>
        <div class="mt-0.5 flex justify-between tabular-nums"><span>0</span><span>{fmt(top / 2, 1)}</span><span>{fmt(top, 1)} m/s</span></div>
      </div>
    {/if}
  </div>
</section>
