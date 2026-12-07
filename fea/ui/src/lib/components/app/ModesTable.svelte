<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { axisName, fmt } from '$lib/format';
  import type { Mode } from '$lib/types';
  import * as Table from '$lib/components/ui/table';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import DataTable from './parts/DataTable.svelte';
  import Hint from './parts/Hint.svelte';

  const res = $derived(app.results);
  const cmp = $derived(app.compare);

  function dirText(m: Mode) {
    const r = res!;
    const d = m.nozzle_dir, v = [Math.abs(d.along_rail), Math.abs(d.across_rail), Math.abs(d.third)];
    const tot = Math.hypot(...v) || 1, f = r.frame;
    const names = [`${axisName(f.axis)} (along rail)`, axisName(f.radial), axisName(f.lateral)];
    const i = v.indexOf(Math.max(...v));
    return tot < 1e-9 ? '—' : `${names[i]} ${fmt(100 * (v[i] / tot) ** 2, 0)}%`;
  }
  // Pair each mode with the compared design's mode that moves the same way:
  // same direction of shake that excites it, same motion at the nozzle, similar
  // frequency. Both designs must sit the same way round in their CAD.
  const unit = (v: number[]) => { const n = Math.hypot(...v) || 1; return v.map((x) => x / n); };
  const dot = (a: number[], b: number[]) => a.reduce((s, x, i) => s + x * b[i], 0);
  const pairs = $derived.by(() => {
    const out = new Map<number, Mode>();
    if (!res || !cmp) return out;
    const scores: [number, number, number][] = [];
    res.modes.forEach((a, i) => cmp.modes.forEach((b, j) => {
      const alike = Math.abs(dot(unit(a.participation), unit(b.participation)) + dot(unit(a.nozzle), unit(b.nozzle))) / 2;
      scores.push([alike * Math.exp(-Math.abs(Math.log(a.freq_hz / b.freq_hz))), i, j]);
    }));
    const usedA = new Set<number>(), usedB = new Set<number>();
    for (const [s, i, j] of scores.sort((x, y) => y[0] - x[0])) {
      if (s < 0.45) break;
      if (usedA.has(i) || usedB.has(j)) continue;
      usedA.add(i); usedB.add(j); out.set(i, cmp.modes[j]);
    }
    return out;
  });
  const energy = (m: Mode) =>
    Object.entries(m.energy).slice(0, 3).map(([k, v]) => `${k} ${fmt(100 * v, 0)}%`).join(' · ') || 'not available';
</script>

{#if res}
  <DataTable>
    <Table.Header>
      <Table.Row>
        <Table.Head data-num>#</Table.Head>
        <Table.Head data-num>Hz</Table.Head>
        {#if cmp}
          <Table.Head data-num>
            <Tooltip.Root>
              <Tooltip.Trigger class="cursor-help">vs compare</Tooltip.Trigger>
              <Tooltip.Content class="max-w-64">The compared design's mode that moves the same way, if it has one</Tooltip.Content>
            </Tooltip.Root>
          </Table.Head>
        {/if}
        <Table.Head>Nozzle moves</Table.Head>
      </Table.Row>
    </Table.Header>
    <Table.Body>
      {#each res.modes as m, k (k)}
        {@const other = pairs.get(k)}
        <Table.Row
          class="cursor-pointer"
          data-state={k === app.mode ? 'selected' : undefined}
          tabindex={0}
          aria-label="Show mode {m.index}"
          onclick={() => app.showMode(k)}
          onkeydown={(e: KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); app.showMode(k); } }}
        >
          <Table.Cell data-num class="align-top">{m.index}</Table.Cell>
          <Table.Cell data-num class="align-top">{fmt(m.freq_hz)}</Table.Cell>
          {#if cmp}
            <Table.Cell data-num class="align-top">
              {#if other}
                {fmt(other.freq_hz)}
                <Hint as="span">({m.freq_hz >= other.freq_hz ? '+' : ''}{fmt(100 * (m.freq_hz / other.freq_hz - 1), 0)}%)</Hint>
              {:else}
                <Hint as="span" title="No mode of the compared design moves like this one">—</Hint>
              {/if}
            </Table.Cell>
          {/if}
          <Table.Cell class="align-top whitespace-normal">
            {dirText(m)}
            <Hint as="div" class="[overflow-wrap:anywhere]">Flexing: {energy(m)}</Hint>
          </Table.Cell>
        </Table.Row>
      {/each}
    </Table.Body>
  </DataTable>
{/if}
