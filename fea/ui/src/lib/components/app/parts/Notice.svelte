<script lang="ts">
	import type { Snippet } from 'svelte';
	import * as Alert from '$lib/components/ui/alert';

	// A warning or an error in a side panel (shadcn Alert, made compact for the narrow panel); `action` is a button shown at its right.
	let { tone = 'warn', action, children, ...rest }: {
		tone?: 'warn' | 'error';
		action?: Snippet;
		children?: Snippet;
		[key: string]: unknown;
	} = $props();
</script>

<Alert.Root
	variant={tone === 'error' ? 'destructive' : 'default'}
	role={tone === 'error' ? 'alert' : 'status'}
	class="px-3 py-2 *:data-[slot=alert-description]:text-xs {tone === 'warn' ? 'text-warn *:data-[slot=alert-description]:text-warn' : ''}"
	{...rest}
>
	<Alert.Description>{@render children?.()}</Alert.Description>
	{#if action}<Alert.Action>{@render action()}</Alert.Action>{/if}
</Alert.Root>
