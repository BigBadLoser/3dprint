<script lang="ts">
  import { app, type Where } from '$lib/state.svelte';
  import { axisName, fmt, onGrid, resample, shaperName } from '$lib/format';
  import type { ShaperRec } from '$lib/types';
  import ResponseChart, { type Series } from './ResponseChart.svelte';
  import ModesTable from './ModesTable.svelte';
  import FitBox from './FitBox.svelte';
  import * as ToggleGroup from '$lib/components/ui/toggle-group';
  import { Switch } from '$lib/components/ui/switch';
  import { Label } from '$lib/components/ui/label';
  import { Button } from '$lib/components/ui/button';
  import * as Table from '$lib/components/ui/table';
  import DataTable from './parts/DataTable.svelte';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';

  type Axis = 'x' | 'y';
  const res = $derived(app.results);

  const charts = $derived.by(() => {
    const r = res;
    if (!r) return [];
    const cmp = app.compare, f = r.frf.freq_hz;
    const ax = axisName(r.frame.axis), across = axisName(r.frame.travel || r.frame.radial);
    const yLabel = r.gantry ? `Gantry move (${across})` : `Rail shaken sideways (${across})`;
    return ([['x', `Move along the rail (${ax})`], ['y', yLabel]] as [Axis, string][]).map(([key, label]) => {
      const meas = r.measured?.[key];
      const hasSensor = !!r.frf_sensor?.[key];
      // what was measured is the accelerometer, so that is the default when a measurement is shown
      const where: Where = hasSensor ? (app.where[key] ?? (meas ? 'sensor' : 'nozzle')) : 'nozzle';
      const at = where === 'sensor';
      const curve = (q: typeof r) => (at ? q.frf_sensor?.[key] : q.frf[key]);
      const shaper = (q: typeof r) => (at ? q.shaper_sensor?.[key] : q.shaper?.[key]);

      const own = curve(r)!;
      const series: Series[] = [{ name: app.name(app.id), color: 'var(--series-1)', y: own }];
      let missing = '';
      if (cmp) {
        const cy = curve(cmp);
        if (cy) series.push({ name: app.name(app.compareId), color: 'var(--series-2)', y: onGrid(cmp.frf.freq_hz, cy, f) });
        else missing = `${app.name(app.compareId)} has no response at the accelerometer. Run it again to get one.`;
      }
      if (meas) {
        // a measurement has no absolute scale: bring it to the model's peak to compare shapes
        const amp = resample(meas.freq_hz, meas.amp ?? meas.psd.map(Math.sqrt), f);
        const k = Math.max(...own) / (Math.max(...amp.filter(Number.isFinite)) || 1);
        series.push({ name: 'measured (scaled)', color: 'var(--series-ref)', y: amp.map((v) => v * k) });
      }
      const rows: [string, ShaperRec | undefined][] = [[app.name(app.id), shaper(r)]];
      if (cmp && !missing) rows.push([app.name(app.compareId), shaper(cmp)]);
      if (meas) rows.push(['measured', meas.shaper]);
      const title = `${label}: ${at ? 'accelerometer' : 'nozzle'} motion ÷ commanded motion`;
      return { key, title, series, hasSensor, where, meas, missing, rows: rows.filter((x): x is [string, ShaperRec] => !!x[1]) };
    });
  });

  const best = (rec: ShaperRec) => rec.shapers.find((x) => x.name === rec.best) ?? rec.shapers[0];
  let inputs = $state<Record<string, HTMLInputElement>>({});
</script>

{#if res}
  <section class="flex flex-col gap-3" data-testid="results">
    <div class="flex items-center gap-2">
      <SectionHeading class="flex-1">Response</SectionHeading>
      <Switch id="log-scale" size="sm" bind:checked={app.logScale} />
      <Label for="log-scale">Log scale</Label>
    </div>

    {#each charts as c (c.key)}
      <div class="flex flex-col gap-1.5">
        {#snippet controls()}
        {#if c.hasSensor}
          <ToggleGroup.Root
            class="mb-1"
            type="single"
            variant="outline"
            size="sm"
            value={c.where}
            onValueChange={(v) => { if (v) app.where[c.key] = v as Where; }}
            aria-label="Where the response is taken"
          >
            <ToggleGroup.Item value="nozzle">At the nozzle</ToggleGroup.Item>
            <ToggleGroup.Item value="sensor">At the accelerometer</ToggleGroup.Item>
          </ToggleGroup.Root>
        {/if}
        {/snippet}
        <ResponseChart title={c.title} freq={res.frf.freq_hz} series={c.series} log={app.logScale} {controls} />
        {#if c.missing}<Hint>{c.missing}</Hint>{/if}
        <div>
          <DataTable>
            <Table.Caption class="mt-0 mb-1 caption-top text-left text-xs">Suggested input shaper (Klipper's method)</Table.Caption>
            <Table.Body>
              {#each c.rows as [n, rec] (n)}
                {@const sh = best(rec)}
                <Table.Row>
                  <Table.Head class="max-w-[130px] truncate" title={n}>{n}</Table.Head>
                  <Table.Cell>{shaperName(sh.name)} at {fmt(sh.freq, 1)} Hz</Table.Cell>
                  <Table.Cell data-num>up to {Math.round(sh.max_accel).toLocaleString()} mm/s²</Table.Cell>
                </Table.Row>
              {/each}
            </Table.Body>
          </DataTable>
          <div class="mt-1.5">
            {#if c.meas}
              <Button variant="outline" size="xs" onclick={() => app.setMeasured(c.key, null)}>Remove measured data</Button>
            {:else}
              <Button variant="outline" size="xs" onclick={() => inputs[c.key]?.click()}>Overlay a measured resonance CSV</Button>
              <input
                bind:this={inputs[c.key]}
                type="file"
                accept=".csv"
                hidden
                data-measure={c.key}
                onchange={(e) => {
                  const inp = e.currentTarget as HTMLInputElement, file = inp.files?.[0];
                  inp.value = '';
                  if (file) app.setMeasured(c.key, file);
                }}
              />
            {/if}
          </div>
        </div>
      </div>
    {/each}

    {#if res.measured?.x || res.measured?.y || app.fit}<FitBox />{/if}

    <SectionHeading class="mt-1">Modes</SectionHeading>
    <ModesTable />
  </section>
{/if}
