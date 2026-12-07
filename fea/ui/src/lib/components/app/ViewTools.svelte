<script lang="ts">
  import { app } from '$lib/state.svelte';
  import type { ViewName } from '$lib/viewer';
  import type { Axis } from '$lib/types';
  import { fmt } from '$lib/format';
  import { Button } from '$lib/components/ui/button';
  import { Slider } from '$lib/components/ui/slider';
  import { Switch } from '$lib/components/ui/switch';
  import { Label } from '$lib/components/ui/label';
  import * as ToggleGroup from '$lib/components/ui/toggle-group';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import Overlay from './parts/Overlay.svelte';
  import MaximizeIcon from '@lucide/svelte/icons/maximize';
  import ArrowLeftRightIcon from '@lucide/svelte/icons/arrow-left-right';
  import EyeOffIcon from '@lucide/svelte/icons/eye-off';
  import FocusIcon from '@lucide/svelte/icons/focus';

  // Camera and cutting tools laid over the 3-D view: standard views, a section plane, hide / isolate.
  let { onView, onFit }: { onView: (v: ViewName) => void; onFit: () => void } = $props();

  const VIEWS: { id: ViewName; label: string; hint: string }[] = [
    { id: 'front', label: 'Front', hint: 'Look at the front (along +Y)' },
    { id: 'back', label: 'Back', hint: 'Look at the back (along −Y)' },
    { id: 'left', label: 'Left', hint: 'Look from the left (along +X)' },
    { id: 'right', label: 'Right', hint: 'Look from the right (along −X)' },
    { id: 'top', label: 'Top', hint: 'Look down from above' },
    { id: 'bottom', label: 'Bottom', hint: 'Look up from below' },
  ];
  const AXES: Axis[] = ['x', 'y', 'z'];

  const range = $derived(app.clipRange);
  const offset = $derived(Math.min(Math.max(app.clip.offset, range[0]), range[1]));
  const sel = $derived(app.selected);
  const partsOk = $derived(app.tab !== 'results' && !app.comparing);

  function setAxis(v: string) {
    if (!v) return;   // a group does not unselect its last item
    app.clip.axis = v as Axis;
    app.clip.offset = 0;
  }
</script>

<Overlay small class="{app.comparing ? 'top-11' : 'top-2.5'} right-2.5 z-10 pointer-events-auto" data-testid="view-tools">
  <div class="flex items-center gap-0.5">
    <Tooltip.Root>
      <Tooltip.Trigger>
        {#snippet child({ props })}
          <Button {...props} variant="secondary" size="xs" onclick={onFit} data-testid="view-fit"><MaximizeIcon />Fit</Button>
        {/snippet}
      </Tooltip.Trigger>
      <Tooltip.Content>Frame what this tab is about{app.tab === 'cfd' ? ': the air paths' : ''}</Tooltip.Content>
    </Tooltip.Root>
    {#each VIEWS as v (v.id)}
      <Tooltip.Root>
        <Tooltip.Trigger>
          {#snippet child({ props })}
            <Button {...props} variant="ghost" size="xs" onclick={() => onView(v.id)} data-testid="view-{v.id}">{v.label}</Button>
          {/snippet}
        </Tooltip.Trigger>
        <Tooltip.Content>{v.hint}</Tooltip.Content>
      </Tooltip.Root>
    {/each}
  </div>
  <div class="flex items-center gap-2">
    <Label for="section-plane">
      Section
      <Switch id="section-plane" size="sm" bind:checked={app.clip.on} data-testid="section-on" />
    </Label>
    {#if app.clip.on}
      <ToggleGroup.Root type="single" size="sm" value={app.clip.axis} onValueChange={setAxis} aria-label="Section plane axis" data-testid="section-axis">
        {#each AXES as a (a)}
          <ToggleGroup.Item value={a} aria-label="Cut across {a.toUpperCase()}" data-testid="section-axis-{a}">{a.toUpperCase()}</ToggleGroup.Item>
        {/each}
      </ToggleGroup.Root>
      <Slider type="single" min={range[0]} max={range[1]} step={0.5} value={offset} onValueChange={(x) => (app.clip.offset = x)} class="w-28" aria-label="Section plane position" data-testid="section-position" />
      <span class="w-14 text-right tabular-nums" data-testid="section-value">{offset > 0 ? '+' : ''}{fmt(offset, 1)} mm</span>
      <Tooltip.Root>
        <Tooltip.Trigger>
          {#snippet child({ props })}
            <Button {...props} variant={app.clip.flip ? 'secondary' : 'ghost'} size="icon-xs" aria-label="Flip the cut side" aria-pressed={app.clip.flip} onclick={() => (app.clip.flip = !app.clip.flip)} data-testid="section-flip"><ArrowLeftRightIcon /></Button>
          {/snippet}
        </Tooltip.Trigger>
        <Tooltip.Content>Flip: keep the other side of the plane</Tooltip.Content>
      </Tooltip.Root>
    {/if}
  </div>
  {#if app.tab !== 'results' && ((partsOk && sel != null) || app.hiddenCount)}
    <div class="flex items-center gap-1">
      {#if partsOk && sel != null}
        <Tooltip.Root>
          <Tooltip.Trigger>
            {#snippet child({ props })}
              <Button {...props} variant="ghost" size="xs" onclick={() => app.hide(sel)} data-testid="part-hide"><EyeOffIcon />Hide</Button>
            {/snippet}
          </Tooltip.Trigger>
          <Tooltip.Content>Hide the selected part (H)</Tooltip.Content>
        </Tooltip.Root>
        <Tooltip.Root>
          <Tooltip.Trigger>
            {#snippet child({ props })}
              <Button {...props} variant="ghost" size="xs" onclick={() => app.isolate(sel)} data-testid="part-isolate"><FocusIcon />Isolate</Button>
            {/snippet}
          </Tooltip.Trigger>
          <Tooltip.Content>Show only the selected part (I)</Tooltip.Content>
        </Tooltip.Root>
      {/if}
      {#if app.hiddenCount}
        <span class="flex-1 text-right" data-testid="hidden-count">{app.hiddenCount} hidden ·</span>
        <Button variant="link" size="xs" onclick={() => app.showAll()} data-testid="show-all">Show all</Button>
      {/if}
    </div>
  {/if}
</Overlay>
