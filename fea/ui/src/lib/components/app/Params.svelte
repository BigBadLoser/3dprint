<script lang="ts">
  import { toast } from 'svelte-sonner';
  import { app } from '$lib/state.svelte';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import * as Select from '$lib/components/ui/select';
  import { Button } from '$lib/components/ui/button';
  import { Input } from '$lib/components/ui/input';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';

  const PARAMS: [string, string][] = [
    ['printed_fill', 'How solid the prints are (0.8 = 4 walls, 40 % infill)'],
    ['printed_E', 'Printed part modulus, as meshed (MPa)'],
    ['printed_density', 'Printed part density, as meshed (g/cm³)'],
    ['belt_width', 'Belt width (mm)'],
    ['belt_motors', 'Belt motors (2, or 4 for all-wheel drive)'],
    ['k_motor', 'Held motor stiffness at the belt (N/mm each)'],
    ['k_rack', 'Y carriages holding the beam square (N/mm per end)'],
    ['k_belt', 'Belt stiffness at the toolhead (N/mm)'],
    ['k_belt_y', 'Belt stiffness at the gantry (N/mm)'],
    ['k_rail_radial', 'Rail block stiffness, into rail (N/mm)'],
    ['k_rail_lateral', 'Rail block stiffness, across rail (N/mm)'],
    ['k_rail_roll', 'Rail block stiffness, rolling about the rail (N·mm/rad)'],
    ['beam_span', 'X beam span (mm)'],
    ['k_beam_end', 'Hold on each X beam end against twisting (N·mm/rad)'],
    ['gantry_extra_mass_g', 'Gantry mass besides beam and rail (g)'],
    ['joint_stiffness', 'Screw joint stiffness (× the worked-out value)'],
    ['clamp_cone_deg', 'Screw grip spread (°, 0 = under the head only, 30 = textbook)'],
    ['damping', 'Damping ratio'],
    ['damping_y', 'Damping ratio in gantry travel (empty: the same)'],
    ['mesh_size', 'Mesh size (mm)'],
    ['n_modes', 'Number of modes'],
  ];
  // values worked out from the assembly or from data sheets: empty means "use the worked-out value"
  const AUTO = new Set(['printed_E', 'printed_density', 'k_belt', 'k_belt_y', 'damping', 'k_rail_radial', 'k_rail_lateral', 'k_rail_roll', 'k_beam_end', 'beam_span', 'k_motor', 'k_rack', 'damping_y']);
  const FILAMENTS = ['ASA', 'ABS', 'PETG', 'PLA', 'PC'];
  const JOINTS = { soft: 'give a little (springs)', rigid: 'weld the parts together' };
  const GANTRY = { auto: 'flexes (from the CAD, or a 2020 + MGN12)', fixed: 'held rigid' };
  const AXES = ['X', 'Y', 'Z'];

  let open = $state(false);
  // number inputs bind numbers, or null when empty
  let values = $state<Record<string, string | number | null>>({});
  const str = (v: unknown) => (v == null ? '' : String(v)).trim();
  let sensor = $state<(string | number | null)[]>(['', '', '']);
  let material = $state('ASA');
  let gantry = $state<'auto' | 'fixed'>('auto');
  let joints = $state<'soft' | 'rigid'>('soft');

  // fill the form from the saved setup whenever it changes
  $effect(() => {
    const p = app.setup?.params;
    if (!p) return;
    values = Object.fromEntries(PARAMS.map(([k]) => [k, typeof p[k] === 'number' ? String(p[k]) : '']));
    const sp = p.sensor_point;
    sensor = Array.isArray(sp) && sp.length === 3 ? sp.map(String) : ['', '', ''];
    material = p.printed_material || 'ASA';
    gantry = p.gantry === 'fixed' ? 'fixed' : 'auto';
    joints = p.joints === 'rigid' ? 'rigid' : 'soft';
  });

  const num = (v: unknown) => (typeof v === 'number' ? String(+v.toPrecision(4)) : '');
  const auto = $derived.by(() => {
    const sum = app.summary;
    return {
      printed_E: sum?.materials?.printed?.E, printed_density: sum?.materials?.printed?.density,
      ...(sum?.assumed || {}), beam_span: app.results?.gantry?.span,
    } as Record<string, number | undefined>;
  });
  const fromProfile = $derived(app.summary?.from_profile ?? []);
  const sensorAuto = $derived(app.summary?.sensor?.point ?? app.results?.sensor?.point ?? null);

  async function apply() {
    const p = app.setup?.params;
    if (!p) return;
    for (const [k] of PARAMS) {
      const raw = str(values[k]), v = parseFloat(raw);
      if (raw === '') p[k] = AUTO.has(k) ? null : p[k];
      else if (Number.isFinite(v) && (v > 0 || (k === 'clamp_cone_deg' && v === 0))) p[k] = k === 'n_modes' || k === 'belt_motors' ? Math.round(v) : v;
    }
    const xyz = sensor.map((s) => parseFloat(str(s)));
    p.sensor_point = xyz.every(Number.isFinite) ? [xyz[0], xyz[1], xyz[2]] : null;
    p.printed_material = material;
    p.gantry = gantry;
    p.joints = joints;
    if (await app.saveSetup()) toast('Assumptions saved.');
  }
</script>

<Collapsible.Root bind:open>
  <Collapsible.Trigger class="group flex items-center gap-1 font-semibold">
    <ChevronRightIcon class="text-muted-foreground size-3.5 transition-transform group-data-[state=open]:rotate-90" />
    Model assumptions
  </Collapsible.Trigger>
  <Collapsible.Content>
    <div class="my-2 grid grid-cols-[1fr_110px] items-center gap-x-2 gap-y-1.5">
      <label class="text-muted-foreground" for="p-printed_material">Printed material</label>
      <Select.Root type="single" bind:value={material}>
        <Select.Trigger id="p-printed_material" size="sm" class="w-[110px] justify-self-end">{material}</Select.Trigger>
        <Select.Content>
          {#each FILAMENTS as m (m)}<Select.Item value={m} label={m} />{/each}
        </Select.Content>
      </Select.Root>
      <div class="col-span-2 flex items-center gap-2">
      <label class="text-muted-foreground flex-none" for="p-gantry">X beam</label>
      <Select.Root type="single" bind:value={gantry}>
        <Select.Trigger id="p-gantry" size="sm" class="ml-auto min-w-0 max-w-[260px]"><span class="truncate">{GANTRY[gantry]}</span></Select.Trigger>
        <Select.Content>
          {#each Object.entries(GANTRY) as [k, label] (k)}<Select.Item value={k} {label} />{/each}
        </Select.Content>
      </Select.Root>
      </div>
      <div class="col-span-2 flex items-center gap-2">
      <label class="text-muted-foreground flex-none" for="p-joints">Screw joints</label>
      <Select.Root type="single" bind:value={joints}>
        <Select.Trigger id="p-joints" size="sm" class="ml-auto min-w-0 max-w-[260px]"><span class="truncate">{JOINTS[joints]}</span></Select.Trigger>
        <Select.Content>
          {#each Object.entries(JOINTS) as [k, label] (k)}<Select.Item value={k} {label} />{/each}
        </Select.Content>
      </Select.Root>
      </div>
      {#each PARAMS as [k, label] (k)}
        <label class="text-muted-foreground" for="p-{k}">{label}</label>
        <Input id="p-{k}" type="number" step="any" class="h-8 w-[110px] justify-self-end text-right" bind:value={values[k]} placeholder={num(auto[k])} />
      {/each}
      {#each AXES as a, i (a)}
        <label class="text-muted-foreground" for="p-sensor-{a}">Accelerometer {a} (mm)</label>
        <Input id="p-sensor-{a}" type="number" step="any" class="h-8 w-[110px] justify-self-end text-right" bind:value={sensor[i]} placeholder={sensorAuto ? num(sensorAuto[i]) : ''} />
      {/each}
      <p class="text-muted-foreground col-span-2 text-xs">
        Empty fields use the value shown in grey: from the filament data sheet, the rail maker's catalogue, the belt maker's data or the CAD.
        Type a number to override, clear it to go back. The accelerometer position is used only when all three are filled.
        Use the same values for every design you compare. Changes to belts, rail, gantry, damping, modulus, screw joint stiffness and accelerometer show in the results within seconds; the rest need a new analysis.
      </p>
    </div>
    {#if fromProfile.length}
      <p class="text-muted-foreground mb-2 flex items-center gap-2 text-xs" data-testid="profile-note">
        <span class="flex-1">{fromProfile.length} of the grey values were fitted to a measurement{app.profile.source ? ` on ${app.profile.source}` : ''} and saved as the printer profile.</span>
        <Button variant="outline" size="xs" onclick={() => app.forgetProfile()} disabled={app.running}>Forget profile</Button>
      </p>
    {/if}
    <Button variant="outline" onclick={apply} disabled={app.running}>Apply</Button>
  </Collapsible.Content>
</Collapsible.Root>
