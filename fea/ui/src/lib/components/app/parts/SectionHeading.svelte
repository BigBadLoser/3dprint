<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cn } from '$lib/utils.js';

	// The one heading style of the side panels: `sub` is a heading inside a section.
	let { as = 'h2', sub = false, class: className, children, ...rest }: {
		as?: 'h2' | 'h3' | 'figcaption';
		sub?: boolean;
		class?: string;
		children?: Snippet;
		[key: string]: unknown;
	} = $props();
</script>

<svelte:element
	this={as}
	class={cn(sub ? 'font-semibold' : 'text-muted-foreground text-xs font-semibold tracking-wide uppercase', className)}
	{...rest}
>
	{@render children?.()}
</svelte:element>
