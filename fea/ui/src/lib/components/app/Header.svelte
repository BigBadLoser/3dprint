<script lang="ts">
  import { app } from '$lib/state.svelte';
  import * as Select from '$lib/components/ui/select';
  import * as Dialog from '$lib/components/ui/dialog';
  import * as AlertDialog from '$lib/components/ui/alert-dialog';
  import { Button, buttonVariants } from '$lib/components/ui/button';
  import { Input } from '$lib/components/ui/input';
  import UploadIcon from '@lucide/svelte/icons/upload';

  let { onUpload }: { onUpload: () => void } = $props();

  const NONE = '__none__';
  const compareOptions = $derived(app.projects.filter((p) => p.id !== app.id && (app.tab === 'cfd' ? p.cfd?.results : p.has_results)));

  let renameOpen = $state(false);
  let deleteOpen = $state(false);
  let newName = $state('');

  function openRename() {
    newName = app.project?.name || '';
    renameOpen = true;
  }
  async function submitRename(e: SubmitEvent) {
    e.preventDefault();
    if (!newName.trim()) return;
    await app.rename(newName);
    renameOpen = false;
  }
</script>

<header class="bg-card flex flex-wrap items-center gap-3 border-b px-3 py-2">
  <h1 class="mr-2 text-[15px] font-semibold">Toolhead FEA</h1>
  {#if app.projects.length}
    <div class="text-muted-foreground flex items-center gap-1.5">
      <span id="design-label">Design</span>
      <Select.Root type="single" value={app.id ?? undefined} onValueChange={(v) => v && v !== app.id && app.open(v)}>
        <Select.Trigger size="sm" class="max-w-72 min-w-44 text-foreground" aria-labelledby="design-label">
          <span class="truncate">{app.project?.name || app.id}</span>
        </Select.Trigger>
        <Select.Content>
          {#each app.projects as p (p.id)}<Select.Item value={p.id} label={p.name || p.id} />{/each}
        </Select.Content>
      </Select.Root>
    </div>
  {/if}
  <Button size="sm" onclick={onUpload}><UploadIcon />Upload STEP…</Button>
  {#if app.projects.length}
    <div class="text-muted-foreground flex items-center gap-1.5">
      <span id="compare-label">Compare with</span>
      <Select.Root
        type="single"
        value={app.compareId ?? NONE}
        onValueChange={(v) => app.setCompare(v && v !== NONE ? v : null)}
      >
        <Select.Trigger size="sm" class="max-w-72 min-w-36 text-foreground" aria-labelledby="compare-label">
          <span class="truncate">{app.compareId ? app.name(app.compareId) : '—'}</span>
        </Select.Trigger>
        <Select.Content>
          <Select.Item value={NONE} label="—" />
          {#each compareOptions as p (p.id)}<Select.Item value={p.id} label={p.name || p.id} />{/each}
        </Select.Content>
      </Select.Root>
    </div>
  {/if}
  <span class="flex-1"></span>
  {#if app.project}
    <Button variant="ghost" size="sm" title="Rename this design" onclick={openRename}>Rename</Button>
    <Button variant="ghost" size="sm" title="Delete this design" onclick={() => (deleteOpen = true)}>Delete</Button>
  {/if}
</header>

<Dialog.Root bind:open={renameOpen}>
  <Dialog.Content class="sm:max-w-md">
    <form onsubmit={submitRename} class="grid gap-4">
      <Dialog.Header>
        <Dialog.Title>Rename this design</Dialog.Title>
      </Dialog.Header>
      <Input bind:value={newName} aria-label="Name for this design" maxlength={120} />
      <Dialog.Footer>
        <Button variant="outline" type="button" onclick={() => (renameOpen = false)}>Cancel</Button>
        <Button type="submit" disabled={!newName.trim()}>Rename</Button>
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>

<AlertDialog.Root bind:open={deleteOpen}>
  <AlertDialog.Content>
    <AlertDialog.Header>
      <AlertDialog.Title>Delete "{app.project?.name}" and its results?</AlertDialog.Title>
      <AlertDialog.Description>This removes the uploaded STEP file, the detected setup and any results. It cannot be undone.</AlertDialog.Description>
    </AlertDialog.Header>
    <AlertDialog.Footer>
      <AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
      <AlertDialog.Action class={buttonVariants({ variant: 'destructive' })} onclick={() => { deleteOpen = false; app.remove(); }}>Delete</AlertDialog.Action>
    </AlertDialog.Footer>
  </AlertDialog.Content>
</AlertDialog.Root>
