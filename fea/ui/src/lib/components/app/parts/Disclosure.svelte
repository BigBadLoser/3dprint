<script lang="ts">
	import type { Snippet } from 'svelte';
	import * as Collapsible from '$lib/components/ui/collapsible';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';

	// A collapsible section: chevron, title, content. `tone`: warn is amber, quiet is plain muted text.
	let { open = $bindable(false), tone = 'default', title, children, class: className, contentClass, contentProps = {}, ...rest }: {
		open?: boolean;
		tone?: 'default' | 'warn' | 'quiet';
		title: Snippet;
		children?: Snippet;
		class?: string;
		contentClass?: string;
		contentProps?: Record<string, unknown>;
		[key: string]: unknown;
	} = $props();
</script>

<Collapsible.Root bind:open class={className} {...rest}>
	<Collapsible.Trigger
		class="group flex items-center gap-1 {tone === 'warn' ? 'text-warn font-semibold' : tone === 'quiet' ? 'text-muted-foreground' : 'font-semibold'}"
	>
		<ChevronRightIcon class="size-3.5 transition-transform group-data-[state=open]:rotate-90 {tone === 'warn' ? '' : 'text-muted-foreground'}" />
		{@render title()}
	</Collapsible.Trigger>
	<Collapsible.Content class={contentClass} {...contentProps}>{@render children?.()}</Collapsible.Content>
</Collapsible.Root>
