<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { createMessagesList } from '$lib/utils';
	import { getCompactionState } from '$lib/utils/contextUsage';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let history;
	export let contextUsage: {
		estimated_tokens?: number;
		tokens?: number;
		threshold?: number;
		compaction_summary?: string;
		current_message_id?: string;
	} | null = null;
	export let manualCompacting = false;
	export let manualCompactionFailed = false;
	let showSummary = false;
	$: localState = getCompactionState(createMessagesList(history, history?.currentId));
	$: savedSummary =
		contextUsage?.current_message_id === history?.currentId ? contextUsage?.compaction_summary : '';
	$: state = { ...localState, summary: localState.summary || savedSummary || '' };
	$: running = manualCompacting || state.status === 'in_progress';
	$: failed = manualCompactionFailed || state.status === 'failed';
	$: label = running
		? $i18n.t('Compacting context')
		: failed
			? $i18n.t('Context compaction failed')
			: state.summary
				? $i18n.t('Context compacted')
				: $i18n.t('Context not compacted');
	$: if (!state.summary) showSummary = false;
	const count = (value: number) => Math.max(0, Math.round(value)).toLocaleString($i18n.language);
</script>

<div class="mx-1 rounded-xl border border-base-200/70 px-3 py-2 text-xs dark:border-base-800">
	<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
		<div
			role="status"
			class="flex min-w-0 flex-1 items-center gap-1.5 text-base-600 dark:text-base-300"
		>
			{#if running}<Spinner className="size-3.5 shrink-0" />{/if}
			<span>{label}</span>
		</div>
		{#if contextUsage}
			<span
				class="text-base-500"
				title={$i18n.t(
					'Estimated active context; excludes older messages replaced by the summary.'
				)}
			>
				≈ {count(contextUsage.estimated_tokens ?? contextUsage.tokens ?? 0)}
				{#if Number(contextUsage.threshold) > 0}/ {count(Number(contextUsage.threshold))}{/if}
				{$i18n.t('tokens')}
			</span>
		{/if}
		{#if state.summary}
			<button
				type="button"
				class="font-medium text-base-600 hover:text-base-900 dark:text-base-300 dark:hover:text-base-0"
				on:click={() => (showSummary = true)}
			>
				{$i18n.t('View compaction summary')}
			</button>
		{/if}
	</div>
	{#if failed && !running}
		<p class="mt-1 text-amber-700 dark:text-amber-400">
			{$i18n.t('Compaction failed. The previous context is still in use.')}
		</p>
	{:else if state.summary && !running}
		<p class="mt-1 text-base-500">
			{$i18n.t(
				'Earlier messages are summarized; recent context is retained. Original chat records remain available.'
			)}
		</p>
	{/if}
</div>

<Modal bind:show={showSummary} size="md" ariaLabel={$i18n.t('Compaction summary')}>
	<div class="p-3">
		<div class="mb-3 flex items-center justify-between gap-3">
			<h2 class="text-lg font-medium">{$i18n.t('Compaction summary')}</h2>
			<button
				type="button"
				class="rounded-full p-1 hover:bg-base-100 dark:hover:bg-base-800"
				aria-label={$i18n.t('Close')}
				on:click={() => (showSummary = false)}><XMark className="size-5" /></button
			>
		</div>
		<p class="mb-3 text-xs text-base-500">
			{$i18n.t(
				'Earlier messages are summarized; recent context is retained. Original chat records remain available.'
			)}
		</p>
		<pre
			class="max-h-[60vh] overflow-y-auto whitespace-pre-wrap break-words font-sans text-sm leading-6">{state.summary}</pre>
	</div>
</Modal>
