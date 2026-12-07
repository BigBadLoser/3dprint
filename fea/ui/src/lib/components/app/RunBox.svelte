<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import { Button } from '$lib/components/ui/button';
  import JobLog from './JobLog.svelte';
  import Notice from './parts/Notice.svelte';

  const LABEL: Record<string, string> = { ingest: 'Reading the assembly', refresh: 'Updating detection', run: 'Analysing', fit: 'Fitting', cfd_setup: 'Checking airflow setup', cfd: 'Solving airflow' };

  const st = $derived(app.status);
  const running = $derived(st?.state === 'running');
  const line = $derived.by(() => {
    if (!st) return '';
    if (running) return `${LABEL[st.job ?? ''] || ''}: ${st.message} (${fmt(st.elapsed_s ?? 0, 0)} s)`;
    if (st.state === 'error') return `Failed: ${st.error}`;
    if (app.results) return `Analysed in ${fmt(app.results.timing_s.total, 0)} s · ${app.results.n_nodes.toLocaleString()} nodes`;
    return app.summary ? 'Ready to analyse.' : '';
  });
  const stale = $derived(!running && app.results ? app.project?.stale : false);

</script>

<section class="flex flex-col gap-2" aria-live="polite">
  <div class="flex items-center gap-3">
    {#if st?.state === 'error'}
      <Notice tone="error" class="flex-1" data-testid="status-line">{line}</Notice>
    {:else}
      <div class="flex-1" data-testid="status-line">{line}</div>
    {/if}
    <Button disabled={running || !app.summary} onclick={() => app.run()}>{app.results ? 'Run again' : 'Run analysis'}</Button>
  </div>
  {#if stale === 'full'}
    <Notice data-testid="stale">These results are from before your last changes to the parts or the mesh. Run again to update them.</Notice>
  {:else if stale === 'fast'}
    <Notice data-testid="stale">
      These results do not include the latest assumptions. Updating takes a few seconds.
      {#snippet action()}<Button variant="outline" size="xs" onclick={() => app.update()}>Update</Button>{/snippet}
    </Notice>
  {/if}
  {#if running || st?.state === 'error'}
    <JobLog status={st} />
  {/if}
</section>
