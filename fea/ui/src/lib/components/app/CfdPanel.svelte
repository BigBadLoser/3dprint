<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import type { CfdResults } from '$lib/types';
  import * as Table from '$lib/components/ui/table';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import * as ToggleGroup from '$lib/components/ui/toggle-group';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import { Button } from '$lib/components/ui/button';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
  import CfdSettings from './CfdSettings.svelte';
  import FanChart from './FanChart.svelte';
  import HeatMap, { RAMP_CSS } from './HeatMap.svelte';

  const rep = $derived(app.cfdReport);
  const res = $derived(app.cfdResults);
  const cmp = $derived(app.compareCfd);
  const st = $derived(app.status);
  const running = $derived(st?.state === 'running');
  const ours = $derived(st?.job === 'cfd' || st?.job === 'cfd_setup');
  const flags = $derived(app.project?.cfd);

  const minutes = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s))} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${fmt(s / 3600, 1)} h`);
  const line = $derived.by(() => {
    if (!st) return '';
    if (running && ours) return `${st.job === 'cfd' ? 'Solving airflow' : 'Checking airflow setup'}: ${st.message} (${minutes(st.elapsed_s ?? 0)})`;
    if (running) return 'Another job is running for this design.';
    if (ours && st.state === 'error') return st.error === 'cancelled' ? 'Cancelled.' : `Failed: ${st.error}`;
    if (res) return `Solved in ${minutes(res.solved.elapsed_s)}: ${res.solved.cells.toLocaleString()} cells of ${fmt(res.solved.cell_mm, 2)} mm, ${res.solved.turbulent ? 'turbulent (k-ω SST)' : 'laminar'}.`;
    if (rep) return 'Setup checked. Solve when the fans and outlets look right.';
    return 'Check the setup first: it finds the fans and the duct\'s outlets in seconds.';
  });

  let log: HTMLPreElement | undefined = $state();
  $effect(() => { st?.log; if (log) log.scrollTop = 1e6; });

  // fan type per blower: empty means "by its size"
  async function setFan(k: number, t: string) {
    const n = rep?.fans.length ?? 0, cur = (app.setup?.params.cfd_fans as (string | null)[] | null) || [];
    const fans = Array.from({ length: n }, (_, i) => (i === k ? t || null : cur[i] ?? null));
    await app.saveCfdParams({ cfd_fans: fans.some((x) => x) ? fans : null });
  }
  const fanChoice = (k: number) => ((app.setup?.params.cfd_fans as (string | null)[] | null) || [])[k] || '';

  const pct = (x: number | null | undefined, d = 0) => (x == null ? '—' : `${fmt(100 * x, d)} %`);
  const balance = (b: number | null | undefined) => {
    if (b == null) return 'no outlets either side of the nozzle';
    if (Math.abs(b) < 0.02) return 'even';
    return `${fmt(Math.abs(100 * b), 0)} % more on the ${b > 0 ? 'left' : 'right'}`;
  };
  const vmax = $derived.by(() => {
    const top = (r: CfdResults | null) => Math.max(0, ...(r?.planes[app.plane]?.speed.flat().filter((v): v is number => v != null) ?? []));
    const v = Math.max(top(res), top(cmp));
    return v > 0 ? Math.ceil(v) : 1;
  });

  type Row = [string, string, (r: CfdResults) => number | null, (v: number) => string, boolean | null];
  // label, plain-words help, value, format, higher is better (null: neither)
  const ROWS: Row[] = [
    ['Air delivered', 'all fans together, at the operating point', (r) => r.total_flow_lpm, (v) => `${fmt(v, 1)} L/min`, true],
    ['Fan pressure', 'what the duct makes each fan push against', (r) => Math.max(...r.fans.map((f) => f.pressure_pa)), (v) => `${fmt(v, 0)} Pa`, null],
    ['Fan air to the print', 'share of the fans\' air that enters the print zone (within 10 mm of the nozzle axis, up to 4 mm over the bed)', (r) => r.metrics.fan_air?.to_print ?? null, (v) => pct(v), true],
    ['Fan air in the print zone', 'share of the air in that zone that comes from the fans (the rest is room air)', (r) => r.metrics.fan_air?.strength ?? null, (v) => pct(v), true],
    ['Fan air on the heater', 'share of the air around the heater block that comes from the fans', (r) => r.metrics.fan_air?.to_heater ?? null, (v) => pct(v), false],
    ['Left / right', 'share left minus share right; 0 is even', (r) => r.metrics.outlets.left_right_balance, (v) => `${v > 0 ? '+' : ''}${fmt(100 * v, 0)} %`, false],
    ['Speed at 1 mm', 'mean air speed 2–10 mm from the nozzle, 1 mm above the bed', (r) => r.metrics.nozzle[0]?.mean_speed ?? null, (v) => `${fmt(v, 2)} m/s`, true],
    ['Speed at 3 mm', 'the same, 3 mm above the bed', (r) => r.metrics.nozzle[1]?.mean_speed ?? null, (v) => `${fmt(v, 2)} m/s`, true],
    ['Evenness at 1 mm', 'weakest of 8 directions around the nozzle, as a share of the strongest', (r) => r.metrics.nozzle[0]?.evenness ?? null, (v) => pct(v), true],
    ['Air on the heater', 'mean speed within 1.5 mm of the hotend\'s lowest 15 mm', (r) => r.metrics.heater.mean_speed, (v) => `${fmt(v, 2)} m/s`, false],
    ['Still air in the duct', 'share of the duct where air moves at under a tenth of the outlet speed', (r) => r.metrics.duct.dead_fraction, (v) => pct(v), false],
  ];
  const diff = (a: number | null, b: number | null, better: boolean | null, row: Row) => {
    if (a == null || b == null) return '';
    if (row[0] === 'Left / right') {
      const d = Math.abs(100 * a) - Math.abs(100 * b);
      return Math.abs(d) < 0.5 ? 'same' : `${fmt(Math.abs(d), 0)} points ${d < 0 ? 'more even' : 'less even'}`;
    }
    if (Math.abs(b) < 1e-9) return '';
    const rel = (a - b) / Math.abs(b);
    if (Math.abs(rel) < 0.005) return 'same';
    return `${rel > 0 ? '+' : ''}${fmt(100 * rel, 0)} %${better == null ? '' : (rel > 0) === better ? ' better' : ' worse'}`;
  };
  const fa = $derived(res?.metrics.fan_air ?? null);
  const vertical = (v: number) => (Math.abs(v) < 0.05 ? 'hardly any of it vertical' : `${fmt(Math.abs(v), 2)} m/s of it ${v > 0 ? 'downwards' : 'upwards'}`);
</script>

{#snippet outletTable(r: CfdResults)}
  <Table.Root class="text-[13px]">
    <Table.Header>
      <Table.Row>
        <Table.Head class="h-7 px-1 text-right">Outlet</Table.Head>
        <Table.Head class="h-7 px-1">Side</Table.Head>
        <Table.Head class="h-7 px-1 text-right">Flow</Table.Head>
        <Table.Head class="h-7 px-1 text-right">Share</Table.Head>
        <Table.Head class="h-7 px-1 text-right" title="flow ÷ outlet area">Speed</Table.Head>
      </Table.Row>
    </Table.Header>
    <Table.Body>
      {#each r.metrics.outlets.outlets as o (o.outlet)}
        <Table.Row>
          <Table.Cell class="px-1 py-1 text-right tabular-nums">{Math.round(o.outlet) + 1}</Table.Cell>
          <Table.Cell class="px-1 py-1">{o.side}</Table.Cell>
          <Table.Cell class="px-1 py-1 text-right tabular-nums">{fmt(o.flow_lpm, 2)} L/min</Table.Cell>
          <Table.Cell class="px-1 py-1 text-right tabular-nums">{pct(o.share)}</Table.Cell>
          <Table.Cell class="px-1 py-1 text-right tabular-nums">{fmt(o.mean_speed, 1)} m/s</Table.Cell>
        </Table.Row>
      {/each}
    </Table.Body>
  </Table.Root>
  <p class="text-xs"><span class="text-muted-foreground">Left / right balance:</span> {balance(r.metrics.outlets.left_right_balance)}
    <span class="text-muted-foreground">(left {pct(r.metrics.outlets.by_side.left)}, right {pct(r.metrics.outlets.by_side.right)}{r.metrics.outlets.by_side.centre ? `, centre ${pct(r.metrics.outlets.by_side.centre)}` : ''})</span></p>
{/snippet}

<section class="flex flex-col gap-2" aria-live="polite" data-testid="cfd-panel">
  <h2 class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Part-cooling airflow</h2>
  <div class="flex items-center gap-2">
    <div class="flex-1 {ours && st?.state === 'error' && st?.error !== 'cancelled' ? 'text-destructive' : ''}" data-testid="cfd-status">{line}</div>
  </div>
  <div class="flex flex-wrap items-center gap-2">
    <Button variant="outline" disabled={running || !app.summary} onclick={() => app.runCfd(false)}>Check setup</Button>
    <Button disabled={running || !app.summary || !rep || !!rep.refused || !rep.openfoam} onclick={() => app.runCfd(true)}>{res ? 'Solve again' : 'Solve airflow'}</Button>
    {#if running}<Button variant="ghost" onclick={() => app.cancel()}>Cancel</Button>{/if}
  </div>
  {#if rep && !running}
    <p class="text-muted-foreground text-xs">
      A solve is {rep.flows_fraction.length + 1} runs of the flow solver on {rep.mesh === 'fitted' ? 'roughly ' : ''}{rep.solve_cells.toLocaleString()} cells{rep.mesh === 'fitted' ? ` fitted to the surfaces (${fmt(rep.solve_cell_mm, 2)} mm where the air runs)` : ` of ${fmt(rep.solve_cell_mm, 2)} mm`}:
      about {minutes(rep.estimate_s)} on {rep.cores} core{rep.cores > 1 ? 's' : ''} free now.
    </p>
  {/if}
  {#if running && ours}
    <div class="bg-muted relative h-1 overflow-hidden rounded-full" role="progressbar" aria-label="Working">
      <div class="progress-bar bg-primary absolute inset-y-0 w-1/3 rounded-full"></div>
    </div>
    {#if st?.log?.length}<pre bind:this={log} class="bg-muted max-h-28 overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap">{(st?.log || []).slice(-12).join('\n')}</pre>{/if}
  {/if}
  {#if rep && !rep.openfoam}
    <p class="text-xs text-amber-700 dark:text-amber-400" data-testid="no-openfoam">OpenFOAM is not installed on this computer, so the setup can be checked but the flow cannot be solved.</p>
  {/if}
  {#if rep?.refused}<p class="text-destructive text-xs" data-testid="cfd-refused">Will not solve: {rep.refused}</p>{/if}
  {#if flags?.report_stale}
    <p class="text-xs text-amber-700 dark:text-amber-400">The parts or airflow settings changed since this setup was checked. Check it again.</p>
  {/if}
</section>

{#if app.setup}<CfdSettings />{/if}

{#if rep}
  <section class="flex flex-col gap-2" data-testid="cfd-setup">
    <h2 class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Fans found</h2>
    {#if !rep.fans.length}<p class="text-destructive text-xs">No blower fan found. Mark the part-cooling fans as fans in the parts list.</p>{/if}
    {#each rep.fans as f, k (k)}
      <div class="grid grid-cols-[1fr_auto] items-center gap-x-2 gap-y-0.5">
        <span class="min-w-0 truncate font-medium" title={f.name}>{k + 1}. {f.name}</span>
        <NativeSelect.Root size="sm" class="w-48" value={fanChoice(k)} onchange={(e) => setFan(k, (e.currentTarget as HTMLSelectElement).value)} aria-label="Fan type of fan {k + 1}" disabled={app.running}>
          <NativeSelect.Option value="">Auto: {f.type_auto}</NativeSelect.Option>
          {#each Object.keys(rep.fan_types) as t (t)}<NativeSelect.Option value={t}>{t}</NativeSelect.Option>{/each}
        </NativeSelect.Root>
        <span class="text-muted-foreground col-span-2 text-xs">
          Housing {fmt(f.size_mm[0], 0)} × {fmt(f.size_mm[1], 0)} × {fmt(f.size_mm[2], 0)} mm, outlet {fmt(f.width_mm, 1)} × {fmt(f.height_mm, 1)} mm;
          blows into {fmt(rep.inlet_area_mm2[k] ?? 0, 0)} mm² of duct{f.rim ? '' : ' (no rim found: the whole side is taken as the outlet)'}.
        </span>
      </div>
    {/each}
    {#if rep.fans.length}<p class="text-muted-foreground text-xs" title={rep.fan_types[rep.fans[0].type]}>Fan curves: from the maker's free delivery and shut-off pressure; hover for the source.</p>{/if}

    <h2 class="text-muted-foreground mt-1 text-xs font-semibold tracking-wide uppercase">Duct outlets found</h2>
    <p class="text-muted-foreground text-xs">Duct: {fmt(rep.duct_cm3, 1)} cm³ of air. "Misses the nozzle by" is how far the outlet's straight-on direction passes from the nozzle tip.</p>
    {#if rep.outlets.length}
      <Table.Root class="text-[13px]">
        <Table.Header>
          <Table.Row>
            <Table.Head class="h-7 px-1 text-right">#</Table.Head>
            <Table.Head class="h-7 px-1">Side</Table.Head>
            <Table.Head class="h-7 px-1 text-right">Area</Table.Head>
            <Table.Head class="h-7 px-1 text-right">Misses the nozzle by</Table.Head>
            <Table.Head class="h-7 px-1">Points</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {#each rep.outlets as o, i (i)}
            <Table.Row>
              <Table.Cell class="px-1 py-1 text-right tabular-nums">{i + 1}</Table.Cell>
              <Table.Cell class="px-1 py-1">{o.side}</Table.Cell>
              <Table.Cell class="px-1 py-1 text-right tabular-nums">{fmt(o.area_mm2, 1)} mm²</Table.Cell>
              <Table.Cell class="px-1 py-1 text-right tabular-nums">{fmt(o.miss_mm, 1)} mm</Table.Cell>
              <Table.Cell class="text-muted-foreground px-1 py-1 text-xs">{o.aim[0] == null ? 'not at the bed' : 'down at the bed'}</Table.Cell>
            </Table.Row>
          {/each}
        </Table.Body>
      </Table.Root>
    {:else}
      <p class="text-destructive text-xs">No outlets found.</p>
    {/if}
    {#if rep.notes.length}
      <Collapsible.Root open>
        <Collapsible.Trigger class="group text-warn flex items-center gap-1 font-semibold">
          <ChevronRightIcon class="size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          {rep.notes.length} note{rep.notes.length > 1 ? 's' : ''} about the setup
        </Collapsible.Trigger>
        <Collapsible.Content>
          <ul class="mt-1" data-testid="cfd-notes">
            {#each rep.notes as w, i (i)}<li class="text-muted-foreground py-0.5 pl-4 text-xs">{w}</li>{/each}
          </ul>
          <p class="text-muted-foreground pl-4 text-xs">A duct far bigger than the real one, or outlets far from the nozzle, usually means it is joined to a cavity (a heatsink pocket): close that path with a seal under Airflow settings.</p>
        </Collapsible.Content>
      </Collapsible.Root>
    {/if}
  </section>
{/if}

{#if res}
  <section class="flex flex-col gap-2" data-testid="cfd-results">
    <h2 class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Airflow results</h2>
    {#if flags?.results_stale}
      <p class="text-xs text-amber-700 dark:text-amber-400">These results are from before your last changes to the parts or the airflow settings. Solve again to update them.</p>
    {/if}
    <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
      <dt class="text-muted-foreground">Air delivered</dt>
      <dd class="tabular-nums">{fmt(res.total_flow_lpm, 1)} L/min in all</dd>
      {#each res.fans as f, k (k)}
        <dt class="text-muted-foreground">Fan {k + 1}</dt>
        <dd class="tabular-nums">{fmt(f.flow_lpm, 1)} L/min against {fmt(f.pressure_pa, 0)} Pa: {pct(f.flow_lpm / f.free_lpm)} of what it blows into open air ({f.type}{f.speed !== 1 ? ` at ${pct(f.speed)} speed` : ''})</dd>
      {/each}
    </dl>
    <p class="text-muted-foreground text-xs">Numbers below are at this operating point, {res.method}.</p>
    {#if res.notes.length}
      <ul class="text-xs text-amber-700 dark:text-amber-400">{#each res.notes as n, i (i)}<li>{n}</li>{/each}</ul>
    {/if}

    {#if fa}
      <Collapsible.Root>
        <Collapsible.Trigger class="group text-muted-foreground flex items-center gap-1">
          <ChevronRightIcon class="size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          Outlets found by shape (rough)
        </Collapsible.Trigger>
        <Collapsible.Content class="flex flex-col gap-2 pt-1" data-testid="cfd-outlets">
          <p class="text-muted-foreground text-xs">Flow through the openings the setup recognised by their shape. A duct with open chutes has no clear outlets, so treat these as a hint; the air numbers above do not depend on them.</p>
          {@render outletTable(res)}
        </Collapsible.Content>
      </Collapsible.Root>
    {:else}
      {@render outletTable(res)}
    {/if}

    {#if fa}
      <h3 class="mt-1 font-semibold">Where the fans' air goes</h3>
      <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1" data-testid="cfd-fan-air">
        <dt class="text-muted-foreground">To the print</dt>
        <dd class="tabular-nums">{pct(fa.to_print)} of the fans' air, {fmt(fa.to_print_lpm, 1)} L/min
          <div class="text-muted-foreground text-xs">The print zone is the air within {fmt(fa.radius_mm, 0)} mm of the nozzle axis, from the bed up to {fmt(fa.height_mm, 0)} mm. Higher is better. Traced from the air itself, so it does not depend on recognising outlets.</div></dd>
        <dt class="text-muted-foreground">In the print zone</dt>
        <dd class="tabular-nums">{pct(fa.strength)} of the air there is fan air; {fmt(fa.entering_lpm, 1)} L/min enters it in all
          <div class="text-muted-foreground text-xs">The rest is room air the jets drag along. Higher means the cooling is more the fans' own and less sensitive to the room.</div></dd>
        <dt class="text-muted-foreground">Around the heater</dt>
        <dd class="tabular-nums">{fa.to_heater == null ? 'no hotend marked' : `${pct(fa.to_heater)} of the air there is fan air`}
          <div class="text-muted-foreground text-xs">Fan air reaching the heater block cools it instead of the print: lower is better.</div></dd>
      </dl>
    {/if}

    <FanChart sets={[{ name: app.name(app.id) || 'this design', color: 'var(--series-1)', fans: res.fans },
                     ...(cmp ? [{ name: app.name(app.compareId), color: 'var(--series-2)', fans: cmp.fans }] : [])]} />

    <div class="flex items-center gap-2">
      <h3 class="flex-1 font-semibold">Air speed under the nozzle</h3>
      <ToggleGroup.Root type="single" variant="outline" size="sm" value={String(app.plane)}
                        onValueChange={(v) => { if (v) app.plane = +v; }} aria-label="Height above the bed">
        {#each res.plane_heights as h, i (i)}
          <ToggleGroup.Item value={String(i)} class="text-muted-foreground data-[state=on]:bg-foreground/10 data-[state=on]:text-foreground h-7 px-2.5 text-xs">{fmt(h, 0)} mm up</ToggleGroup.Item>
        {/each}
      </ToggleGroup.Root>
    </div>
    <p class="text-muted-foreground text-xs">Seen from above, on a plane {fmt(res.plane_heights[app.plane], 0)} mm over the bed: where the first layers are. The yellow dot is the nozzle; the dashed rings 2 and 10 mm out are where the numbers below are taken. Grey is solid.</p>
    {#if res.planes[app.plane]}
      <HeatMap plane={res.planes[app.plane]} {vmax} title={app.name(app.id) || 'this design'} />
    {/if}
    {#if cmp?.planes[app.plane]}
      <HeatMap plane={cmp.planes[app.plane]} {vmax} title={app.name(app.compareId)} />
    {/if}
    <div class="flex items-center gap-2 text-xs">
      <span class="tabular-nums">0</span>
      <span class="h-2.5 flex-1 rounded-sm" style="background: {RAMP_CSS}"></span>
      <span class="tabular-nums">{vmax} m/s</span>
    </div>

    <h3 class="mt-1 font-semibold">At the nozzle</h3>
    <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
      {#each res.metrics.nozzle as z, i (i)}
        <dt class="text-muted-foreground">{fmt(z.height_mm, 0)} mm above the bed</dt>
        <dd class="tabular-nums">{fmt(z.mean_speed, 2)} m/s on average, {vertical(z.mean_down)}; evenness {pct(z.evenness)}
          {#if i === 0}<div class="text-muted-foreground text-xs">Evenness: the weakest of 8 directions around the nozzle as a share of the strongest. 100 % cools overhangs facing every way alike.</div>{/if}</dd>
      {/each}
      <dt class="text-muted-foreground">On the heater</dt>
      <dd class="tabular-nums">{res.metrics.heater.mean_speed == null ? 'no hotend marked' : `${fmt(res.metrics.heater.mean_speed, 2)} m/s on average, ${fmt(res.metrics.heater.p95_speed ?? 0, 2)} m/s at the most exposed spots`}
        <div class="text-muted-foreground text-xs">Air within 1.5 mm of the hotend's lowest 15 mm (heater block and nozzle). It cools the heater, not the print: lower is better.</div></dd>
      <dt class="text-muted-foreground">Still air in the duct</dt>
      <dd class="tabular-nums">{pct(res.metrics.duct.dead_fraction)} of the duct
        <div class="text-muted-foreground text-xs">Where air moves at under a tenth of the outlets' mean speed: volume that adds nothing but loss and bulk.</div></dd>
    </dl>
  </section>
{/if}

{#if app.compareId}
  <section class="flex flex-col gap-2" data-testid="cfd-compare">
    <h2 class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Compared with {app.name(app.compareId)}</h2>
    {#if !cmp}
      <p class="text-muted-foreground text-xs">{app.name(app.compareId)} has no airflow results yet. Open it and solve its airflow to compare.</p>
    {:else if res}
      <Table.Root class="text-[13px]">
        <Table.Header>
          <Table.Row>
            <Table.Head class="h-7 px-1"></Table.Head>
            <Table.Head class="h-7 max-w-24 truncate px-1 text-right" title={app.name(app.id)}><i class="mr-1 inline-block size-2 rounded-full" style="background: var(--series-1)"></i>this</Table.Head>
            <Table.Head class="h-7 max-w-24 truncate px-1 text-right" title={app.name(app.compareId)}><i class="mr-1 inline-block size-2 rounded-full" style="background: var(--series-2)"></i>other</Table.Head>
            <Table.Head class="h-7 px-1 text-right">this vs other</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {#each ROWS.filter((r) => !(r[0] === 'Left / right' && (res.metrics.fan_air || cmp.metrics.fan_air))) as row (row[0])}
            {@const a = row[2](res)}
            {@const b = row[2](cmp)}
            <Table.Row title={row[1]}>
              <Table.Cell class="px-1 py-1">{row[0]}<div class="text-muted-foreground text-[11px] leading-tight whitespace-normal">{row[1]}</div></Table.Cell>
              <Table.Cell class="px-1 py-1 text-right tabular-nums">{a == null ? '—' : row[3](a)}</Table.Cell>
              <Table.Cell class="px-1 py-1 text-right tabular-nums">{b == null ? '—' : row[3](b)}</Table.Cell>
              <Table.Cell class="px-1 py-1 text-right text-xs">{diff(a, b, row[4], row)}</Table.Cell>
            </Table.Row>
          {/each}
        </Table.Body>
      </Table.Root>
      <p class="text-muted-foreground text-xs">Compare designs solved with the same cell size, fan type and speed: the solver's error is similar for both, so differences are more reliable than the numbers themselves.</p>
    {/if}
  </section>
{/if}

<style>
  .progress-bar { animation: slide 1.4s ease-in-out infinite; }
  @keyframes slide { from { left: -33%; } to { left: 100%; } }
  @media (prefers-reduced-motion: reduce) { .progress-bar { animation: none; left: 0; width: 100%; opacity: .5; } }
</style>
