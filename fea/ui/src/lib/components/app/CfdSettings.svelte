<script lang="ts">
  import { toast } from 'svelte-sonner';
  import { app } from '$lib/state.svelte';
  import * as Collapsible from '$lib/components/ui/collapsible';
  import { Button } from '$lib/components/ui/button';
  import { Input } from '$lib/components/ui/input';
  import { Switch } from '$lib/components/ui/switch';
  import * as NativeSelect from '$lib/components/ui/native-select';
  import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';

  // the defaults of tfea/params.py; an empty field means the default
  const FIELDS: [string, string, number][] = [
    ['cfd_cell_mm', 'Cell size (mm): finds the duct and narrow outlets; with Blocks it is also the solve mesh', 0.5],
    ['cfd_bed_gap', 'Nozzle tip to bed (mm)', 0.2],
    ['cfd_fan_speed', 'Fan speed (fraction of full, 0.6 = 60 %)', 1.0],
    ['cfd_iterations', 'Solver iterations per flow', 500],
    ['cfd_margin', 'Open air kept around the duct (mm)', 5.0],
    ['cfd_leak_r', 'Gaps narrower than twice this do not join the duct (mm)', 1.0],
    ['cfd_max_cells', 'Most cells to solve (above: coarser cells)', 800000],
  ];
  const BOX = ['x', 'y', 'z'];

  let open = $state(false);
  let values = $state<Record<string, string | number | null>>({});
  let turbulent = $state(true);
  let mesh = $state('fitted');
  let box = $state<(string | number | null)[]>(['', '', '', '', '', '']);
  let seals = $state('');
  const str = (v: unknown) => (v == null ? '' : String(v)).trim();
  const six = (b: unknown) => (Array.isArray(b) && b.length === 2 ? [...b[0], ...b[1]] : null);

  $effect(() => {
    const p = app.setup?.params;
    if (!p) return;
    values = Object.fromEntries(FIELDS.map(([k]) => [k, typeof p[k] === 'number' ? String(p[k]) : '']));
    turbulent = p.cfd_turbulent !== false;
    mesh = p.cfd_mesh === 'blocks' ? 'blocks' : 'fitted';
    box = (six(p.cfd_box) ?? ['', '', '', '', '', '']).map(String);
    seals = ((p.cfd_seals as number[][][] | undefined) || []).map((s) => six(s)!.join(' ')).join('\n');
  });

  const nums = (s: string) => s.split(/[\s,;]+/).filter(Boolean).map(Number);
  const pair = (v: number[]) => [v.slice(0, 3).map((x, i) => Math.min(x, v[i + 3])), v.slice(0, 3).map((x, i) => Math.max(x, v[i + 3]))];

  async function apply() {
    const out: Record<string, unknown> = {};
    for (const [k] of FIELDS) {
      const raw = str(values[k]), v = parseFloat(raw);
      out[k] = raw === '' ? null : Number.isFinite(v) && v > 0 ? (k === 'cfd_iterations' || k === 'cfd_max_cells' ? Math.round(v) : v) : app.setup?.params[k] ?? null;
    }
    out.cfd_turbulent = turbulent;
    out.cfd_mesh = mesh;
    const b = box.map((x) => parseFloat(str(x)));
    out.cfd_box = b.every(Number.isFinite) ? pair(b) : null;
    const lines = seals.split('\n').map((l) => l.trim()).filter(Boolean);
    const parsed = lines.map(nums);
    if (parsed.some((v) => v.length !== 6 || !v.every(Number.isFinite))) {
      toast.error('Each seal is one line of six numbers: x y z of one corner, then of the opposite corner (mm).');
      return;
    }
    out.cfd_seals = parsed.map(pair);
    if (await app.saveCfdParams(out)) toast('Airflow settings saved. Check the setup again to see their effect.');
  }
</script>

<Collapsible.Root bind:open>
  <Collapsible.Trigger class="group flex items-center gap-1 font-semibold">
    <ChevronRightIcon class="text-muted-foreground size-3.5 transition-transform group-data-[state=open]:rotate-90" />
    Airflow settings
  </Collapsible.Trigger>
  <Collapsible.Content>
    <div class="my-2 grid grid-cols-[1fr_110px] items-center gap-x-2 gap-y-1.5">
      {#each FIELDS as [k, label, dflt] (k)}
        <label class="text-muted-foreground" for="c-{k}">{label}</label>
        <Input id="c-{k}" type="number" step="any" class="h-8 w-[110px] justify-self-end text-right" bind:value={values[k]} placeholder={String(dflt)} />
      {/each}
      <label class="text-muted-foreground" for="c-turb">Turbulence model (off: laminar)</label>
      <Switch id="c-turb" class="justify-self-end" bind:checked={turbulent} />
      <label class="text-muted-foreground" for="c-mesh">Mesh for the solve</label>
      <NativeSelect.Root id="c-mesh" size="sm" class="w-[110px] justify-self-end" bind:value={mesh}>
        <NativeSelect.Option value="fitted">Fitted</NativeSelect.Option>
        <NativeSelect.Option value="blocks">Blocks</NativeSelect.Option>
      </NativeSelect.Root>
    </div>
    <p class="text-muted-foreground mb-2 text-xs">Fitted: cells follow the duct's surfaces, accurate (the default). Blocks: plain cubes, a rough preview only, and the pressure is overestimated.</p>
    <p class="text-muted-foreground mb-1 text-xs">Box of air to solve, two opposite corners in CAD mm (empty: around the duct and the nozzle, down to the bed).</p>
    <div class="mb-2 grid grid-cols-3 gap-1">
      {#each box as _, i (i)}
        <Input type="number" step="any" class="h-8 text-right" aria-label="Box corner {i < 3 ? 1 : 2} {BOX[i % 3]}" placeholder="{BOX[i % 3]}{i < 3 ? '₁' : '₂'}" bind:value={box[i]} />
      {/each}
    </div>
    <label class="text-muted-foreground mb-1 block text-xs" for="c-seals">
      Seals: boxes counted as solid while the duct is looked for, one per line as x₁ y₁ z₁ x₂ y₂ z₂ (CAD mm).
      Use one where the duct is joined to a cavity it should not be (a heatsink pocket, for example).
    </label>
    <textarea id="c-seals" rows="3" bind:value={seals} placeholder="-10 -5 20 10 5 24"
              class="border-input bg-background mb-2 w-full rounded-md border px-2 py-1 font-mono text-xs"></textarea>
    <p class="text-muted-foreground mb-2 text-xs">
      Fan type and speed take effect at once on solved results. Cell size, box, seals and gaps need the setup checked again and a new solve;
      iterations and the turbulence model, a new solve. Use the same settings for designs you compare.
    </p>
    <Button variant="outline" onclick={apply} disabled={app.running}>Apply</Button>
  </Collapsible.Content>
</Collapsible.Root>
