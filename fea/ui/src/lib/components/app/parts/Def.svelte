<script lang="ts">
	import type { Snippet } from 'svelte';

	// One term and its value (numbers aligned) in a DefList; `label` replaces `name` when the term needs markup.
	let { name = '', label, children }: { name?: string; label?: Snippet; children?: Snippet } = $props();
</script>

<dt class="text-muted-foreground">{#if label}{@render label()}{:else}{name}{/if}</dt>
<dd class="tabular-nums">{@render children?.()}</dd>
