<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { isSavedChatId } from '$lib/utils/chatId';
	import { toast } from 'svelte-sonner';
	import { deleteChatCompactionSummary, updateChatCompactionSummary } from '$lib/apis/chats';
	import {
		getCompactionHistory,
		type CompactionRecord,
		type ContextMessage
	} from '$lib/utils/contextUsage';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Trash from '$lib/components/layout/Sidebar/icons/Trash.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let show = true;
	export let chatId = '';
	export let currentId: string | null = null;
	export let messages: ContextMessage[] = [];
	export let params: Record<string, unknown> = {};
	export let editable = false;
	let events: CompactionRecord[] = [];
	let prompt: { source: string; template: string } | null = null;
	let loading = false;
	let failed = false;
	let requestKey = '';
	let generation = 0;
	let showHistory = false;
	let showDetails = false;
	let selected: CompactionRecord | null = null;
	let selectedTab: 'summary' | 'prompt' = 'summary';
	let showCurrentPrompt = false;
	let editingSummary = false;
	let editedSummary = '';
	let savingSummary = false;
	let showDeleteConfirmDialog = false;
	let serverEditable: boolean | null = null;
	$: canManageSelected =
		(serverEditable ?? editable) &&
		isSavedChatId(chatId) &&
		(selected?.kind === 'checkpoint' || selected?.kind === 'tool_loop') &&
		!!selected.message_id &&
		!!selected.compaction?.id;
	$: deleteConfirmationMessage =
		selected?.kind === 'tool_loop'
			? $i18n.t(
					'This summary was saved during a tool-call response. Deleting it makes the next request use the previous summary checkpoint; if there is none, it will include the original conversation history.'
				)
			: $i18n.t(
					'Deleting this checkpoint makes the next request use the previous summary. If there is no previous summary, it will include the original conversation history.'
				);
	$: latestEvent = events.length ? events[events.length - 1] : null;
	$: selectedNumber = selected ? events.findIndex((event) => event.id === selected?.id) + 1 : null;
	$: if (!showDetails) {
		editingSummary = false;
		showDeleteConfirmDialog = false;
	}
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
		serverEditable = null;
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
			events = details.events.map((event: CompactionRecord) => ({
				...event,
				compacted_start_id: event.compacted_start_id ?? event.compaction?.compacted_start_id,
				compacted_end_id: event.compacted_end_id ?? event.compaction?.compacted_end_id,
				compacted_message_count:
					event.compacted_message_count ?? event.compaction?.compacted_message_count,
				checkpoint_message_id:
					event.checkpoint_message_id ?? event.compaction?.checkpoint_message_id
			}));
			prompt = details.prompt;
			serverEditable = typeof details.can_edit === 'boolean' ? details.can_edit : null;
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

	const messagePreview = (messageId?: string) => {
		if (!messageId) return '';
		const message = messages.find((entry) => entry.id === messageId);
		if (!message) return messageId;
		const text = Array.isArray(message.content)
			? message.content
					.map((part: any) => (typeof part === 'string' ? part : (part?.text ?? '')))
					.join(' ')
			: typeof message.content === 'string'
				? message.content
				: '';
		const content = text.replace(/\s+/g, ' ').trim();
		return `${message.role === 'assistant' ? $i18n.t('Assistant') : $i18n.t('You')}: ${content.slice(0, 100)}${content.length > 100 ? '…' : ''}`;
	};

	const refreshEvents = async () => {
		generation++;
		await load(generation);
	};

	const openRecord = (event: CompactionRecord) => {
		showHistory = false;
		selected = event;
		selectedTab = 'summary';
		showCurrentPrompt = false;
		showDetails = true;
		if (
			(serverEditable ?? editable) &&
			isSavedChatId(chatId) &&
			(event.kind === 'checkpoint' || event.kind === 'tool_loop') &&
			event.message_id &&
			event.compaction?.id
		) {
			editedSummary = event.summary;
			editingSummary = true;
		}
	};

	const saveSelectedSummary = async () => {
		if (
			(selected?.kind !== 'checkpoint' && selected?.kind !== 'tool_loop') ||
			!selected.message_id ||
			!selected.compaction?.id ||
			!editedSummary.trim() ||
			savingSummary
		)
			return;
		savingSummary = true;
		try {
			await updateChatCompactionSummary(
				localStorage.token,
				chatId,
				selected.message_id,
				editedSummary.trim(),
				selected.compaction.id
			);
			selected = {
				...selected,
				summary: editedSummary.trim(),
				summary_chars: editedSummary.trim().length
			};
			editingSummary = false;
			await refreshEvents();
			toast.success($i18n.t('Compaction summary saved'));
		} catch (error) {
			toast.error(String(error));
		} finally {
			savingSummary = false;
		}
	};

	const deleteSelectedSummary = async () => {
		if (
			(selected?.kind !== 'checkpoint' && selected?.kind !== 'tool_loop') ||
			!selected.message_id ||
			!selected.compaction?.id ||
			savingSummary
		)
			return;
		savingSummary = true;
		try {
			await deleteChatCompactionSummary(
				localStorage.token,
				chatId,
				selected.message_id,
				selected.compaction.id
			);
			showDeleteConfirmDialog = false;
			showDetails = false;
			selected = null;
			await refreshEvents();
			toast.success($i18n.t('Compaction summary deleted'));
		} catch (error) {
			toast.error(String(error));
		} finally {
			savingSummary = false;
		}
	};

	const confirmDeleteSelectedSummary = async () => {
		await deleteSelectedSummary();
		if (!savingSummary && selected) showDeleteConfirmDialog = false;
	};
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
		{#if latestEvent}
			<button
				type="button"
				class="w-full rounded-lg border border-base-100 px-2 py-2 text-left text-xs font-medium text-base-600 hover:bg-base-50 dark:border-base-800 dark:text-base-400 dark:hover:bg-base-900"
				on:click={() => (showHistory = true)}>{$i18n.t('All summaries')} ({events.length})</button
			>
		{:else}
			<div class="flex items-center justify-between gap-2 text-xs text-base-500">
				<span>{$i18n.t('No saved compaction records on this branch.')}</span>
				<button
					type="button"
					class="rounded-md px-2 py-1 font-medium text-base-700 hover:bg-base-100 dark:text-base-200 dark:hover:bg-base-800"
					on:click={() => (showHistory = true)}>{$i18n.t('All summaries')} (0)</button
				>
			</div>
		{/if}
	{/if}
</section>

<Modal bind:show={showHistory} size="lg" ariaLabel={$i18n.t('Compaction history')}>
	<div class="flex max-h-[85dvh] min-h-0 flex-col overflow-hidden">
		<div
			class="flex shrink-0 items-center justify-between gap-3 border-b border-base-100 p-4 dark:border-base-800"
		>
			<div>
				<h2 class="text-lg font-medium">{$i18n.t('All summaries')} ({events.length})</h2>
				<p class="mt-1 text-xs text-base-500">
					{$i18n.t(
						'Saved records on this branch. Older records can be incomplete; message times are not exact compaction times.'
					)}
				</p>
			</div>
			<button
				type="button"
				class="rounded-full p-1 hover:bg-base-100 dark:hover:bg-base-800"
				aria-label={$i18n.t('Close')}
				on:click={() => (showHistory = false)}><XMark className="size-5" /></button
			>
		</div>
		<ol
			class="min-h-0 space-y-1 overflow-y-auto overscroll-contain p-3"
			aria-label={$i18n.t('Compaction history')}
		>
			{#each [...events].reverse() as event, index (event.id)}
				<li class="rounded-lg border border-base-100 dark:border-base-800">
					<div class="flex items-start gap-2 p-2">
						<button
							type="button"
							class="min-w-0 flex-1 text-left leading-5 hover:text-base-900 dark:hover:text-base-100"
							on:click={() => openRecord(event)}
						>
							<span class="font-medium">#{events.length - index}</span> · {event.kind ===
							'tool_loop'
								? $i18n.t('During tool calls')
								: $i18n.t('Message checkpoint')}
							<span class="mt-1 block truncate text-[0.625rem] text-base-500">
								{$i18n.t('Compacted range')}: {#if event.compacted_start_id || event.compacted_end_id}{messagePreview(
										event.compacted_start_id || event.compacted_end_id
									)} → {messagePreview(
										event.compacted_end_id || event.compacted_start_id
									)}{:else}{$i18n.t('Not recorded')}{/if}
							</span>
							<span class="mt-1 flex flex-wrap gap-x-3 text-[0.625rem] text-base-500">
								<span>{timestamp(event.timestamp)}</span>
								<span
									>{$i18n.t('Messages')}: {event.compacted_message_count ||
										$i18n.t('Not recorded')}</span
								>
								<span
									>{$i18n.t('{{count}} summary characters', { count: event.summary_chars })}</span
								>
							</span>
						</button>
					</div>
				</li>
			{:else}
				<li class="py-2 text-base-500">{$i18n.t('No saved compaction records on this branch.')}</li>
			{/each}
		</ol>
	</div>
</Modal>

<Modal
	bind:show={showDetails}
	size="2xl"
	containerClassName="overflow-hidden p-0"
	ariaLabel={$i18n.t('Compaction details')}
>
	<div class="flex h-[min(82dvh,56rem)] min-h-0 flex-col overflow-hidden">
		<div
			class="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-base-100 p-3 dark:border-base-800 sm:p-5"
		>
			<div class="min-w-0 flex-1">
				<h2 class="text-lg font-medium">
					{#if showCurrentPrompt}
						{$i18n.t('Current compaction prompt')}
					{:else if selected}
						#{selectedNumber} · {selected.kind === 'tool_loop'
							? $i18n.t('During tool calls')
							: $i18n.t('Message checkpoint')}
					{:else}
						{$i18n.t('Compaction details')}
					{/if}
				</h2>
				{#if selected}
					<div
						class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[0.625rem] leading-4 text-base-500"
					>
						<span>{timestamp(selected.timestamp)}</span>
						<span
							>{$i18n.t('Messages')}: {selected.compacted_message_count ||
								$i18n.t('Not recorded')}</span
						>
						<span>{$i18n.t('{{count}} summary characters', { count: selected.summary_chars })}</span
						>
						<span>{$i18n.t('Model')}: {selected.compaction?.model || $i18n.t('Not recorded')}</span>
					</div>
				{/if}
			</div>
			<div class="flex shrink-0 items-center gap-2">
				{#if !showCurrentPrompt && canManageSelected}
					{#if editingSummary && selectedTab === 'summary'}
						<button
							type="button"
							class="rounded-lg bg-black px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-black"
							disabled={savingSummary || !editedSummary.trim()}
							on:click={saveSelectedSummary}
							>{savingSummary ? $i18n.t('Saving...') : $i18n.t('Save')}</button
						>
					{/if}
					<button
						type="button"
						class="flex items-center gap-1.5 rounded-lg border border-red-200 px-3 py-2 text-sm text-red-600 hover:bg-red-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950/30"
						aria-label={$i18n.t('Delete')}
						on:click={() => (showDeleteConfirmDialog = true)}><Trash />{$i18n.t('Delete')}</button
					>
				{/if}
				<button
					type="button"
					class="rounded-full p-1 hover:bg-base-100 dark:hover:bg-base-800"
					aria-label={$i18n.t('Close')}
					disabled={savingSummary}
					on:click={() => (showDetails = false)}><XMark className="size-5" /></button
				>
			</div>
		</div>
		<div
			class="flex min-h-0 flex-1 flex-col overflow-hidden p-3 sm:p-5"
			data-testid="compaction-detail-body"
		>
			{#if showCurrentPrompt}
				<div class="min-h-0 flex-1 overflow-y-auto overscroll-contain">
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
						class="whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{prompt?.template ||
							$i18n.t('No chat-specific prompt is configured.')}</pre>
				</div>
			{:else if selected}
				<div class="flex min-h-0 flex-1 flex-col">
					<div class="mb-4 flex shrink-0 gap-2">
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
					<div class="min-h-0 flex-1 overflow-hidden">
						{#if selectedTab === 'summary'}
							{#if editingSummary}
								<textarea
									bind:value={editedSummary}
									class="block h-full min-h-0 w-full resize-none overflow-y-auto overscroll-contain rounded-xl border border-base-200 bg-base-50 p-4 text-sm leading-6 dark:border-base-800 dark:bg-base-950"
									aria-label={$i18n.t('Compaction summary')}
								></textarea>
							{:else}
								<pre
									class="h-full min-h-0 overflow-y-auto overscroll-contain whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{selected.summary}</pre>
							{/if}
						{:else if selected.compaction?.prompt_template}
							<pre
								class="h-full min-h-0 overflow-y-auto overscroll-contain whitespace-pre-wrap break-words rounded-xl bg-base-50 p-4 font-sans text-sm leading-6 dark:bg-base-950">{selected
									.compaction.prompt_template}</pre>
						{:else}
							<p class="rounded-xl bg-base-50 p-4 text-sm dark:bg-base-950">
								{$i18n.t(
									'This older compaction did not record its prompt. The current prompt cannot reconstruct it.'
								)}
							</p>
						{/if}
					</div>
				</div>
			{/if}
		</div>
	</div>
</Modal>

<ConfirmDialog
	bind:show={showDeleteConfirmDialog}
	title={$i18n.t('Delete compaction summary?')}
	message={deleteConfirmationMessage}
	confirmLabel={$i18n.t('Delete')}
	on:confirm={confirmDeleteSelectedSummary}
/>
