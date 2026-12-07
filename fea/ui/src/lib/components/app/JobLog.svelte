<script lang="ts">
  import type { Status } from '$lib/types';
  import { fmt } from '$lib/format';

  // What a running (or failed) job has reported, and under it what the programs it runs printed.
  let { status }: { status: Status | null } = $props();

  let log: HTMLPreElement | undefined = $state();
  let out: HTMLPreElement | undefined = $state();
  $effect(() => {
    status?.log; status?.console;
    if (log) log.scrollTop = 1e6;
    if (out) out.scrollTop = 1e6;
  });
  const quiet = $derived(status?.state === 'running' ? (status.quiet_s ?? 0) : 0);
</script>

{#if status?.log?.length}
  <pre bind:this={log} class="bg-muted max-h-40 overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap" data-testid="job-log">{status.log.join('\n')}</pre>
{/if}
{#if quiet >= 10}
  <p class="text-muted-foreground text-xs" data-testid="job-quiet">Still working: this step has run for {fmt(quiet, 0)} s without anything to report.</p>
{/if}
{#if status?.console?.length}
  <details class="text-xs">
    <summary class="text-muted-foreground cursor-pointer">Console output ({status.console.length} lines)</summary>
    <pre bind:this={out} class="bg-muted mt-1 max-h-56 overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap" data-testid="job-console">{status.console.join('\n')}</pre>
  </details>
{/if}
