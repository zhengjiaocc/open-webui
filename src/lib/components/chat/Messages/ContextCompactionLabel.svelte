<script lang="ts">
	import { getContext } from 'svelte';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { toast } from 'svelte-sonner';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import { deleteChatCompactionSummary, updateChatCompactionSummary } from '$lib/apis/chats';

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');

	export let summary = '';
	export let status: 'in_progress' | 'failed' | undefined = undefined;
	export let compactPreview = false;
	export let chatId = '';
	export let checkpointMessageId = '';
	export let compactionId = '';
	export let editable = false;
	export let onSave: (summary: string) => Promise<void> = async () => {};
	export let onDelete: (
		summary: string | null,
		compactionId: string
	) => Promise<void> = async () => {};

	let editing = false;
	let editedSummary = '';
	let saving = false;
	let showDeleteConfirm = false;
	let deleteError = '';

	const saveSummary = async () => {
		const value = editedSummary.trim();
		if (!value || saving) return;
		saving = true;
		try {
			await updateChatCompactionSummary(
				localStorage.token,
				chatId,
				checkpointMessageId,
				value,
				compactionId
			);
			await onSave(value);
			summary = value;
			editing = false;
			toast.success($i18n.t('Compaction summary saved'));
		} catch (error) {
			console.error(error);
			toast.error($i18n.t('Failed to save compaction summary'));
		} finally {
			saving = false;
		}
	};

	const deleteSummary = async () => {
		if (saving) return;
		saving = true;
		deleteError = '';
		try {
			const result = await deleteChatCompactionSummary(
				localStorage.token,
				chatId,
				checkpointMessageId,
				compactionId
			);
			const restoredSummary = result?.context_summary ?? null;
			await onDelete(restoredSummary, compactionId);
			summary = restoredSummary ?? '';
			showDeleteConfirm = false;
			toast.success($i18n.t('Compaction summary deleted'));
		} catch (error) {
			console.error(error);
			showDeleteConfirm = false;
			toast.error(String(error));
		} finally {
			saving = false;
		}
	};

	$: rowClass = `flex w-full min-w-0 items-center gap-1.5 pt-0.5 pb-0.5 ${
		compactPreview ? 'text-xs' : 'text-[0.90625rem]'
	} text-base-400 dark:text-base-500`;
</script>

{#if status}
	<div role="status" class={rowClass}>
		{#if status === 'in_progress'}
			<Spinner className="size-4 shrink-0" />
			<span class="shimmer">{$i18n.t('Compacting context')}</span>
		{:else}
			<span>{$i18n.t('Context compaction failed')}</span>
		{/if}
	</div>
{:else if summary.trim()}
	<!-- Keep expanding the summary from selecting a different model's response. -->
	<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
	<div on:click|stopPropagation>
		<Collapsible
			title={$i18n.t('Context compacted')}
			chevronClassName="hidden"
			buttonClassName="{rowClass} cursor-pointer outline-offset-4 transition-colors hover:text-base-500 focus-visible:outline-2 focus-visible:outline-base-400 dark:hover:text-base-400"
		>
			<div
				slot="content"
				role="region"
				aria-label={$i18n.t('Compaction summary')}
				class="my-1.5 max-h-80 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-5 text-base-600 dark:text-base-300"
			>
				{#if editing}
					<textarea
						bind:value={editedSummary}
						aria-label={$i18n.t('Compaction summary')}
						class="min-h-48 w-full resize-y rounded-lg border border-base-200 bg-base-50 p-3 text-xs leading-5 text-base-700 outline-none focus:border-base-400 dark:border-base-800 dark:bg-base-950 dark:text-base-200"
					></textarea>
					<div class="mt-2 flex justify-end gap-2">
						<button
							class="rounded-lg px-3 py-1.5 text-xs text-base-500 hover:bg-base-100 dark:hover:bg-base-800"
							disabled={saving}
							on:click={() => (editing = false)}>{$i18n.t('Cancel')}</button
						>
						<button
							class="rounded-lg bg-black px-3 py-1.5 text-xs text-white hover:bg-gray-800 disabled:opacity-50 dark:bg-white dark:text-black"
							disabled={saving || !editedSummary.trim()}
							on:click={saveSummary}>{saving ? $i18n.t('Saving...') : $i18n.t('Save')}</button
						>
					</div>
				{:else}
					<div class="whitespace-pre-wrap break-words">{summary}</div>
					{#if editable && chatId && checkpointMessageId}
						<div class="mt-2 flex justify-end">
							<div class="flex gap-2">
								<button
									class="rounded-lg px-2 py-1 text-xs text-base-400 hover:bg-base-100 hover:text-base-600 dark:hover:bg-base-800 dark:hover:text-base-300"
									on:click={() => {
										editedSummary = summary;
										editing = true;
									}}>{$i18n.t('Edit')}</button
								>
								<button
									class="rounded-lg px-2 py-1 text-xs text-red-500 hover:bg-red-50 dark:hover:bg-red-950/30"
									on:click={() => {
										deleteError = '';
										showDeleteConfirm = true;
									}}>{$i18n.t('Delete')}</button
								>
							</div>
						</div>
					{/if}
				{/if}
			</div>
		</Collapsible>
	</div>
	<DeleteConfirmDialog
		bind:show={showDeleteConfirm}
		title={$i18n.t('Delete compaction summary?')}
		message={$i18n.t(
			'Deleting this summary restores the previous checkpoint, or sends the original history again if there is no earlier summary.'
		)}
		confirmLabel={$i18n.t('Delete')}
		onConfirm={deleteSummary}
	/>
{:else}
	<div class={rowClass}>
		<span>{$i18n.t('Context compacted')}</span>
	</div>
{/if}
