<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cn } from '$lib/utils.js';
	import { Label } from '$lib/components/ui/label';

	// Caption and help text. With `for` it is the label of a field.
	let { as = 'p', class: className, children, ...rest }: {
		as?: 'p' | 'div' | 'span' | 'li';
		class?: string;
		children?: Snippet;
		[key: string]: unknown;
	} = $props();
	const look = 'text-muted-foreground text-xs';
</script>

{#if rest.for}
	<Label class={cn(look, 'block leading-snug font-normal', className)} {...rest}>{@render children?.()}</Label>
{:else}
	<svelte:element this={as} class={cn(look, className)} {...rest}>{@render children?.()}</svelte:element>
{/if}
