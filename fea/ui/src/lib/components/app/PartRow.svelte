<script lang="ts">
  import { fmt, ROLES } from '$lib/format';
  import type { Part, Role } from '$lib/types';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import { Button } from '$lib/components/ui/button';
  import EyeOffIcon from '@lucide/svelte/icons/eye-off';
  import Hint from './parts/Hint.svelte';
  import { MATERIALS } from './partsList';

  // One part, one compact row: name, mass, role, and for a meshed part its material beside the role.
  let { part: p, selected, lead, hidden, withMaterial, disabled, onpick, onshow, onrole, onmaterial }: {
    part: Part;
    selected: boolean;
    /** the part the 3-D view highlights (the last one clicked) */
    lead: boolean;
    /** hidden in the 3-D view */
    hidden: boolean;
    withMaterial: boolean;
    disabled: boolean;
    onpick: (e: MouseEvent | KeyboardEvent) => void;
    onshow: () => void;
    onrole: (role: Role) => void;
    onmaterial: (material: string) => void;
  } = $props();
</script>

<!-- The one density override of the list: the two selects are shrunk to fit a row. -->
<!-- svelte-ignore a11y_click_events_have_key_events -->
<div
  role="option"
  tabindex={lead ? 0 : -1}
  data-nav="row"
  data-part={p.id}
  aria-selected={selected}
  title={`${p.path.join(' / ')}\n${p.reason}`}
  class="hover:bg-muted aria-selected:bg-primary/15 aria-selected:ring-primary aria-selected:font-medium focus-visible:ring-ring aria-selected:ring-1 grid items-center gap-1.5 rounded-sm py-0.5 pr-1 pl-2 outline-none select-none focus-visible:ring-2 [&_select[data-size]]:h-6 [&_select]:py-0 [&_select]:pr-5 [&_select]:pl-1.5 [&_select]:text-xs [&_svg]:right-1 [&_svg]:size-3 {withMaterial ? 'grid-cols-[minmax(0,1fr)_auto_84px_88px]' : 'grid-cols-[minmax(0,1fr)_auto_84px]'}"
  onclick={(e) => { if ((e.target as HTMLElement).closest('select, button')) return; onpick(e); }}
  onkeydown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onpick(e); } }}
>
  <span class="flex min-w-0 items-center gap-1">
    {#if hidden}
      <Button variant="ghost" size="icon-xs" title="Hidden in the 3-D view: click to show" aria-label="Show {p.name}" onclick={onshow}>
        <EyeOffIcon />
      </Button>
    {/if}
    <span class="truncate" class:text-muted-foreground={hidden}>{p.name}</span>
  </span>
  <Hint as="span" class="tabular-nums">{fmt(p.mass_g)} g</Hint>
  <NativeSelect.Root
    size="sm"
    class="w-full"
    aria-label="Role of {p.name}"
    value={p.role}
    {disabled}
    onchange={(e) => onrole((e.currentTarget as HTMLSelectElement).value as Role)}
  >
    {#each ROLES as r (r)}<NativeSelect.Option value={r}>{r}</NativeSelect.Option>{/each}
  </NativeSelect.Root>
  {#if withMaterial}
    <NativeSelect.Root
      size="sm"
      class="w-full"
      aria-label="Material of {p.name}"
      value={p.material ?? 'printed'}
      {disabled}
      onchange={(e) => onmaterial((e.currentTarget as HTMLSelectElement).value)}
    >
      {#each MATERIALS as [k, label] (k)}<NativeSelect.Option value={k}>{label}</NativeSelect.Option>{/each}
    </NativeSelect.Root>
  {/if}
</div>
