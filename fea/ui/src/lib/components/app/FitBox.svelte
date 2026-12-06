<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import { Button } from '$lib/components/ui/button';

  const fit = $derived(app.fit);
  const UNIT: Record<string, string> = { k_belt: 'N/mm', k_belt_y: 'N/mm', k_rail: 'N/mm', k_nod: 'N·mm/rad', printed_E: 'MPa', damping: '', damping_y: '', joint_stiffness: '×' };
  const val = (v: number) => (v < 1 ? fmt(v, 3) : v < 100 ? fmt(v, 1) : Math.round(v).toLocaleString());
  // typical difference between the two curves, as a percentage of the model's value
  const pct = (e: number) => `${Math.round((Math.exp(e) - 1) * 100)} %`;
</script>

<section class="bg-muted/40 flex flex-col gap-2 rounded-md border p-3 text-xs" data-testid="fit">
  <div class="flex items-center gap-2">
    <h3 class="flex-1 font-semibold">Match the model to the measurement</h3>
    <Button variant="outline" size="xs" disabled={app.running} onclick={() => app.runFit()}>{fit ? 'Fit again' : 'Fit'}</Button>
  </div>
  {#if !fit}
    <p class="text-muted-foreground">
      Adjusts what the CAD cannot know (belt stiffness, damping, how firmly the beam ends and rail block resist nodding, how stiff the plastic and the screw joints turned out) until the response at the
      accelerometer follows the measured curve. Takes about ten seconds.
    </p>
  {:else}
    <table class="w-full border-collapse">
      <thead>
        <tr class="text-muted-foreground text-left">
          <th class="font-normal">Assumption</th><th class="text-right font-normal">was</th><th class="text-right font-normal">fitted</th><th class="text-right font-normal">change</th>
        </tr>
      </thead>
      <tbody>
        {#each fit.changes as c (c.name)}
          {@const k = c.keys[0]}
          <tr>
            <td>{c.label}{#if c.at_limit}<span class="text-amber-700 dark:text-amber-400" title="The fit pushed this as far as it is allowed to go; something else is probably off."> (at limit)</span>{/if}</td>
            <td class="text-muted-foreground text-right tabular-nums">{val(c.old[k])}</td>
            <td class="text-right tabular-nums">{val(c.new[k])} {UNIT[c.name]}</td>
            <td class="text-right tabular-nums">×{fmt(c.factor, 2)}</td>
          </tr>
        {/each}
      </tbody>
    </table>
    {#if fit.undetermined.length}
      <p class="text-muted-foreground">
        Left as it was, because this measurement does not depend on it: {fit.undetermined.map((u) => u.label).join(', ')}.
      </p>
    {/if}
    <p class="text-muted-foreground">
      Typical gap between model and measurement, {fit.range_hz[0]}–{fit.range_hz[1]} Hz: {pct(fit.error.before)} before, {pct(fit.error.after)} with these values.
    </p>
    <div class="flex flex-wrap gap-2">
      <Button size="xs" disabled={app.running} onclick={() => app.applyFit(false)}>Use for this project</Button>
      <Button variant="outline" size="xs" disabled={app.running} onclick={() => app.applyFit(true)} title="Other projects use these values wherever their own are left empty">Use for every project (printer profile)</Button>
      <Button variant="ghost" size="xs" disabled={app.running} onclick={() => app.discardFit()}>Discard</Button>
    </div>
  {/if}
</section>
