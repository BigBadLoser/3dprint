<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { axisName, fmt, point } from '$lib/format';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import { Button } from '$lib/components/ui/button';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';

  const s = $derived(app.summary);
  const mass = $derived(s ? s.parts.filter((p) => p.role !== 'ground' && p.role !== 'ignore').reduce((a, p) => a + p.mass_g, 0) : 0);
  const warn = $derived(s ? [...s.warnings, ...(app.results?.warnings || [])] : []);
  const sensor = $derived(s?.sensor ?? app.results?.sensor ?? null);
  const variants = $derived(app.setup?.variants || []);
  const canSwap = $derived(!!app.setup?.auto_roles);
  let altsOpen = $state(true);
  $effect(() => { altsOpen = app.tab === 'setup'; });

  // Alternates: options that overlap in the CAD file, of which one is analysed.
  async function variant(k: number, act: 'swap' | 'both') {
    const setup = app.setup;
    if (!setup?.variants || !setup.auto_roles) return;
    const v = setup.variants[k];
    // parts set aside by another choice stay set aside
    const elsewhere = new Set(setup.variants.filter((_, i) => i !== k).flatMap((x) => x.dropped_ids));
    for (const id of v.dropped_ids) if (!elsewhere.has(id)) setup.roles[id] = { ...setup.auto_roles[id] };
    if (act === 'swap') {
      for (const id of v.kept_ids) {
        setup.roles[id] = { ...setup.auto_roles[id], role: 'ignore', kind: 'alternate', group: null,
          reason: `alternate to ${v.dropped}, which is used instead` };
      }
      setup.variants[k] = { kept: v.dropped, kept_ids: v.dropped_ids, dropped: v.kept, dropped_ids: v.kept_ids };
    } else setup.variants.splice(k, 1);
    await app.saveSetup();
  }
</script>

{#if s}
  <section>
    <h2 class="text-muted-foreground mb-1.5 text-xs font-semibold tracking-wide uppercase">Detected</h2>
    <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
      <dt class="text-muted-foreground">Moving mass</dt><dd class="tabular-nums">{fmt(mass, 0)} g</dd>
      {#if s.com_offset}
        <dt class="text-muted-foreground">
          <Tooltip.Root>
            <Tooltip.Trigger class="cursor-help underline decoration-dotted underline-offset-2">Centre of mass</Tooltip.Trigger>
            <Tooltip.Content class="max-w-64">Where the moving mass is centred, measured from the middle of the rail block. The further out, the harder the toolhead levers on the rail.</Tooltip.Content>
          </Tooltip.Root>
        </dt>
        <dd class="tabular-nums">{fmt(s.com_offset.distance, 0)} mm from the rail block ({fmt(s.com_offset.out, 0)} out, {fmt(Math.abs(s.com_offset.up), 0)} {s.com_offset.up < 0 ? 'below' : 'above'})</dd>
      {/if}
      <dt class="text-muted-foreground">Structural parts</dt><dd class="tabular-nums">{s.parts.filter((p) => p.role === 'mesh').length}</dd>
      <dt class="text-muted-foreground">Screws</dt><dd class="tabular-nums">{s.fasteners.length}</dd>
      <dt class="text-muted-foreground">Rail</dt><dd>{s.frame ? `travels along ${axisName(s.frame.axis)}, block ${fmt(s.frame.block_length, 0)} mm long` : 'not found'}</dd>
      <dt class="text-muted-foreground">Nozzle</dt><dd class="tabular-nums">{point(s.nozzle)} mm</dd>
      {#if sensor || s.sensor === null}
        <dt class="text-muted-foreground">Accelerometer</dt>
        <dd>
          {#if sensor}
            <span class="tabular-nums">{point(sensor.point)} mm</span>
            <div class="text-muted-foreground text-xs">{sensor.source}</div>
          {:else}
            not found
          {/if}
        </dd>
      {/if}
      {#if app.results?.gantry}
        <dt class="text-muted-foreground">X beam</dt>
        <dd>{app.results.gantry.source}; {fmt(app.results.gantry.span, 0)} mm span, {fmt(app.results.gantry.mass, 0)} g moving in Y</dd>
      {/if}
    </dl>

    {#if variants.length}
      <Collapsible.Root bind:open={altsOpen} class="mt-2.5">
        <Collapsible.Trigger class="group flex items-center gap-1 font-semibold">
          <ChevronRightIcon class="text-muted-foreground size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          {variants.length} alternate{variants.length > 1 ? 's' : ''} in this file
        </Collapsible.Trigger>
        <Collapsible.Content>
          <ul class="mt-1 grid gap-1">
            {#each variants as v, i (i)}
              <li class="flex items-center gap-1.5">
                <span class="min-w-0 flex-1 [overflow-wrap:anywhere]">Using <b>{v.kept}</b>, not <b>{v.dropped}</b></span>
                {#if canSwap}
                  <Button variant="outline" size="xs" title="Analyse {v.dropped} instead" disabled={app.running} onclick={() => variant(i, 'swap')}>Swap</Button>
                  <Button variant="outline" size="xs" title="These are not alternates: analyse both" disabled={app.running} onclick={() => variant(i, 'both')}>Keep both</Button>
                {/if}
              </li>
            {/each}
          </ul>
        </Collapsible.Content>
      </Collapsible.Root>
    {/if}

    {#if warn.length}
      <Collapsible.Root class="mt-2">
        <Collapsible.Trigger class="group text-warn flex items-center gap-1 font-semibold">
          <ChevronRightIcon class="size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          {warn.length} note{warn.length > 1 ? 's' : ''} about this model
        </Collapsible.Trigger>
        <Collapsible.Content>
          <ul class="mt-1">
            {#each warn as w, i (i)}<li class="text-muted-foreground py-0.5 pl-4">{w}</li>{/each}
          </ul>
        </Collapsible.Content>
      </Collapsible.Root>
    {/if}
  </section>
{/if}
