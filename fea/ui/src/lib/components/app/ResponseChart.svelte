<script lang="ts" module>
  export interface Series {
    name: string;
    /** a CSS colour, normally var(--series-1) etc. */
    color: string;
    /** one value per frequency; NaN where there is no data */
    y: number[];
  }
</script>

<script lang="ts">
  import type { Snippet } from 'svelte';
  import { fmt } from '$lib/format';

  let { title, freq, series, log = false, controls }:
    { title: string; freq: number[]; series: Series[]; log?: boolean; controls?: Snippet } = $props();

  let width = $state(376);
  const H = 180, m = { l: 40, r: 10, t: 14, b: 22 };
  const W = $derived(Math.max(200, width));

  const finite = (ys: number[]) => ys.filter((v) => Number.isFinite(v));
  const all = $derived(series.flatMap((s) => finite(s.y)));
  const xmax = $derived(freq[freq.length - 1] || 1);

  // y scale: linear from 0, or logarithmic over the decades the data covers
  const scale = $derived.by(() => {
    const top = Math.max(...all, 0);
    if (!log) {
      const ymax = Math.max(2, top) * 1.12;
      const step = [1, 2, 5, 10, 20, 50, 100].find((s) => ymax / s <= 5) || 200;
      const ticks: number[] = [];
      for (let v = 0; v <= ymax; v += step) ticks.push(v);
      return { lo: 0, hi: ymax, ticks };
    }
    const hi = 10 ** Math.ceil(Math.log10(Math.max(top * 1.12, 1e-6)));
    const pos = all.filter((v) => v > 0);
    const smallest = pos.length ? Math.min(...pos) : hi / 1000;
    // at most four decades below the top: below that is numerical noise
    const lo = Math.max(10 ** Math.floor(Math.log10(smallest)), hi / 1e4);
    const ticks: number[] = [];
    for (let v = lo; v <= hi * 1.0001; v *= 10) ticks.push(v);
    return { lo, hi, ticks };
  });

  const X = (v: number) => m.l + (v / xmax) * (W - m.l - m.r);
  const Y = (v: number) => {
    const { lo, hi } = scale, h = H - m.t - m.b;
    if (!log) return H - m.b - (v / hi) * h;
    const c = Math.min(Math.max(v, lo), hi);
    return H - m.b - (Math.log10(c / lo) / Math.log10(hi / lo)) * h;
  };

  const ticksX = $derived.by(() => {
    const out: number[] = [], step = xmax > 400 ? 100 : 50;
    for (let v = 0; v <= xmax; v += step) out.push(v);
    return out;
  });

  const tickLabel = (v: number) => (v >= 1 ? String(Math.round(v)) : String(+v.toPrecision(1))) + '×';

  function path(y: number[]) {
    let d = '', pen = false;
    for (let i = 0; i < y.length; i++) {
      if (!Number.isFinite(y[i])) { pen = false; continue; }
      d += `${pen ? 'L' : 'M'}${X(freq[i]).toFixed(1)},${Y(y[i]).toFixed(1)}`;
      pen = true;
    }
    return d;
  }

  // a few peak frequencies, labelled on the curve
  function peaks(y: number[]): [number, number][] {
    const out: [number, number][] = [];
    if (!log) {
      for (let i = 1; i < y.length - 1; i++) if (y[i] > y[i - 1] && y[i] >= y[i + 1] && y[i] > 1.3) out.push([y[i], freq[i]]);
      return out.sort((a, b) => b[0] - a[0]).slice(0, 3);
    }
    // on a log axis the small peaks are visible too: label those that stand clear of the valleys either side
    for (let i = 1; i < y.length - 1; i++) {
      if (!(y[i] > y[i - 1] && y[i] >= y[i + 1]) || !Number.isFinite(y[i]) || y[i] < scale.lo * 3) continue;
      let a = i, b = i;
      while (a > 0 && y[a - 1] <= y[a]) a--;
      while (b < y.length - 1 && y[b + 1] <= y[b]) b++;
      const valley = Math.max(y[a], y[b]);
      if (y[i] / valley > 1.25) out.push([y[i], freq[i]]);
    }
    return out.sort((p, q) => q[0] - p[0]).slice(0, 5);
  }

  const labels = $derived.by(() => {
    // centred over the peak; when that collides, beside it; otherwise left to the tooltip
    const placed: { x: number; y: number; text: string; anchor: 'middle' | 'start' | 'end'; x0: number; x1: number }[] = [];
    const clash = (x0: number, x1: number, y: number) => placed.some((p) => x0 < p.x1 + 2 && x1 > p.x0 - 2 && Math.abs(p.y - y) < 11);
    for (const s of series) {
      for (const [py, px] of peaks(s.y)) {
        const text = fmt(px, 0), w = text.length * 6, x = X(px), y = Y(py) - 5;
        const options: [number, 'middle' | 'start' | 'end', number, number][] = [
          [x, 'middle', x - w / 2, x + w / 2], [x + 4, 'start', x + 4, x + 4 + w], [x - 4, 'end', x - 4 - w, x - 4]];
        const ok = options.find(([, , x0, x1]) => !clash(x0, x1, y));
        if (ok) placed.push({ x: ok[0], y, text, anchor: ok[1], x0: ok[2], x1: ok[3] });
      }
    }
    return placed;
  });

  // hover / keyboard crosshair
  let hover = $state<number | null>(null);
  let svg: SVGSVGElement;
  function move(ev: PointerEvent) {
    const r = svg.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * W;
    hover = nearest(((px - m.l) / (W - m.l - m.r)) * xmax);
  }
  function nearest(f: number) {
    let best = 0;
    for (let i = 1; i < freq.length; i++) if (Math.abs(freq[i] - f) < Math.abs(freq[best] - f)) best = i;
    return best;
  }
  function key(ev: KeyboardEvent) {
    const step = ev.shiftKey ? 10 : 1;
    if (ev.key === 'ArrowRight') hover = Math.min(freq.length - 1, (hover ?? 0) + step);
    else if (ev.key === 'ArrowLeft') hover = Math.max(0, (hover ?? 0) - step);
    else if (ev.key === 'Home') hover = 0;
    else if (ev.key === 'End') hover = freq.length - 1;
    else if (ev.key === 'Escape') hover = null;
    else return;
    ev.preventDefault();
  }
  function focus() {
    if (hover != null) return;
    // start at the highest peak of the first series
    const y = series[0]?.y || [];
    let k = 0;
    for (let i = 1; i < y.length; i++) if ((y[i] ?? -1) > (y[k] ?? -1)) k = i;
    hover = k;
  }
  const tipLeft = $derived(hover == null ? 0 : X(freq[hover]));
  const readout = $derived(hover == null ? undefined
    : `${fmt(freq[hover], 0)} Hz: ` + series.map((s) => `${s.name} ${value(s.y[hover!])}`).join(', '));
  const value = (v: number) => (Number.isFinite(v) ? `${fmt(v, v < 0.1 ? 3 : 2)}×` : '—');
</script>

<figure class="m-0" bind:clientWidth={width}>
  <figcaption class="mb-1 font-semibold">{title}</figcaption>
  {@render controls?.()}
  {#if series.length > 1}
    <div class="text-muted-foreground mb-0.5 flex flex-wrap gap-x-3 text-xs">
      {#each series as s (s.name + s.color)}
        <span class="inline-flex items-center gap-1"><i class="inline-block h-0 w-3.5 border-t-2" style="border-color: {s.color}"></i>{s.name}</span>
      {/each}
    </div>
  {/if}
  <div class="relative">
    <svg
      bind:this={svg}
      width={W}
      height={H}
      viewBox="0 0 {W} {H}"
      role="slider"
      aria-label="{title}. Use the arrow keys to read values."
      aria-valuemin={0}
      aria-valuemax={xmax}
      aria-valuenow={hover == null ? undefined : freq[hover]}
      aria-valuetext={readout}
      tabindex="0"
      class="block overflow-visible outline-none focus-visible:ring-2 focus-visible:ring-ring/50 rounded-sm"
      onpointermove={move}
      onpointerleave={() => (hover = null)}
      onkeydown={key}
      onfocus={focus}
      onblur={() => (hover = null)}
    >
      <g class="fill-muted-foreground text-[10px] tabular-nums">
        {#each scale.ticks as v (v)}
          <line x1={m.l} x2={W - m.r} y1={Y(v)} y2={Y(v)} class="stroke-border" stroke-width="1" />
          <text x={m.l - 5} y={Y(v) + 3} text-anchor="end">{tickLabel(v)}</text>
        {/each}
        {#each ticksX as v, i (v)}
          <text x={X(v)} y={H - 6} text-anchor={i === ticksX.length - 1 ? 'end' : 'middle'} dx={i === ticksX.length - 1 ? 8 : 0}>{v}{i === ticksX.length - 1 ? ' Hz' : ''}</text>
        {/each}
      </g>
      {#each series as s (s.name + s.color)}
        <path d={path(s.y)} fill="none" stroke={s.color} stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
      {/each}
      <g class="fill-muted-foreground text-[10px] tabular-nums">
        {#each labels as l, i (i)}
          <text x={l.x} y={l.y} text-anchor={l.anchor} paint-order="stroke" class="stroke-card" stroke-width="3">{l.text}</text>
        {/each}
      </g>
      {#if hover != null}
        <line x1={tipLeft} x2={tipLeft} y1={m.t} y2={H - m.b} class="stroke-muted-foreground" stroke-width="1" />
        {#each series as s (s.name + s.color)}
          {#if Number.isFinite(s.y[hover])}
            <circle cx={tipLeft} cy={Y(s.y[hover])} r="4" fill={s.color} class="stroke-card" stroke-width="2" />
          {/if}
        {/each}
      {/if}
      <rect x={m.l} y={m.t} width={W - m.l - m.r} height={H - m.t - m.b} fill="transparent" />
    </svg>
    {#if hover != null}
      <div
        class="bg-popover text-popover-foreground pointer-events-none absolute top-2 z-10 rounded-md border px-2 py-1 text-xs whitespace-nowrap shadow-md"
        style={tipLeft > W / 2 ? `right: ${W - tipLeft + 8}px` : `left: ${tipLeft + 8}px`}
      >
        <div class="font-semibold tabular-nums">{fmt(freq[hover], 0)} Hz</div>
        {#each series as s (s.name + s.color)}
          <div class="flex items-center gap-1.5">
            <i class="inline-block h-0 w-3 border-t-2" style="border-color: {s.color}"></i>
            <span class="font-semibold tabular-nums">{value(s.y[hover])}</span>
            <span class="text-muted-foreground">{s.name}</span>
          </div>
        {/each}
      </div>
    {/if}
  </div>
</figure>
