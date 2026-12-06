<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import {
		previewOutgoingHistory,
		type ContextHistory,
		type HistoryPreviewUsage
	} from '$lib/utils/contextUsage';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let history: ContextHistory = { currentId: null, messages: {} };
	export let usage: HistoryPreviewUsage | null = null;
	export let draft = '';
	export let compactionEnabled = false;
	export let onDetails: () => void = () => {};
	$: preview = previewOutgoingHistory(history, usage, draft, compactionEnabled);
</script>

<button
	type="button"
	class="mx-3 w-fit max-w-[calc(100%-1.5rem)] text-left text-xs leading-5 text-base-500 transition hover:text-base-700 dark:text-base-400 dark:hover:text-base-200"
	on:click={onDetails}
	aria-label={$i18n.t('Outgoing conversation history')}
>
	<span data-testid="history-preview">
		{#if preview.partial}
			{$i18n.t('Next message: at least {{turns}} historical turns loaded.', {
				turns: preview.turns
			})}
		{:else if preview.willCompact && !preview.predicted}
			{$i18n.t('Next message: {{turns}} historical turns before automatic compaction.', {
				turns: preview.turns
			})}
		{:else}
			{$i18n.t('Next message: about {{turns}} historical turns.', { turns: preview.turns })}
		{/if}
		{#if preview.hasSummary}
			<span>{$i18n.t('Plus the current compaction summary.')}</span>
		{/if}
		{#if preview.predicted}
			<span>{$i18n.t('Estimated after automatic compaction.')}</span>
		{/if}
	</span>
	<span class="sr-only"
		>{$i18n.t(
			'One turn is one user message and its replies. Excludes the message being composed. Click to view context status.'
		)}</span
	>
</button>
