<script lang="ts">
  import { fmt } from '$lib/format';
  import type { CfdFanResult } from '$lib/types';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';
  import Swatch from './parts/Swatch.svelte';

  /** each set: one design's fans, drawn in one colour */
  let { sets }: { sets: { name: string; color: string; fans: CfdFanResult[] }[] } = $props();

  let width = $state(376);
  const H = 190, m = { l: 40, r: 10, t: 10, b: 26 };
  const W = $derived(Math.max(220, width));
  const xmax = $derived(Math.max(1, ...sets.flatMap((s) => s.fans.map((f) => f.free_lpm))) * 1.02);
  const ymax = $derived.by(() => {
    const top = Math.max(1, ...sets.flatMap((s) => s.fans.flatMap((f) => [...f.fan_curve.map((p) => p[1]), f.pressure_pa])));
    const step = [10, 20, 25, 50, 100, 200].find((x) => (top * 1.1) / x <= 5) || 500;
    return Math.ceil((top * 1.1) / step) * step;
  });
  const ticksY = $derived.by(() => {
    const step = [10, 20, 25, 50, 100, 200].find((x) => ymax / x <= 5) || 500, out = [];
    for (let v = 0; v <= ymax + 1e-9; v += step) out.push(v);
    return out;
  });
  const ticksX = $derived.by(() => {
    const step = [1, 2, 5, 10, 20, 50].find((x) => xmax / x <= 6) || 100, out = [];
    for (let v = 0; v <= xmax; v += step) out.push(v);
    return out;
  });
  const X = (v: number) => m.l + (v / xmax) * (W - m.l - m.r);
  const Y = (v: number) => H - m.b - (Math.min(v, ymax) / ymax) * (H - m.t - m.b);
  const path = (pts: [number, number][]) => {
    let d = '';
    for (const [x, y] of pts) {
      if (y > ymax * 1.02) { d += `L${X(x).toFixed(1)},${Y(ymax).toFixed(1)}`; break; }
      d += `${d ? 'L' : 'M'}${X(x).toFixed(1)},${Y(y).toFixed(1)}`;
    }
    return d;
  };
</script>

<figure bind:clientWidth={width}>
  <SectionHeading as="figcaption" sub class="mb-1">Fan and duct: where they meet is what the fan delivers
    <Hint as="span" class="block font-normal">pressure (Pa) against flow through each fan (L/min)</Hint></SectionHeading>
  <Hint as="div" class="mb-0.5 flex flex-wrap gap-x-3">
    <Swatch kind="line" color="currentColor">fan curve</Swatch>
    <Swatch kind="line" dashed color="currentColor">pressure the duct needs</Swatch>
    {#each sets as s (s.name + s.color)}
      <Swatch kind="dot" color={s.color}>{s.name}</Swatch>
    {/each}
  </Hint>
  <svg width={W} height={H} viewBox="0 0 {W} {H}" class="block overflow-visible" role="img"
       aria-label="Fan curves and duct curves, pressure in pascal against flow in litres per minute">
    <g class="fill-muted-foreground text-[10px] tabular-nums">
      {#each ticksY as v (v)}
        <line x1={m.l} x2={W - m.r} y1={Y(v)} y2={Y(v)} class="stroke-border" stroke-width="1" />
        <text x={m.l - 5} y={Y(v) + 3} text-anchor="end">{v}</text>
      {/each}
      {#each ticksX as v, i (v)}
        <text x={X(v)} y={H - 10} text-anchor="middle">{v}</text>
        {#if i === ticksX.length - 1}<text x={W - m.r} y={H} text-anchor="end">L/min per fan</text>{/if}
      {/each}
    </g>
    {#each sets as s (s.name + s.color)}
      {#each s.fans as f, k (k)}
        <path d={path(f.fan_curve)} fill="none" stroke={s.color} stroke-width="2" stroke-linejoin="round" />
        <path d={path(f.duct_curve)} fill="none" stroke={s.color} stroke-width="2" stroke-dasharray="5 4" />
      {/each}
    {/each}
    <!-- points on top of every curve -->
    {#each sets as s (s.name + s.color)}
      {#each s.fans as f, k (k)}
        {#each f.solved as [x, y], j (j)}
          {#if y <= ymax}<circle cx={X(x)} cy={Y(y)} r="3" fill="var(--card)" stroke={s.color} stroke-width="1.5"><title>solved: {fmt(x, 1)} L/min needs {fmt(y, 0)} Pa</title></circle>{/if}
        {/each}
        <circle cx={X(f.flow_lpm)} cy={Y(f.pressure_pa)} r="5" fill={s.color} class="stroke-card" stroke-width="2">
          <title>{s.name}, {f.name}: {fmt(f.flow_lpm, 1)} L/min at {fmt(f.pressure_pa, 0)} Pa</title>
        </circle>
      {/each}
    {/each}
  </svg>
</figure>
