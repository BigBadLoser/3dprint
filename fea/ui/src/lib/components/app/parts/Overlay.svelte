<script lang="ts">
	import type { Snippet } from 'svelte';
	import * as Card from '$lib/components/ui/card';
	import { cn } from '$lib/utils.js';

	// A translucent shadcn Card laid over the 3-D view (legend, hint, design name); `class` places it.
	let { small = false, truncate = false, class: className, children, ...rest }: {
		small?: boolean;
		truncate?: boolean;
		class?: string;
		children?: Snippet;
		[key: string]: unknown;
	} = $props();
</script>

<Card.Root
	size="sm"
	class={cn('bg-card/85 pointer-events-none absolute gap-0 py-1.5 shadow-none backdrop-blur-sm [--card-spacing:--spacing(2.5)]', small && 'text-xs', className)}
	{...rest}
>
	<Card.Content class={truncate ? 'block truncate' : 'gap-1'}>{@render children?.()}</Card.Content>
</Card.Root>
