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
	$: tone = percent >= 85 ? 'red' : percent >= 70 ? 'amber' : 'blue';
	$: tokens = usage?.estimated_tokens || usage?.tokens || 0;
	$: description = `${$i18n.t('Context')} · ${$i18n.t('{{percent}}% used', { percent })} · ${tokens.toLocaleString()}/${Number(usage?.threshold).toLocaleString()}`;
</script>

{#if hasThreshold}
	<Tooltip content={description} className="flex min-w-0 w-full items-center h-1">
		<div
			role="progressbar"
			aria-label={$i18n.t('Context')}
			aria-valuemin={0}
			aria-valuemax={100}
			aria-valuenow={Math.min(percent, 100)}
			aria-valuetext={description}
			class="h-0.5 w-full overflow-hidden rounded-full {tone === 'red'
				? 'bg-red-100 dark:bg-red-950/60'
				: tone === 'amber'
					? 'bg-amber-100 dark:bg-amber-950/60'
					: 'bg-blue-100 dark:bg-blue-950/60'}"
		>
			<div
				class="h-full rounded-full transition-[width,background-color] duration-300 {tone === 'red'
					? 'bg-red-500 dark:bg-red-400'
					: tone === 'amber'
						? 'bg-amber-500 dark:bg-amber-400'
						: 'bg-blue-500 dark:bg-blue-400'}"
				style={`width: ${Math.min(percent, 100)}%`}
			></div>
		</div></Tooltip
	>
{/if}
