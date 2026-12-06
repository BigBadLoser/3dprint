<script lang="ts">
  import { app } from '$lib/state.svelte';
  import { fmt } from '$lib/format';
  import { Button } from '$lib/components/ui/button';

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

  let log: HTMLPreElement | undefined = $state();
  $effect(() => {
    st?.log;
    if (log) log.scrollTop = 1e6;
  });
</script>

<section class="flex flex-col gap-2" aria-live="polite">
  <div class="flex items-center gap-3">
    <div class="flex-1 {st?.state === 'error' ? 'text-destructive' : ''}" data-testid="status-line">{line}</div>
    <Button disabled={running || !app.summary} onclick={() => app.run()}>{app.results ? 'Run again' : 'Run analysis'}</Button>
  </div>
  {#if stale === 'full'}
    <p class="text-xs text-amber-700 dark:text-amber-400" data-testid="stale">These results are from before your last changes to the parts or the mesh. Run again to update them.</p>
  {:else if stale === 'fast'}
    <p class="flex items-center gap-2 text-xs text-amber-700 dark:text-amber-400" data-testid="stale">
      <span class="flex-1">These results do not include the latest assumptions. Updating takes a few seconds.</span>
      <Button variant="outline" size="xs" onclick={() => app.update()}>Update</Button>
    </p>
  {/if}
  {#if running}
    <div class="bg-muted relative h-1 overflow-hidden rounded-full" role="progressbar" aria-label="Working">
      <div class="progress-bar bg-primary absolute inset-y-0 w-1/3 rounded-full"></div>
    </div>
    {#if st?.log?.length}<pre bind:this={log} class="bg-muted max-h-36 overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap">{(st?.log || []).join('\n')}</pre>{/if}
  {/if}
</section>

<style>
  .progress-bar { animation: slide 1.4s ease-in-out infinite; }
  @keyframes slide { from { left: -33%; } to { left: 100%; } }
  @media (prefers-reduced-motion: reduce) { .progress-bar { animation: none; left: 0; width: 100%; opacity: .5; } }
</style>
