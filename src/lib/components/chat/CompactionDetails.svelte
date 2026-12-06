<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { isSavedChatId } from '$lib/utils/chatId';
	import {
		getCompactionHistory,
		type CompactionRecord,
		type ContextMessage
	} from '$lib/utils/contextUsage';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let show = true;
	export let chatId = '';
	export let currentId: string | null = null;
	export let messages: ContextMessage[] = [];
	export let params: Record<string, unknown> = {};
	let events: CompactionRecord[] = [];
	let prompt: { source: string; template: string } | null = null;
	let loading = false;
	let failed = false;
	let requestKey = '';
	let generation = 0;
	let showDetails = false;
	let selected: CompactionRecord | null = null;
	let selectedTab: 'summary' | 'prompt' = 'summary';
	let showCurrentPrompt = false;
	$: key = show
		? `${chatId}:${currentId}:${getCompactionHistory(messages)
				.map((event) => `${event.id}:${event.summary_chars}`)
				.join(',')}`
		: '';
	$: if (key !== requestKey) {
		requestKey = key;
		generation++;
		if (key) void load(generation);
	}

	async function load(run: number) {
		loading = true;
		failed = false;
		events = [];
		prompt = null;
		try {
			if (!isSavedChatId(chatId)) {
				events = getCompactionHistory(messages);
				prompt = {
					source:
						typeof params.compact_prompt_template === 'string' &&
						params.compact_prompt_template.trim()
							? 'chat'
							: 'unavailable',
					template: String(params.compact_prompt_template || '')
				};
				return;
			}
			const query = new URLSearchParams(currentId ? { current_id: currentId } : {});
			const response = await fetch(
				`${WEBUI_API_BASE_URL}/chats/${encodeURIComponent(chatId)}/compactions?${query}`,
				{
					headers: { Authorization: `Bearer ${localStorage.token}` }
				}
			);
			if (!response.ok) throw new Error('Compaction details unavailable');
			const details = await response.json();
			if (run !== generation) return;
			events = details.events;
			prompt = details.prompt;
		} catch {
			if (run === generation) failed = true;
		} finally {
			if (run === generation) loading = false;
		}
	}

	const timestamp = (value?: number) =>
		value
			? new Date(value > 1e12 ? value : value * 1000).toLocaleString($i18n.language)
			: $i18n.t('unknown');
</script>

<section
	class="mt-2 border-t border-base-100 pt-2 dark:border-base-800"
	aria-label={$i18n.t('Compaction details')}
>
	{#if loading}
		<div role="status" class="flex items-center gap-2 py-2 text-xs">
			<Spinner className="size-3" />{$i18n.t('Loading...')}
		</div>
	{:else if failed}
		<div role="alert" class="text-xs">
			{$i18n.t('Unable to load compaction details.')}
			<button type="button" class="underline" on:click={() => load(++generation)}
				>{$i18n.t('Retry')}</button
			>
		</div>
	{:else}
		<button
			type="button"
			class="mb-2 w-full rounded-lg bg-base-50 px-2 py-2 text-left font-medium hover:bg-base-100 dark:bg-base-900 dark:hover:bg-base-800"
			on:click={() => {
				showCurrentPrompt = true;
				selected = null;
				showDetails = true;
			}}
		>
			{$i18n.t('Current compaction prompt')} · {$i18n.t('View details')}
		</button>
		<div class="mb-1 flex items-center justify-between gap-2 font-medium">
			<span>{$i18n.t('Compaction history')}</span><span>{events.length}</span>
		</div>
		<p class="mb-2 text-[0.625rem] leading-4 text-base-500">
			{$i18n.t(
				'Saved records on this branch. Older records can be incomplete; message times are not exact compaction times.'
			)}
		</p>
		<ol
			class="max-h-72 space-y-1 overflow-y-auto overscroll-contain"
			aria-label={$i18n.t('Compaction history')}
		>
			{#each [...events].reverse() as event, index (event.id)}
				<li>
					<button
						type="button"
						class="w-full rounded-lg border border-base-100 px-2 py-2 text-left leading-5 hover:bg-base-50 dark:border-base-800 dark:hover:bg-base-900"
						on:click={() => {
							selected = event;
							selectedTab = 'summary';
							showCurrentPrompt = false;
							showDetails = true;
						}}
					>
						<span class="font-medium">#{events.length - index}</span> · {event.kind === 'tool_loop'
							? $i18n.t('During tool calls')
							: $i18n.t('Message checkpoint')}
						<span class="float-right text-base-500">{$i18n.t('View details')}</span>
						<span class="block text-[0.625rem] text-base-500"
							>{timestamp(event.timestamp)} · {$i18n.t('{{count}} summary characters', {
								count: event.summary_chars
							})}</span
						>
					</button>
				</li>
			{:else}
				<li class="py-2 text-base-500">{$i18n.t('No saved compaction records on this branch.')}</li>
			{/each}
		</ol>
	{/if}
</section>

<Modal bind:show={showDetails} size="xl" ariaLabel={$i18n.t('Compaction details')}>
	<div class="p-3 sm:p-5">
		<div class="mb-4 flex items-center justify-between gap-3">
			<h2 class="text-lg font-medium">
				{showCurrentPrompt ? $i18n.t('Current compaction prompt') : $i18n.t('Compaction details')}
			</h2>
			<button
				type="button"
				class="rounded-full p-1 hover:bg-base-100 dark:hover:bg-base-800"
				aria-label={$i18n.t('Close')}
				on:click={() => (showDetails = false)}><XMark className="size-5" /></button
			>
		</div>
		{#if showCurrentPrompt}
			<p class="mb-3 text-sm">
				{$i18n.t('Prompt source')}: {prompt?.source === 'chat'
					? $i18n.t('Chat Compaction Prompt')
					: prompt?.source === 'global'
						? $i18n.t('Global compaction prompt')
						: $i18n.t('Built-in compaction prompt')}
			</p>
			<p class="mb-3 text-xs text-base-500">
				{$i18n.t(
					'This is the current saved prompt for the next compaction. It does not replace historical prompt snapshots.'
				)}
			</p>
			<pre
				class="max-h-[65vh] overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{prompt?.template ||
					$i18n.t('No chat-specific prompt is configured.')}</pre>
		{:else if selected}
			<div class="mb-4 flex flex-wrap gap-x-5 gap-y-1 text-xs text-base-500">
				<span
					>{selected.timestamp_is_boundary
						? $i18n.t('Associated message time')
						: $i18n.t('Compaction completed at')}: {timestamp(selected.timestamp)}</span
				>
				<span>{$i18n.t('Model')}: {selected.compaction?.model || $i18n.t('Not recorded')}</span>
				{#if selected.compaction?.method === 'text_fallback'}<span
						>{$i18n.t('Local text fallback was used.')}</span
					>{/if}
			</div>
			<div class="mb-4 flex gap-2">
				<button
					type="button"
					class="rounded-lg px-3 py-2 text-sm"
					class:bg-base-100={selectedTab === 'summary'}
					class:dark:bg-base-800={selectedTab === 'summary'}
					on:click={() => (selectedTab = 'summary')}>{$i18n.t('Compaction summary')}</button
				>
				<button
					type="button"
					class="rounded-lg px-3 py-2 text-sm"
					class:bg-base-100={selectedTab === 'prompt'}
					class:dark:bg-base-800={selectedTab === 'prompt'}
					on:click={() => (selectedTab = 'prompt')}
					>{$i18n.t('Prompt used for this compaction')}</button
				>
			</div>
			{#if selectedTab === 'summary'}
				<pre
					class="max-h-[65vh] overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{selected.summary}</pre>
			{:else if selected.compaction?.prompt_template}
				<p class="mb-3 text-xs text-base-500">
					{$i18n.t(
						'Saved prompt template from this run. Conversation variables are not expanded here.'
					)}
				</p>
				<p class="mb-3 text-xs text-base-500">
					{$i18n.t('Prompt source')}: {selected.compaction.prompt_source === 'chat'
						? $i18n.t('Chat Compaction Prompt')
						: selected.compaction.prompt_source === 'global'
							? $i18n.t('Global compaction prompt')
							: $i18n.t('Built-in compaction prompt')}
				</p>
				<pre
					class="max-h-[60vh] overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{selected
						.compaction.prompt_template}</pre>
			{:else}
				<p class="rounded-xl bg-base-50 p-4 text-sm dark:bg-base-950">
					{$i18n.t(
						'This older compaction did not record its prompt. The current prompt cannot reconstruct it.'
					)}
				</p>
			{/if}
		{/if}
	</div>
</Modal>
