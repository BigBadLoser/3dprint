<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { axisName, fmt } from '$lib/format';
  import type { Mode } from '$lib/types';
  import * as Table from '$lib/components/ui/table';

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
  <Table.Root class="text-[13px]">
    <Table.Header>
      <Table.Row>
        <Table.Head class="h-7 px-1 text-right">#</Table.Head>
        <Table.Head class="h-7 px-1 text-right">Hz</Table.Head>
        {#if cmp}<Table.Head class="h-7 px-1 text-right" title="The compared design's mode that moves the same way, if it has one">vs compare</Table.Head>{/if}
        <Table.Head class="h-7 px-1">Nozzle moves</Table.Head>
      </Table.Row>
    </Table.Header>
    <Table.Body>
      {#each res.modes as m, k (k)}
        {@const other = pairs.get(k)}
        <Table.Row
          class="cursor-pointer {k === app.mode ? 'bg-muted' : ''}"
          data-state={k === app.mode ? 'selected' : undefined}
          tabindex={0}
          aria-label="Show mode {m.index}"
          onclick={() => app.showMode(k)}
          onkeydown={(e: KeyboardEvent) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); app.showMode(k); } }}
        >
          <Table.Cell class="px-1 py-1 text-right align-top tabular-nums">{m.index}</Table.Cell>
          <Table.Cell class="px-1 py-1 text-right align-top tabular-nums">{fmt(m.freq_hz)}</Table.Cell>
          {#if cmp}
            <Table.Cell class="px-1 py-1 text-right align-top whitespace-nowrap tabular-nums">
              {#if other}
                {fmt(other.freq_hz)}
                <span class="text-muted-foreground text-xs">({m.freq_hz >= other.freq_hz ? '+' : ''}{fmt(100 * (m.freq_hz / other.freq_hz - 1), 0)}%)</span>
              {:else}
                <span class="text-muted-foreground" title="No mode of the compared design moves like this one">—</span>
              {/if}
            </Table.Cell>
          {/if}
          <Table.Cell class="px-1 py-1 align-top whitespace-normal">
            {dirText(m)}
            <div class="text-muted-foreground text-xs [overflow-wrap:anywhere]">Flexing: {energy(m)}</div>
          </Table.Cell>
        </Table.Row>
      {/each}
    </Table.Body>
  </Table.Root>
{/if}
