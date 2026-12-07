<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { axisName, fmt, point } from '$lib/format';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import { Button } from '$lib/components/ui/button';
  import Def from './parts/Def.svelte';
  import DefList from './parts/DefList.svelte';
  import Disclosure from './parts/Disclosure.svelte';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';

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
    <SectionHeading class="mb-1.5">Detected</SectionHeading>
    <DefList class="gap-y-0.5">
      <Def name="Moving mass">{fmt(mass, 0)} g</Def>
      {#if s.com_offset}
        <Def>
          {#snippet label()}
            <Tooltip.Root>
              <Tooltip.Trigger class="cursor-help underline decoration-dotted underline-offset-2">Centre of mass</Tooltip.Trigger>
              <Tooltip.Content class="max-w-64">Where the moving mass is centred, measured from the middle of the rail block. The further out, the harder the toolhead levers on the rail.</Tooltip.Content>
            </Tooltip.Root>
          {/snippet}
          {fmt(s.com_offset.distance, 0)} mm from the rail block ({fmt(s.com_offset.out, 0)} out, {fmt(Math.abs(s.com_offset.up), 0)} {s.com_offset.up < 0 ? 'below' : 'above'})
        </Def>
      {/if}
      <Def name="Structural parts">{s.parts.filter((p) => p.role === 'mesh').length}</Def>
      <Def name="Screws">{s.fasteners.length}</Def>
      <Def name="Rail">{s.frame ? `travels along ${axisName(s.frame.axis)}, block ${fmt(s.frame.block_length, 0)} mm long` : 'not found'}</Def>
      <Def name="Nozzle">{point(s.nozzle)} mm</Def>
      {#if sensor || s.sensor === null}
        <Def name="Accelerometer">
          {#if sensor}
            {point(sensor.point)} mm
            <Hint as="div">{sensor.source}</Hint>
          {:else}
            not found
          {/if}
        </Def>
      {/if}
      {#if app.results?.gantry}
        <Def name="X beam">{app.results.gantry.source}; {fmt(app.results.gantry.span, 0)} mm span, {fmt(app.results.gantry.mass, 0)} g moving in Y</Def>
      {/if}
    </DefList>

    {#if variants.length}
      <Disclosure bind:open={altsOpen} class="mt-2.5">
        {#snippet title()}{variants.length} alternate{variants.length > 1 ? 's' : ''} in this file{/snippet}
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
      </Disclosure>
    {/if}

    {#if warn.length}
      <Disclosure tone="warn" class="mt-2">
        {#snippet title()}{warn.length} note{warn.length > 1 ? 's' : ''} about this model{/snippet}
        <ul class="mt-1">
          {#each warn as w, i (i)}<Hint as="li" class="py-0.5 pl-4">{w}</Hint>{/each}
        </ul>
      </Disclosure>
    {/if}
  </section>
{/if}
