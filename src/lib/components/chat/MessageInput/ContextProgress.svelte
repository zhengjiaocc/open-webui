<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import type { HistoryPreviewUsage } from '$lib/utils/contextUsage';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let usage: (HistoryPreviewUsage & { percent?: number | null }) | null = null;
	$: hasThreshold = Number(usage?.threshold) > 0;
	$: percent = hasThreshold ? Math.max(0, Math.round(usage?.percent ?? 0)) : 0;
	$: tokens = usage?.estimated_tokens || usage?.tokens || 0;
	$: description = `${$i18n.t('Context')} · ${$i18n.t('{{percent}}% used', { percent })} · ${tokens.toLocaleString()}/${Number(usage?.threshold).toLocaleString()}`;
</script>

{#if hasThreshold}
	<Tooltip content={description} className="flex min-w-4 flex-1 items-center self-stretch">
		<div
			role="progressbar"
			aria-label={$i18n.t('Context')}
			aria-valuemin={0}
			aria-valuemax={100}
			aria-valuenow={Math.min(percent, 100)}
			aria-valuetext={description}
			class="h-0.5 w-full overflow-hidden rounded-full bg-base-100 dark:bg-base-0/8"
		>
			<div
				class="h-full rounded-full bg-base-300 dark:bg-base-0/20"
				style={`width: ${Math.min(percent, 100)}%`}
			></div>
		</div></Tooltip
	>
{/if}
