<script lang="ts">
  import type { Status } from '$lib/types';
  import { fmt } from '$lib/format';
  import { Progress } from '$lib/components/ui/progress';
  import Disclosure from './parts/Disclosure.svelte';
  import Hint from './parts/Hint.svelte';

  // What a running (or failed) job has reported, and under it what the programs it runs printed.
  // While the job runs, an indeterminate bar (the job reports no fraction) shows above.
  let { status }: { status: Status | null } = $props();

  let log: HTMLPreElement | undefined = $state();
  let out: HTMLPreElement | undefined = $state();
  $effect(() => {
    status?.log; status?.console;
    if (log) log.scrollTop = 1e6;
    if (out) out.scrollTop = 1e6;
  });
  const quiet = $derived(status?.state === 'running' ? (status.quiet_s ?? 0) : 0);
  // the log boxes: monospace text that scrolls by itself (their scrollTop follows the newest line)
  const PRE = 'bg-muted overflow-auto rounded-md p-2 text-[11px] whitespace-pre-wrap';
</script>

{#if status?.state === 'running'}
  <Progress value={null} aria-label="Working" class="animate-pulse" />
{/if}
{#if status?.log?.length}
  <pre bind:this={log} class="{PRE} max-h-40" data-testid="job-log">{status.log.join('\n')}</pre>
{/if}
{#if quiet >= 10}
  <Hint data-testid="job-quiet">Still working: this step has run for {fmt(quiet, 0)} s without anything to report.</Hint>
{/if}
{#if status?.console?.length}
  <Disclosure tone="quiet" class="text-xs">
    {#snippet title()}Console output ({status.console?.length} lines){/snippet}
    <pre bind:this={out} class="{PRE} mt-1 max-h-56" data-testid="job-console">{status.console.join('\n')}</pre>
  </Disclosure>
{/if}
