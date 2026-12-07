<script lang="ts">
	import type { Snippet } from 'svelte';

	// A legend entry: a colour key (line, dot or square; `dashed` for a dashed line) and its label.
	let { kind = 'square', color, dashed = false, small = false, children }: {
		kind?: 'line' | 'dot' | 'square';
		color: string;
		dashed?: boolean;
		small?: boolean;
		children?: Snippet;
	} = $props();
</script>

<span class="inline-flex items-center gap-1.5">
	{#if kind === 'line'}
		<i class="h-0 w-3.5 shrink-0 border-t-2 {dashed ? 'border-dashed' : ''}" style="border-color: {color}"></i>
	{:else}
		<i class="shrink-0 {small ? 'size-2' : 'size-2.5'} {kind === 'dot' ? 'rounded-full' : 'rounded-[2px]'}" style="background: {color}"></i>
	{/if}
	{@render children?.()}
</span>
