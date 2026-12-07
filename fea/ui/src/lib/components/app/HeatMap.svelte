<script lang="ts" module>
  // one hue, light to dark: faster air is darker
  const STOPS: [number, number, number][] = [[242, 247, 253], [127, 177, 232], [37, 125, 224], [13, 54, 107]];
  export function ramp(t: number): [number, number, number] {
    const x = Math.min(Math.max(t, 0), 1) * (STOPS.length - 1), i = Math.min(Math.floor(x), STOPS.length - 2), f = x - i;
    return STOPS[i].map((a, k) => Math.round(a + (STOPS[i + 1][k] - a) * f)) as [number, number, number];
  }
  export const RAMP_CSS = `linear-gradient(to right, ${STOPS.map((c) => `rgb(${c.join(',')})`).join(', ')})`;
</script>

<script lang="ts">
  import { fmt } from '$lib/format';
  import type { CfdPlane } from '$lib/types';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';

  /** `vmax`: the speed drawn darkest, shared between maps that are compared */
  let { plane, vmax, title }: { plane: CfdPlane; vmax: number; title: string } = $props();

  let canvas: HTMLCanvasElement;
  let width = $state(300);
  const S = $derived(Math.max(160, Math.min(width, 340)));
  const half = $derived(((plane.nx - 1) * plane.step) / 2);

  $effect(() => {
    const ctx = canvas?.getContext('2d');
    if (!ctx) return;
    const { nx, ny, speed } = plane;
    const img = ctx.createImageData(nx, ny);
    for (let i = 0; i < nx; i++) {
      for (let j = 0; j < ny; j++) {
        const v = speed[i][j], o = 4 * ((ny - 1 - j) * nx + i);    // x to the right, y up
        const inDisc = Math.hypot(plane.x0 + i * plane.step, plane.y0 + j * plane.step) <= half + 1e-6;
        if (v == null) {
          // solid where the disc is: grey; outside the disc: nothing
          if (inDisc) { img.data[o] = img.data[o + 1] = img.data[o + 2] = 150; img.data[o + 3] = 200; }
          continue;
        }
        const [r, g, b] = ramp(v / vmax);
        img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = 255;
      }
    }
    canvas.width = nx; canvas.height = ny;
    ctx.putImageData(img, 0, 0);
  });

  let hover = $state<{ x: number; y: number; v: number | null } | null>(null);
  function move(ev: PointerEvent) {
    const r = canvas.getBoundingClientRect();
    const i = Math.round(((ev.clientX - r.left) / r.width) * plane.nx - 0.5);
    const j = plane.ny - 1 - Math.round(((ev.clientY - r.top) / r.height) * plane.ny - 0.5);
    if (i < 0 || j < 0 || i >= plane.nx || j >= plane.ny) { hover = null; return; }
    hover = { x: plane.x0 + i * plane.step, y: plane.y0 + j * plane.step, v: plane.speed[i][j] };
  }
  // where the nozzle-zone numbers are taken: the ring 2 to 10 mm out
  const px = (mm: number) => ((mm + half + plane.step / 2) / ((plane.nx) * plane.step)) * S;
</script>

<figure bind:clientWidth={width}>
  <SectionHeading as="figcaption" sub class="mb-1 text-xs">{title}</SectionHeading>
  <div class="relative" style="width: {S}px; height: {S}px">
    <canvas
      bind:this={canvas}
      class="absolute inset-0 rounded-sm"
      style="width: {S}px; height: {S}px"
      onpointermove={move}
      onpointerleave={() => (hover = null)}
      aria-label="{title}: air speed map around the nozzle"
    ></canvas>
    <svg class="pointer-events-none absolute inset-0" width={S} height={S} viewBox="0 0 {S} {S}">
      <circle cx={px(0)} cy={S - px(0)} r={(S / (plane.nx * plane.step)) * 10} fill="none" class="stroke-foreground/50" stroke-dasharray="3 3" />
      <circle cx={px(0)} cy={S - px(0)} r={(S / (plane.nx * plane.step)) * 2} fill="none" class="stroke-foreground/50" stroke-dasharray="3 3" />
      <circle cx={px(0)} cy={S - px(0)} r="2.5" fill="var(--marker-nozzle)" class="stroke-foreground" stroke-width="1" />
      <text x="4" y={S - 4} class="fill-muted-foreground text-[10px]">X →</text>
      <text x="4" y="12" class="fill-muted-foreground text-[10px]">↑ Y · {fmt(2 * half, 0)} mm across</text>
    </svg>
  </div>
  <Hint as="div" class="mt-1 h-4 tabular-nums">
    {#if hover}
      {fmt(hover.x, 1)}, {fmt(hover.y, 1)} mm from the nozzle: {hover.v == null ? 'solid (part or hotend)' : `${fmt(hover.v, 2)} m/s`}
    {/if}
  </Hint>
</figure>
