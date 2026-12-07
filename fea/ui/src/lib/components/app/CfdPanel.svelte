<script lang="ts">
  import JobLog from './JobLog.svelte';
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import type { CfdResults } from '$lib/types';
  import * as Table from '$lib/components/ui/table';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import * as ToggleGroup from '$lib/components/ui/toggle-group';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import { Button } from '$lib/components/ui/button';
  import DataTable from './parts/DataTable.svelte';
  import DefList from './parts/DefList.svelte';
  import Def from './parts/Def.svelte';
  import Disclosure from './parts/Disclosure.svelte';
  import Hint from './parts/Hint.svelte';
  import Notice from './parts/Notice.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';
  import Swatch from './parts/Swatch.svelte';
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
  const failed = $derived(ours && st?.state === 'error' && st?.error !== 'cancelled');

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
  <DataTable>
    <Table.Header>
      <Table.Row>
        <Table.Head data-num>Outlet</Table.Head>
        <Table.Head>Side</Table.Head>
        <Table.Head data-num>Flow</Table.Head>
        <Table.Head data-num>Share</Table.Head>
        <Table.Head data-num>
          <Tooltip.Root>
            <Tooltip.Trigger class="cursor-help">Speed</Tooltip.Trigger>
            <Tooltip.Content>flow ÷ outlet area</Tooltip.Content>
          </Tooltip.Root>
        </Table.Head>
      </Table.Row>
    </Table.Header>
    <Table.Body>
      {#each r.metrics.outlets.outlets as o (o.outlet)}
        <Table.Row>
          <Table.Cell data-num>{Math.round(o.outlet) + 1}</Table.Cell>
          <Table.Cell>{o.side}</Table.Cell>
          <Table.Cell data-num>{fmt(o.flow_lpm, 2)} L/min</Table.Cell>
          <Table.Cell data-num>{pct(o.share)}</Table.Cell>
          <Table.Cell data-num>{fmt(o.mean_speed, 1)} m/s</Table.Cell>
        </Table.Row>
      {/each}
    </Table.Body>
  </DataTable>
  <Hint>Left / right balance: <span class="text-foreground">{balance(r.metrics.outlets.left_right_balance)}</span>
    (left {pct(r.metrics.outlets.by_side.left)}, right {pct(r.metrics.outlets.by_side.right)}{r.metrics.outlets.by_side.centre ? `, centre ${pct(r.metrics.outlets.by_side.centre)}` : ''})</Hint>
{/snippet}

<section class="flex flex-col gap-2" aria-live="polite" data-testid="cfd-panel">
  <SectionHeading>Part-cooling airflow</SectionHeading>
  {#if failed}
    <Notice tone="error" data-testid="cfd-status">{line}</Notice>
  {:else}
    <div data-testid="cfd-status">{line}</div>
  {/if}
  <div class="flex flex-wrap items-center gap-2">
    <Button variant="outline" disabled={running || !app.summary} onclick={() => app.runCfd(false)}>Check setup</Button>
    <Button disabled={running || !app.summary || !rep || !!rep.refused || !rep.openfoam} onclick={() => app.runCfd(true)}>{res ? 'Solve again' : 'Solve airflow'}</Button>
    {#if running}<Button variant="ghost" onclick={() => app.cancel()}>Cancel</Button>{/if}
  </div>
  {#if rep && !running}
    <Hint>
      A solve is {rep.flows_fraction.length + 1} runs of the flow solver on {rep.mesh === 'fitted' ? 'roughly ' : ''}{rep.solve_cells.toLocaleString()} cells{rep.mesh === 'fitted' ? ` fitted to the surfaces (${fmt(rep.solve_cell_mm, 2)} mm where the air runs)` : ` of ${fmt(rep.solve_cell_mm, 2)} mm`}:
      about {minutes(rep.estimate_s)} on {rep.cores} core{rep.cores > 1 ? 's' : ''} free now.
    </Hint>
  {/if}
  {#if running && ours}
    <JobLog status={st} />
  {/if}
  {#if rep && !rep.openfoam}
    <Notice data-testid="no-openfoam">OpenFOAM is not installed on this computer, so the setup can be checked but the flow cannot be solved.</Notice>
  {/if}
  {#if rep?.refused}<Notice tone="error" data-testid="cfd-refused">Will not solve: {rep.refused}</Notice>{/if}
  {#if flags?.report_stale}
    <Notice>The parts or airflow settings changed since this setup was checked. Check it again.</Notice>
  {/if}
</section>

{#if app.setup}<CfdSettings />{/if}

{#if rep}
  <section class="flex flex-col gap-2" data-testid="cfd-setup">
    <SectionHeading>Fans found</SectionHeading>
    {#if !rep.fans.length}<Notice tone="error">No blower fan found. Mark the part-cooling fans as fans in the parts list.</Notice>{/if}
    {#each rep.fans as f, k (k)}
      <div class="grid grid-cols-[1fr_auto] items-center gap-x-2 gap-y-0.5">
        <span class="min-w-0 truncate font-medium" title={f.name}>{k + 1}. {f.name}</span>
        <NativeSelect.Root size="sm" class="w-48" value={fanChoice(k)} onchange={(e) => setFan(k, (e.currentTarget as HTMLSelectElement).value)} aria-label="Fan type of fan {k + 1}" disabled={app.running}>
          <NativeSelect.Option value="">Auto: {f.type_auto}</NativeSelect.Option>
          {#each Object.keys(rep.fan_types) as t (t)}<NativeSelect.Option value={t}>{t}</NativeSelect.Option>{/each}
        </NativeSelect.Root>
        <Hint class="col-span-2">
          Housing {fmt(f.size_mm[0], 0)} × {fmt(f.size_mm[1], 0)} × {fmt(f.size_mm[2], 0)} mm, outlet {fmt(f.width_mm, 1)} × {fmt(f.height_mm, 1)} mm;
          blows into {fmt(rep.inlet_area_mm2[k] ?? 0, 0)} mm² of duct{f.rim ? '' : ' (no rim found: the whole side is taken as the outlet)'}.
        </Hint>
      </div>
    {/each}
    {#if rep.fans.length}
      <Tooltip.Root>
        <Tooltip.Trigger class="text-left"><Hint as="span">Fan curves: from the maker's free delivery and shut-off pressure; hover for the source.</Hint></Tooltip.Trigger>
        <Tooltip.Content class="max-w-64">{rep.fan_types[rep.fans[0].type]}</Tooltip.Content>
      </Tooltip.Root>
    {/if}

    <SectionHeading class="mt-1">Duct outlets found</SectionHeading>
    <Hint>Duct: {fmt(rep.duct_cm3, 1)} cm³ of air. "Misses the nozzle by" is how far the outlet's straight-on direction passes from the nozzle tip.</Hint>
    {#if rep.outlets.length}
      <DataTable>
        <Table.Header>
          <Table.Row>
            <Table.Head data-num>#</Table.Head>
            <Table.Head>Side</Table.Head>
            <Table.Head data-num>Area</Table.Head>
            <Table.Head data-num>Misses the nozzle by</Table.Head>
            <Table.Head>Points</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {#each rep.outlets as o, i (i)}
            <Table.Row>
              <Table.Cell data-num>{i + 1}</Table.Cell>
              <Table.Cell>{o.side}</Table.Cell>
              <Table.Cell data-num>{fmt(o.area_mm2, 1)} mm²</Table.Cell>
              <Table.Cell data-num>{fmt(o.miss_mm, 1)} mm</Table.Cell>
              <Table.Cell><Hint as="span">{o.aim[0] == null ? 'not at the bed' : 'down at the bed'}</Hint></Table.Cell>
            </Table.Row>
          {/each}
        </Table.Body>
      </DataTable>
    {:else}
      <Notice tone="error">No outlets found.</Notice>
    {/if}
    {#if rep.notes.length}
      <Disclosure open tone="warn">
        {#snippet title()}{rep.notes.length} note{rep.notes.length > 1 ? 's' : ''} about the setup{/snippet}
        <ul class="mt-1" data-testid="cfd-notes">
          {#each rep.notes as w, i (i)}<Hint as="li" class="py-0.5 pl-4">{w}</Hint>{/each}
        </ul>
        <Hint class="pl-4">A duct far bigger than the real one, or outlets far from the nozzle, usually means it is joined to a cavity (a heatsink pocket): close that path with a seal under Airflow settings.</Hint>
      </Disclosure>
    {/if}
  </section>
{/if}

{#if res}
  <section class="flex flex-col gap-2" data-testid="cfd-results">
    <SectionHeading>Airflow results</SectionHeading>
    {#if flags?.results_stale}
      <Notice>These results are from before your last changes to the parts or the airflow settings. Solve again to update them.</Notice>
    {/if}
    <DefList class="gap-y-0.5">
      <Def name="Air delivered">{fmt(res.total_flow_lpm, 1)} L/min in all</Def>
      {#each res.fans as f, k (k)}
        <Def name="Fan {k + 1}">{fmt(f.flow_lpm, 1)} L/min against {fmt(f.pressure_pa, 0)} Pa: {pct(f.flow_lpm / f.free_lpm)} of what it blows into open air ({f.type}{f.speed !== 1 ? ` at ${pct(f.speed)} speed` : ''})</Def>
      {/each}
    </DefList>
    <Hint>Numbers below are at this operating point, {res.method}.</Hint>
    {#if res.notes.length}
      <Notice><ul>{#each res.notes as n, i (i)}<li>{n}</li>{/each}</ul></Notice>
    {/if}

    {#if fa}
      <Disclosure tone="quiet" contentClass="flex flex-col gap-2 pt-1" contentProps={{ 'data-testid': 'cfd-outlets' }}>
        {#snippet title()}Outlets found by shape (rough){/snippet}
        <Hint>Flow through the openings the setup recognised by their shape. A duct with open chutes has no clear outlets, so treat these as a hint; the air numbers above do not depend on them.</Hint>
        {@render outletTable(res)}
      </Disclosure>
    {:else}
      {@render outletTable(res)}
    {/if}

    {#if fa}
      <SectionHeading as="h3" sub class="mt-1">Where the fans' air goes</SectionHeading>
      <DefList data-testid="cfd-fan-air">
        <Def name="To the print">{pct(fa.to_print)} of the fans' air, {fmt(fa.to_print_lpm, 1)} L/min
          <Hint as="div">The print zone is the air within {fmt(fa.radius_mm, 0)} mm of the nozzle axis, from the bed up to {fmt(fa.height_mm, 0)} mm. Higher is better. Traced from the air itself, so it does not depend on recognising outlets.</Hint></Def>
        <Def name="In the print zone">{pct(fa.strength)} of the air there is fan air; {fmt(fa.entering_lpm, 1)} L/min enters it in all
          <Hint as="div">The rest is room air the jets drag along. Higher means the cooling is more the fans' own and less sensitive to the room.</Hint></Def>
        <Def name="Around the heater">{fa.to_heater == null ? 'no hotend marked' : `${pct(fa.to_heater)} of the air there is fan air`}
          <Hint as="div">Fan air reaching the heater block cools it instead of the print: lower is better.</Hint></Def>
      </DefList>
    {/if}

    <FanChart sets={[{ name: app.name(app.id) || 'this design', color: 'var(--series-1)', fans: res.fans },
                     ...(cmp ? [{ name: app.name(app.compareId), color: 'var(--series-2)', fans: cmp.fans }] : [])]} />

    <div class="flex items-center gap-2">
      <SectionHeading as="h3" sub class="flex-1">Air speed under the nozzle</SectionHeading>
      <ToggleGroup.Root type="single" variant="outline" size="sm" value={String(app.plane)}
                        onValueChange={(v) => { if (v) app.plane = +v; }} aria-label="Height above the bed">
        {#each res.plane_heights as h, i (i)}
          <ToggleGroup.Item value={String(i)}>{fmt(h, 0)} mm up</ToggleGroup.Item>
        {/each}
      </ToggleGroup.Root>
    </div>
    <Hint>Seen from above, on a plane {fmt(res.plane_heights[app.plane], 0)} mm over the bed: where the first layers are. The yellow dot is the nozzle; the dashed rings 2 and 10 mm out are where the numbers below are taken. Grey is solid.</Hint>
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

    <SectionHeading as="h3" sub class="mt-1">At the nozzle</SectionHeading>
    <DefList>
      {#each res.metrics.nozzle as z, i (i)}
        <Def name="{fmt(z.height_mm, 0)} mm above the bed">{fmt(z.mean_speed, 2)} m/s on average, {vertical(z.mean_down)}; evenness {pct(z.evenness)}
          {#if i === 0}<Hint as="div">Evenness: the weakest of 8 directions around the nozzle as a share of the strongest. 100 % cools overhangs facing every way alike.</Hint>{/if}</Def>
      {/each}
      <Def name="On the heater">{res.metrics.heater.mean_speed == null ? 'no hotend marked' : `${fmt(res.metrics.heater.mean_speed, 2)} m/s on average, ${fmt(res.metrics.heater.p95_speed ?? 0, 2)} m/s at the most exposed spots`}
        <Hint as="div">Air within 1.5 mm of the hotend's lowest 15 mm (heater block and nozzle). It cools the heater, not the print: lower is better.</Hint></Def>
      <Def name="Still air in the duct">{pct(res.metrics.duct.dead_fraction)} of the duct
        <Hint as="div">Where air moves at under a tenth of the outlets' mean speed: volume that adds nothing but loss and bulk.</Hint></Def>
    </DefList>
  </section>
{/if}

{#if app.compareId}
  <section class="flex flex-col gap-2" data-testid="cfd-compare">
    <SectionHeading>Compared with {app.name(app.compareId)}</SectionHeading>
    {#if !cmp}
      <Hint>{app.name(app.compareId)} has no airflow results yet. Open it and solve its airflow to compare.</Hint>
    {:else if res}
      <DataTable>
        <Table.Header>
          <Table.Row>
            <Table.Head></Table.Head>
            <Table.Head data-num class="max-w-24 truncate" title={app.name(app.id)}><Swatch kind="dot" small color="var(--series-1)">this</Swatch></Table.Head>
            <Table.Head data-num class="max-w-24 truncate" title={app.name(app.compareId)}><Swatch kind="dot" small color="var(--series-2)">other</Swatch></Table.Head>
            <Table.Head data-num>this vs other</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {#each ROWS.filter((r) => !(r[0] === 'Left / right' && (res.metrics.fan_air || cmp.metrics.fan_air))) as row (row[0])}
            {@const a = row[2](res)}
            {@const b = row[2](cmp)}
            <Table.Row>
              <Table.Cell>{row[0]}<Hint as="div" class="leading-tight whitespace-normal">{row[1]}</Hint></Table.Cell>
              <Table.Cell data-num>{a == null ? '—' : row[3](a)}</Table.Cell>
              <Table.Cell data-num>{b == null ? '—' : row[3](b)}</Table.Cell>
              <Table.Cell data-num class="text-xs">{diff(a, b, row[4], row)}</Table.Cell>
            </Table.Row>
          {/each}
        </Table.Body>
      </DataTable>
      <Hint>Compare designs solved with the same cell size, fan type and speed: the solver's error is similar for both, so differences are more reliable than the numbers themselves.</Hint>
    {/if}
  </section>
{/if}
