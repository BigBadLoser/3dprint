<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt, ROLES, ROLE_LABEL } from '$lib/format';
  import type { Part, Role } from '$lib/types';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import { Input } from '$lib/components/ui/input';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';
  import Swatch from './parts/Swatch.svelte';

  let query = $state('');

  const groups = $derived.by(() => {
    const s = app.summary;
    if (!s) return [];
    const q = query.trim().toLowerCase();
    return ROLES.map((role) => {
      const all = s.parts.filter((p) => p.role === role);
      const rows = all.filter((p) => !q || p.name.toLowerCase().includes(q));
      return { role, all, rows, mass: all.reduce((a, p) => a + p.mass_g, 0) };
    }).filter((g) => g.all.length);
  });

  // while filtering, groups with matches open by themselves
  const isOpen = (role: Role, n: number) => (query.trim() ? n > 0 : !!app.openGroups[role]);

  async function setRole(p: Part, role: Role) {
    const r = app.setup?.roles[String(p.id)];
    if (!r) return;
    r.role = role; r.reason = 'set by you'; r.group = null; r.group_mass_g = null;
    if (role === 'mesh') { r.material = r.material || 'printed'; r.kind = 'printed part'; }
    else if (!r.density) r.density = role === 'mass' ? 1.05 : 7.85;
    if (role === 'carriage') r.kind = 'rail block';
    if (role === 'ground') r.kind = 'linear rail';
    await app.saveSetup();
  }

  // what a structural part is made of: printed plastic unless you say otherwise
  const MATERIALS: [string, string][] = [['printed', 'printed'], ['aluminum', 'aluminium'], ['steel', 'steel'], ['abs_solid', 'solid ABS'], ['brass', 'brass']];
  async function setMaterial(p: Part, material: string) {
    const r = app.setup?.roles[String(p.id)];
    if (!r) return;
    r.material = material; r.reason = 'set by you';
    r.kind = material === 'printed' ? 'printed part' : 'machined part';
    await app.saveSetup();
  }
</script>

<aside class="bg-card flex min-h-0 flex-col overflow-y-auto border-r">
  <div class="bg-card sticky top-0 z-10 flex items-center gap-2 px-2.5 pt-2.5 pb-1.5">
    <SectionHeading>Parts</SectionHeading>
    <Input type="search" placeholder="Filter" bind:value={query} class="h-8 flex-1" aria-label="Filter parts" />
  </div>
  <div class="px-1.5 pb-3">
    {#each groups as g (g.role)}
      <Collapsible.Root open={isOpen(g.role, g.rows.length)} onOpenChange={(o) => (app.openGroups[g.role] = o)}>
        <Collapsible.Trigger class="hover:bg-muted group flex w-full items-center gap-1.5 rounded-md px-1 py-1.5 text-left font-semibold">
          <ChevronRightIcon class="text-muted-foreground size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          <Swatch color="var(--role-{g.role})">{ROLE_LABEL[g.role]}</Swatch>
          <span class="text-muted-foreground ml-auto font-normal whitespace-nowrap tabular-nums">{g.all.length} · {fmt(g.mass, 0)} g</span>
        </Collapsible.Trigger>
        <Collapsible.Content>
          {#each g.rows as p (p.id)}
            <!-- svelte-ignore a11y_click_events_have_key_events -->
            <div
              role="option"
              tabindex="-1"
              aria-selected={app.selected === p.id}
              data-part={p.id}
              class="hover:bg-muted aria-selected:bg-primary/15 aria-selected:ring-primary aria-selected:font-medium aria-selected:ring-1 grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-1.5 rounded-sm py-0.5 pr-1 pl-6 [&_select[data-size]]:h-6 [&_select]:py-0 [&_select]:pr-5 [&_select]:pl-1.5 [&_select]:text-xs [&_svg]:right-1 [&_svg]:size-3"
              title={`${p.path.join(' / ')}\n${p.reason}`}
              onclick={(e) => { if ((e.target as HTMLElement).tagName !== 'SELECT') app.selected = p.id; }}
            >
              <span class="cursor-pointer truncate">{p.name}</span>
              <Hint as="span" class="tabular-nums">{fmt(p.mass_g)} g</Hint>
              <NativeSelect.Root
                size="sm"
                class="w-[88px]"
                aria-label="Role of {p.name}"
                value={p.role}
                disabled={app.running}
                onchange={(e) => setRole(p, (e.currentTarget as HTMLSelectElement).value as Role)}
              >
                {#each ROLES as r (r)}<NativeSelect.Option value={r}>{r}</NativeSelect.Option>{/each}
              </NativeSelect.Root>
              {#if p.role === 'mesh'}
                <NativeSelect.Root
                  size="sm"
                  class="col-start-3 w-[88px]"
                  aria-label="Material of {p.name}"
                  value={p.material ?? 'printed'}
                  disabled={app.running}
                  onchange={(e) => setMaterial(p, (e.currentTarget as HTMLSelectElement).value)}
                >
                  {#each MATERIALS as [k, label] (k)}<NativeSelect.Option value={k}>{label}</NativeSelect.Option>{/each}
                </NativeSelect.Root>
              {/if}
            </div>
          {/each}
        </Collapsible.Content>
      </Collapsible.Root>
    {/each}
  </div>
</aside>
