<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt, ROLES, ROLE_LABEL } from '$lib/format';
  import type { Part, Role } from '$lib/types';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import { Input } from '$lib/components/ui/input';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';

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
    <h2 class="text-muted-foreground text-xs font-semibold tracking-wide uppercase">Parts</h2>
    <Input type="search" placeholder="Filter" bind:value={query} class="h-8 flex-1" aria-label="Filter parts" />
  </div>
  <div class="px-1.5 pb-3">
    {#each groups as g (g.role)}
      <Collapsible.Root open={isOpen(g.role, g.rows.length)} onOpenChange={(o) => (app.openGroups[g.role] = o)}>
        <Collapsible.Trigger class="hover:bg-muted group flex w-full items-center gap-1.5 rounded-md px-1 py-1.5 text-left font-semibold">
          <ChevronRightIcon class="text-muted-foreground size-3.5 transition-transform group-data-[state=open]:rotate-90" />
          <span class="size-2.5 flex-none rounded-[2px]" style="background: var(--role-{g.role})"></span>
          {ROLE_LABEL[g.role]}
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
              class="hover:bg-muted grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-1.5 rounded-sm py-0.5 pr-1 pl-6 {app.selected === p.id ? 'bg-muted' : ''}"
              title={`${p.path.join(' / ')}\n${p.reason}`}
              onclick={(e) => { if ((e.target as HTMLElement).tagName !== 'SELECT') app.selected = p.id; }}
            >
              <span class="cursor-pointer truncate">{p.name}</span>
              <span class="text-muted-foreground tabular-nums">{fmt(p.mass_g)} g</span>
              <select
                class="border-input bg-background dark:bg-input/30 h-6 max-w-[88px] rounded-sm border px-1 text-xs"
                aria-label="Role of {p.name}"
                value={p.role}
                disabled={app.running}
                onchange={(e) => setRole(p, (e.currentTarget as HTMLSelectElement).value as Role)}
              >
                {#each ROLES as r (r)}<option value={r}>{r}</option>{/each}
              </select>
              {#if p.role === 'mesh'}
                <select
                  class="border-input bg-background dark:bg-input/30 col-start-3 h-6 max-w-[88px] rounded-sm border px-1 text-xs"
                  aria-label="Material of {p.name}"
                  value={p.material ?? 'printed'}
                  disabled={app.running}
                  onchange={(e) => setMaterial(p, (e.currentTarget as HTMLSelectElement).value)}
                >
                  {#each MATERIALS as [k, label] (k)}<option value={k}>{label}</option>{/each}
                </select>
              {/if}
            </div>
          {/each}
        </Collapsible.Content>
      </Collapsible.Root>
    {/each}
  </div>
</aside>
