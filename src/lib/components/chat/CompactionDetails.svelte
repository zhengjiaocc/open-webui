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
		<details class="mb-2 rounded-lg bg-base-50 px-2 py-1.5 dark:bg-base-900">
			<summary class="cursor-pointer font-medium">{$i18n.t('Current compaction prompt')}</summary>
			<p class="mt-2 text-base-500">
				{$i18n.t('Prompt source')}: {prompt?.source === 'chat'
					? $i18n.t('Chat Compaction Prompt')
					: prompt?.source === 'global'
						? $i18n.t('Global compaction prompt')
						: prompt?.source === 'default'
							? $i18n.t('Built-in compaction prompt')
							: $i18n.t('unknown')}
			</p>
			<p class="mt-1 text-[0.625rem] leading-4 text-base-500">
				{$i18n.t(
					'This is the current saved prompt for the next compaction. Previous runs did not store prompt snapshots. Edit it in Chat Controls. Template variables receive the conversation automatically.'
				)}
			</p>
			<pre
				class="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-5">{prompt?.template ||
					$i18n.t('No chat-specific prompt is configured.')}</pre>
		</details>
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
					<details class="rounded-lg border border-base-100 px-2 py-1.5 dark:border-base-800">
						<summary class="cursor-pointer leading-5">
							<span class="font-medium">#{events.length - index}</span> · {event.kind ===
							'tool_loop'
								? $i18n.t('During tool calls')
								: $i18n.t('Message checkpoint')}
							<span class="block text-[0.625rem] text-base-500"
								>{timestamp(event.timestamp)} · {$i18n.t('{{count}} summary characters', {
									count: event.summary_chars
								})}</span
							>
						</summary>
						<pre
							class="mt-2 max-h-60 overflow-y-auto whitespace-pre-wrap break-words font-sans text-xs leading-5">{event.summary}</pre>
					</details>
				</li>
			{:else}
				<li class="py-2 text-base-500">{$i18n.t('No saved compaction records on this branch.')}</li>
			{/each}
		</ol>
	{/if}
</section>
