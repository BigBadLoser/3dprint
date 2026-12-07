<script lang="ts">
  import { onMount } from 'svelte';
  import { ModeWatcher } from 'mode-watcher';
  import { app } from '$lib/state.svelte';
  import { Toaster } from '$lib/components/ui/sonner';
  import * as Tooltip from '$lib/components/ui/tooltip';
  import { Button } from '$lib/components/ui/button';
  import * as Card from '$lib/components/ui/card';
  import Header from '$lib/components/app/Header.svelte';
  import PartsPanel from '$lib/components/app/PartsPanel.svelte';
  import Viewport from '$lib/components/app/Viewport.svelte';
  import RunBox from '$lib/components/app/RunBox.svelte';
  import Detected from '$lib/components/app/Detected.svelte';
  import Params from '$lib/components/app/Params.svelte';
  import Results from '$lib/components/app/Results.svelte';
  import CfdPanel from '$lib/components/app/CfdPanel.svelte';

  let file: HTMLInputElement;
  const upload = () => file.click();

  onMount(() => { app.init(); });
</script>

<ModeWatcher defaultMode="system" disableTransitions />
<Toaster position="bottom-center" richColors={false} duration={5000} />
<input
  bind:this={file}
  type="file"
  accept=".step,.stp,.STEP,.STP"
  hidden
  data-testid="step-file"
  onchange={(e) => {
    const inp = e.currentTarget as HTMLInputElement, f = inp.files?.[0];
    inp.value = '';
    if (f) app.upload(f);
  }}
/>

<Tooltip.Provider delayDuration={300}>
  <div class="flex h-full flex-col bg-[color-mix(in_oklch,var(--background),var(--foreground)_3%)]">
    <Header onUpload={upload} />
    {#if app.loaded && !app.projects.length}
      <main class="grid flex-1 place-items-center">
        <Card.Root class="max-w-[440px]">
          <Card.Header>
            <Card.Title>Upload a toolhead assembly</Card.Title>
          </Card.Header>
          <Card.Content>
            <p>Export the whole toolhead as one STEP file, including the rail block it rides on, the hotend,
              the motor and the screws. Parts, screws, the rail and the nozzle are detected from it.</p>
            <div><Button onclick={upload}>Choose STEP file…</Button></div>
          </Card.Content>
        </Card.Root>
      </main>
    {:else if app.projects.length}
      <main style="--parts-w: {app.partsWidth}px" class="grid min-h-0 flex-1 grid-cols-[var(--parts-w)_minmax(0,1fr)_400px] max-[1100px]:grid-cols-[240px_minmax(0,1fr)]">
        <PartsPanel />
        <Viewport />
        <aside class="bg-card flex min-h-0 flex-col gap-4 overflow-y-auto border-l p-3 max-[1100px]:col-span-full max-[1100px]:border-t max-[1100px]:border-l-0">
          {#if app.tab === 'cfd'}
            <CfdPanel />
          {:else}
            <RunBox />
            <Detected />
            {#if app.setup}<Params />{/if}
            <Results />
          {/if}
        </aside>
      </main>
    {/if}
  </div>
</Tooltip.Provider>
