<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import { Button } from '$lib/components/ui/button';
  import * as Card from '$lib/components/ui/card';
  import * as Table from '$lib/components/ui/table';
  import DataTable from './parts/DataTable.svelte';
  import Hint from './parts/Hint.svelte';

  const fit = $derived(app.fit);
  const UNIT: Record<string, string> = { k_belt: 'N/mm', k_belt_y: 'N/mm', k_rail: 'N/mm', k_nod: 'N·mm/rad', printed_E: 'MPa', damping: '', damping_y: '', joint_stiffness: '×' };
  const val = (v: number) => (v < 1 ? fmt(v, 3) : v < 100 ? fmt(v, 1) : Math.round(v).toLocaleString());
  // typical difference between the two curves, as a percentage of the model's value
  const pct = (e: number) => `${Math.round((Math.exp(e) - 1) * 100)} %`;
</script>

<Card.Root size="sm" data-testid="fit">
  <Card.Header>
    <Card.Title>Match the model to the measurement</Card.Title>
    <Card.Action>
      <Button variant="outline" size="xs" disabled={app.running} onclick={() => app.runFit()}>{fit ? 'Fit again' : 'Fit'}</Button>
    </Card.Action>
  </Card.Header>
  <Card.Content>
    {#if !fit}
      <Hint>
        Adjusts what the CAD cannot know (belt stiffness, damping, how firmly the beam ends and rail block resist nodding, how stiff the plastic and the screw joints turned out) until the response at the
        accelerometer follows the measured curve. Takes about ten seconds.
      </Hint>
    {:else}
      <DataTable>
        <Table.Header>
          <Table.Row>
            <Table.Head>Assumption</Table.Head><Table.Head data-num>was</Table.Head><Table.Head data-num>fitted</Table.Head><Table.Head data-num>change</Table.Head>
          </Table.Row>
        </Table.Header>
        <Table.Body>
          {#each fit.changes as c (c.name)}
            {@const k = c.keys[0]}
            <Table.Row>
              <Table.Cell>{c.label}{#if c.at_limit}<span class="text-warn" title="The fit pushed this as far as it is allowed to go; something else is probably off."> (at limit)</span>{/if}</Table.Cell>
              <Table.Cell data-num class="text-muted-foreground">{val(c.old[k])}</Table.Cell>
              <Table.Cell data-num>{val(c.new[k])} {UNIT[c.name]}</Table.Cell>
              <Table.Cell data-num>×{fmt(c.factor, 2)}</Table.Cell>
            </Table.Row>
          {/each}
        </Table.Body>
      </DataTable>
      {#if fit.undetermined.length}
        <Hint>
          Left as it was, because this measurement does not depend on it: {fit.undetermined.map((u) => u.label).join(', ')}.
        </Hint>
      {/if}
      <Hint>
        Typical gap between model and measurement, {fit.range_hz[0]}–{fit.range_hz[1]} Hz: {pct(fit.error.before)} before, {pct(fit.error.after)} with these values.
      </Hint>
      <div class="flex flex-wrap gap-2">
        <Button size="xs" disabled={app.running} onclick={() => app.applyFit(false)}>Use for this project</Button>
        <Button variant="outline" size="xs" disabled={app.running} onclick={() => app.applyFit(true)} title="Other projects use these values wherever their own are left empty">Use for every project (printer profile)</Button>
        <Button variant="ghost" size="xs" disabled={app.running} onclick={() => app.discardFit()}>Discard</Button>
      </div>
    {/if}
  </Card.Content>
</Card.Root>
