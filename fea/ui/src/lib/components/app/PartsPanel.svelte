<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { app } from '$lib/state.svelte';
  import { fmt, ROLES, ROLE_LABEL } from '$lib/format';
  import type { Part, Role } from '$lib/types';
  import { Button } from '$lib/components/ui/button';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import { Input } from '$lib/components/ui/input';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import * as ToggleGroup from '$lib/components/ui/toggle-group';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
  import ListChecksIcon from '@lucide/svelte/icons/list-checks';
  import XIcon from '@lucide/svelte/icons/x';
  import Hint from './parts/Hint.svelte';
  import SectionHeading from './parts/SectionHeading.svelte';
  import Swatch from './parts/Swatch.svelte';
  import PartRow from './PartRow.svelte';
  import { applyMaterial, applyRole, haystack, matches, MATERIALS, SUBGROUP_MIN, split, sortParts, subDepth, type Sort, type Sub } from './partsList';

  const PAGE = 100;   // rows drawn at once per list; "Show more" adds this many

  let query = $state('');
  let sort = $state<Sort>('order');
  /** the selected parts; app.selected is the one clicked last (the one the 3-D view highlights) */
  const sel = new SvelteSet<number>();
  let anchor: number | null = null;
  let lastInternal: number | null = null;   // a selection made here, which must not scroll the list
  let openSubs = $state<Record<string, boolean>>({});
  let limits = $state<Record<string, number>>({});
  let scroller = $state<HTMLElement>();
  let input = $state<HTMLInputElement | null>(null);

  const words = $derived(query.toLowerCase().split(/\s+/).filter(Boolean));
  const filtering = $derived(words.length > 0);
  const parts = $derived(app.summary?.parts ?? []);
  const byId = $derived(new Map(parts.map((p) => [p.id, p])));
  const hay = $derived(new Map(parts.map((p) => [p.id, haystack(p)])));

  interface Group { role: Role; all: Part[]; rows: Part[]; mass: number; subs: Sub[] | null }
  const groups = $derived.by<Group[]>(() => {
    const out: Group[] = [];
    for (const role of ROLES) {
      const all = parts.filter((p) => p.role === role);
      if (!all.length) continue;
      const rows = sortParts(all.filter((p) => !filtering || matches(hay.get(p.id)!, words)), sort);
      let subs: Sub[] | null = null;
      if (all.length > SUBGROUP_MIN) {
        subs = split(rows, subDepth(all));
        if (sort === 'mass') subs.sort((a, b) => b.parts.reduce((s, p) => s + p.mass_g, 0) - a.parts.reduce((s, p) => s + p.mass_g, 0));
        else if (sort === 'name') subs.sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
      }
      out.push({ role, all, rows, mass: all.reduce((a, p) => a + p.mass_g, 0), subs });
    }
    return out;
  });
  const matched = $derived(groups.reduce((n, g) => n + g.rows.length, 0));
  const visibleGroups = $derived(filtering ? groups.filter((g) => g.rows.length) : groups);

  // while filtering, groups with matches open by themselves
  const isOpen = (role: Role, n: number) => (filtering ? n > 0 : !!app.openGroups[role]);
  const subOpen = (key: string, n: number) => (filtering ? n > 0 : !!openSubs[key]);
  const mass = (ps: Part[]) => ps.reduce((a, p) => a + p.mass_g, 0);

  // ---- selection ----
  function setLead(id: number | null) {
    if (app.selected !== id) lastInternal = id;
    app.selected = id;
  }
  const renderedIds = () => [...(scroller?.querySelectorAll<HTMLElement>('[data-part]') ?? [])].map((e) => +e.dataset.part!);

  function pick(p: Part, e: MouseEvent | KeyboardEvent) {
    const toggle = e.ctrlKey || e.metaKey;
    if (e.shiftKey && anchor != null) {
      const ids = renderedIds(), a = ids.indexOf(anchor), b = ids.indexOf(p.id);
      if (a >= 0 && b >= 0) {
        if (!toggle) sel.clear();
        for (const id of ids.slice(Math.min(a, b), Math.max(a, b) + 1)) sel.add(id);
        setLead(p.id);
        return;
      }
    }
    if (toggle) {
      if (sel.has(p.id)) {
        sel.delete(p.id);
        if (app.selected === p.id) setLead([...sel].at(-1) ?? null);
      } else { sel.add(p.id); anchor = p.id; setLead(p.id); }
      return;
    }
    sel.clear(); sel.add(p.id); anchor = p.id; setLead(p.id);
  }

  function selectGroup(g: Group) {
    sel.clear();
    for (const p of g.rows) sel.add(p.id);
    anchor = g.rows[0]?.id ?? null;
    setLead(anchor);
  }

  function clearSelection() { sel.clear(); anchor = null; setLead(null); }

  // a part picked elsewhere (the 3-D view) becomes the selection; parts that no longer exist drop out
  $effect(() => {
    const id = app.selected;
    if (id == null) { if (sel.size) sel.clear(); }
    else if (!sel.has(id)) { sel.clear(); sel.add(id); anchor = id; }
  });
  $effect(() => {
    const ids = byId;
    untrack(() => { for (const id of [...sel]) if (!ids.has(id)) sel.delete(id); });
  });

  // ---- 3-D view -> list: open the part's group (and sub-group), show its row and centre it ----
  $effect(() => {
    const id = app.selected;
    if (id == null) return;
    if (id === lastInternal) { lastInternal = null; return; }
    untrack(() => reveal(id));
  });

  async function reveal(id: number) {
    const p = byId.get(id);
    if (!p) return;
    if (filtering && !matches(hay.get(id)!, words)) query = '';
    app.openGroups[p.role] = true;
    await tick();
    const g = groups.find((x) => x.role === p.role);
    if (g?.subs) {
      const s = g.subs.find((x) => x.parts.some((q) => q.id === id));
      if (s) { openSubs[`${g.role}|${s.key}`] = true; showUpTo(`${g.role}|${s.key}`, s.parts.findIndex((q) => q.id === id)); }
    } else if (g) showUpTo(g.role, g.rows.findIndex((q) => q.id === id));
    await tick();
    // after the 3-D view's own nearest-scroll, so that the row ends up centred; once more when the
    // group has finished opening, since that moves the row
    const centre = (again: boolean) => {
      const row = scroller?.querySelector<HTMLElement>(`[data-part="${id}"]`);
      if (!row || !scroller) return;
      const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
      const off = (row.getBoundingClientRect().top + row.offsetHeight / 2) - (scroller.getBoundingClientRect().top + scroller.clientHeight / 2);
      if (again && Math.abs(off) < 12) return;
      row.scrollIntoView({ block: 'center', behavior: calm || again ? 'auto' : 'smooth' });
    };
    setTimeout(() => { centre(false); setTimeout(() => centre(true), 500); }, 60);
  }
  function showUpTo(key: string, index: number) {
    if (index >= (limits[key] ?? PAGE)) limits[key] = index + PAGE;
  }

  // ---- changes: single and bulk go through the same code, one save for all ----
  async function changeRoles(ps: Part[], role: Role) {
    let n = 0;
    for (const p of ps) {
      const r = app.setup?.roles[String(p.id)];
      if (r && r.role !== role) { applyRole(r, role); n++; }
    }
    if (n) await app.saveSetup();
  }
  async function changeMaterials(ps: Part[], material: string) {
    let n = 0;
    for (const p of ps) {
      const r = app.setup?.roles[String(p.id)];
      if (r && r.role === 'mesh' && r.material !== material) { applyMaterial(r, material); n++; }
    }
    if (n) await app.saveSetup();
  }

  const chosen = $derived([...sel].map((id) => byId.get(id)).filter((p): p is Part => !!p));
  const chosenMesh = $derived(chosen.filter((p) => p.role === 'mesh'));

  // ---- keyboard ----
  function onkeydown(e: KeyboardEvent) {
    const t = e.target as HTMLElement;
    if (e.key === 'Escape') {
      if (t === input && query) { query = ''; e.preventDefault(); }
      else if (sel.size) { clearSelection(); e.preventDefault(); }
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key) || t.closest('select')) return;
    if (t === input && (e.key === 'Home' || e.key === 'End')) return;
    const items = [...(scroller?.querySelectorAll<HTMLElement>('[data-nav]') ?? [])];
    const here = items.indexOf(t.closest<HTMLElement>('[data-nav]')!);
    if (here < 0 && t !== input) return;
    const to = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : e.key === 'ArrowDown' ? here + 1 : here - 1;
    if (to < 0 && t === input) return;
    e.preventDefault();
    const next = items[Math.max(0, Math.min(items.length - 1, to))];
    next?.focus();
    const p = next?.dataset.part ? byId.get(+next.dataset.part) : null;
    if (p && !(e.ctrlKey || e.metaKey)) pick(p, e);
  }

  // ---- panel width ----
  function drag(e: PointerEvent) {
    const el = e.currentTarget as HTMLElement, x0 = e.clientX, w0 = app.partsWidth;
    el.setPointerCapture(e.pointerId);
    const move = (m: PointerEvent) => app.setPartsWidth(w0 + m.clientX - x0);
    const up = () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
  }
</script>

{#snippet rowList(g: Group, key: string, ps: Part[], label: string)}
  {@const shown = limits[key] ?? PAGE}
  <div role="listbox" aria-multiselectable="true" aria-label={label}>
    {#each ps.slice(0, shown) as p (p.id)}
      <PartRow
        part={p}
        selected={sel.has(p.id)}
        lead={app.selected === p.id}
        hidden={app.hidden.has(p.id)}
        onshow={() => app.show(p.id)}
        withMaterial={g.role === 'mesh'}
        disabled={app.running}
        onpick={(e) => pick(p, e)}
        onrole={(role) => changeRoles(sel.has(p.id) && sel.size > 1 ? chosen : [p], role)}
        onmaterial={(m) => changeMaterials(sel.has(p.id) && sel.size > 1 ? chosen : [p], m)}
      />
    {/each}
  </div>
  {#if ps.length > shown}
    <Button variant="ghost" size="xs" class="my-0.5 ml-2" onclick={() => (limits[key] = shown + PAGE)}>
      Show {Math.min(PAGE, ps.length - shown)} more ({ps.length - shown} left)
    </Button>
  {/if}
{/snippet}

<div class="relative flex min-h-0 flex-col">
  <!-- keys are handled here for the whole list: arrows move between the focusable headers and rows -->
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <aside bind:this={scroller} class="bg-card flex min-h-0 flex-1 flex-col overflow-y-auto border-r" {onkeydown} aria-label="Parts">
    <div class="bg-card sticky top-0 z-10 flex flex-col gap-1 px-2.5 pt-2.5 pb-1.5">
      <div class="flex items-center gap-2">
        <SectionHeading>Parts</SectionHeading>
        <div class="relative flex-1">
          <Input bind:ref={input} type="text" placeholder="Filter" bind:value={query} class="h-8 pr-8" aria-label="Filter parts" autocomplete="off" />
          {#if query}
            <Button variant="ghost" size="icon-xs" class="absolute top-1 right-1" aria-label="Clear filter" onclick={() => { query = ''; input?.focus(); }}>
              <XIcon />
            </Button>
          {/if}
        </div>
      </div>
      <div class="flex items-center justify-between gap-2">
        <Hint as="span" class="tabular-nums" role="status" data-testid="parts-count">
          {filtering ? `${matched} of ${parts.length} parts` : `${parts.length} parts`}
        </Hint>
        <ToggleGroup.Root type="single" variant="outline" size="sm" class="[&_[data-slot=toggle-group-item]]:h-6 [&_[data-slot=toggle-group-item]]:text-xs" value={sort} onValueChange={(v) => { if (v) sort = v as Sort; }} aria-label="Sort parts">
          <ToggleGroup.Item value="order" title="Assembly order">Order</ToggleGroup.Item>
          <ToggleGroup.Item value="name" title="By name">Name</ToggleGroup.Item>
          <ToggleGroup.Item value="mass" title="Heaviest first">Mass</ToggleGroup.Item>
        </ToggleGroup.Root>
      </div>
    </div>
    <div class="px-1.5 pb-3">
      {#each visibleGroups as g (g.role)}
        {@const open = isOpen(g.role, g.rows.length)}
        <Collapsible.Root {open} onOpenChange={(o) => (app.openGroups[g.role] = o)}>
          <div class="flex items-center">
            <Collapsible.Trigger data-nav="group" class="hover:bg-muted focus-visible:ring-ring group flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1 py-1.5 text-left font-semibold outline-none focus-visible:ring-2">
              <ChevronRightIcon class="text-muted-foreground size-3.5 shrink-0 transition-transform group-data-[state=open]:rotate-90" />
              <Swatch color="var(--role-{g.role})">{ROLE_LABEL[g.role]}</Swatch>
              <span class="text-muted-foreground ml-auto font-normal whitespace-nowrap tabular-nums">{g.all.length} · {fmt(g.mass, 0)} g</span>
            </Collapsible.Trigger>
            <Button variant="ghost" size="icon-xs" aria-label="Select all {g.rows.length} in {ROLE_LABEL[g.role]}" title="Select all in this group" onclick={() => selectGroup(g)}>
              <ListChecksIcon />
            </Button>
          </div>
          <Collapsible.Content>
            {#if open}
              {#if g.subs}
                {#each g.subs as s (s.key)}
                  {@const sk = `${g.role}|${s.key}`}
                  <Collapsible.Root open={subOpen(sk, s.parts.length)} onOpenChange={(o) => (openSubs[sk] = o)} class="ml-3">
                    <Collapsible.Trigger data-nav="sub" title={s.title} class="hover:bg-muted focus-visible:ring-ring group flex w-full items-center gap-1.5 rounded-md px-1 py-1 text-left outline-none focus-visible:ring-2">
                      <ChevronRightIcon class="text-muted-foreground size-3 shrink-0 transition-transform group-data-[state=open]:rotate-90" />
                      <span class="truncate font-medium">{s.label}</span>
                      <span class="text-muted-foreground ml-auto text-xs whitespace-nowrap tabular-nums">{s.parts.length} · {fmt(mass(s.parts), 0)} g</span>
                    </Collapsible.Trigger>
                    <Collapsible.Content>
                      {#if subOpen(sk, s.parts.length)}{@render rowList(g, sk, s.parts, `${ROLE_LABEL[g.role]}: ${s.label}`)}{/if}
                    </Collapsible.Content>
                  </Collapsible.Root>
                {/each}
              {:else}
                {@render rowList(g, g.role, g.rows, `${ROLE_LABEL[g.role]} parts`)}
              {/if}
            {/if}
          </Collapsible.Content>
        </Collapsible.Root>
      {:else}
        {#if filtering}<Hint class="px-2 py-3">No part matches “{query.trim()}”.</Hint>{/if}
      {/each}
    </div>
    {#if sel.size > 1}
      <div class="bg-card sticky bottom-0 mt-auto flex flex-col gap-1.5 border-t px-2.5 py-2" role="toolbar" aria-label="Change the selected parts" data-testid="parts-bulk">
        <div class="flex items-center justify-between">
          <span class="font-medium tabular-nums">{sel.size} selected</span>
          <Button variant="ghost" size="xs" onclick={clearSelection}>Clear</Button>
        </div>
        <div class="grid grid-cols-2 gap-1.5">
          <NativeSelect.Root size="sm" class="w-full" aria-label="Set role of selected parts" value="" disabled={app.running}
            onchange={(e) => { const s = e.currentTarget as HTMLSelectElement, v = s.value as Role; s.value = ''; if (v) changeRoles(chosen, v); }}>
            <NativeSelect.Option value="">Set role…</NativeSelect.Option>
            {#each ROLES as r (r)}<NativeSelect.Option value={r}>{r}</NativeSelect.Option>{/each}
          </NativeSelect.Root>
          <NativeSelect.Root size="sm" class="w-full" aria-label="Set material of selected parts" value="" disabled={app.running || !chosenMesh.length}
            title={chosenMesh.length ? `Applies to the ${chosenMesh.length} meshed parts` : 'None of the selected parts is meshed'}
            onchange={(e) => { const s = e.currentTarget as HTMLSelectElement, v = s.value; s.value = ''; if (v) changeMaterials(chosen, v); }}>
            <NativeSelect.Option value="">Set material…</NativeSelect.Option>
            {#each MATERIALS as [k, label] (k)}<NativeSelect.Option value={k}>{label}</NativeSelect.Option>{/each}
          </NativeSelect.Root>
        </div>
      </div>
    {/if}
  </aside>
  <!-- a focusable separator is a widget (ARIA window splitter); svelte's checks do not know that -->
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div
    role="separator"
    aria-orientation="vertical"
    aria-label="Resize the parts list"
    aria-valuenow={app.partsWidth}
    tabindex="0"
    class="hover:bg-primary/30 focus-visible:bg-primary/40 absolute inset-y-0 -right-1 z-20 w-2 cursor-col-resize outline-none max-[1100px]:hidden"
    onpointerdown={drag}
    onkeydown={(e) => { if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); app.setPartsWidth(app.partsWidth + (e.key === 'ArrowRight' ? 16 : -16)); } }}
  ></div>
</div>
