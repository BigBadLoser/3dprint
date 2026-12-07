<script lang="ts">
	import type { Snippet } from 'svelte';
	import * as Table from '$lib/components/ui/table';
	import { cn } from '$lib/utils.js';

	// shadcn's Table, tightened for the narrow side panel: 13 px text, dense rows and cells.
	// A cell (Table.Head or Table.Cell) marked `data-num` is right-aligned with tabular digits.
	let { class: className, children, ...rest }: { class?: string; children?: Snippet; [key: string]: unknown } = $props();
</script>

<Table.Root
	class={cn('text-[13px] [&_th]:h-7 [&_th]:px-1 [&_td]:px-1 [&_td]:py-1 [&_[data-num]]:text-right [&_[data-num]]:tabular-nums', className)}
	{...rest}
>
	{@render children?.()}
</Table.Root>
