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
  const energy = (m: Mode) =>
    Object.entries(m.energy).slice(0, 3).map(([k, v]) => `${k} ${fmt(100 * v, 0)}%`).join(' · ') || 'not available';
</script>

{#if res}
  <Table.Root class="text-[13px]">
    <Table.Header>
      <Table.Row>
        <Table.Head class="h-7 px-1 text-right">#</Table.Head>
        <Table.Head class="h-7 px-1 text-right">Hz</Table.Head>
        {#if cmp}<Table.Head class="h-7 px-1 text-right" title="Paired by mode number, not by what moves">vs compare</Table.Head>{/if}
        <Table.Head class="h-7 px-1">Nozzle moves</Table.Head>
      </Table.Row>
    </Table.Header>
    <Table.Body>
      {#each res.modes as m, k (k)}
        {@const other = cmp?.modes[k]}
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
