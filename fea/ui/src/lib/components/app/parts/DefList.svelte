<script lang="ts">
	import type { Snippet } from 'svelte';
	import { cn } from '$lib/utils.js';

	// Terms and values side by side; fill it with Def rows.
	let { class: className, children, ...rest }: { class?: string; children?: Snippet; [key: string]: unknown } = $props();
</script>

<dl class={cn('grid grid-cols-[auto_1fr] gap-x-3 gap-y-1', className)} {...rest}>{@render children?.()}</dl>
