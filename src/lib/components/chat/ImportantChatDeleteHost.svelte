<script lang="ts">
	import { onDestroy } from 'svelte';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import {
		chatDeleteConfirmation,
		finishChatDeleteConfirmation
	} from '$lib/stores/chatDeleteConfirmation';

	$: show = $chatDeleteConfirmation !== null;
	onDestroy(() => finishChatDeleteConfirmation(null));
</script>

<ConfirmDialog
	bind:show
	title="删除重要聊天？"
	message={`此操作不可撤销。请输入 **${$chatDeleteConfirmation?.phrase ?? '删除重要聊天'}** 确认。`}
	input
	inputPlaceholder={`输入：${$chatDeleteConfirmation?.phrase ?? '删除重要聊天'}`}
	requiredInput={$chatDeleteConfirmation?.phrase ?? '删除重要聊天'}
	confirmLabel="确认删除"
	primaryAction="cancel"
	on:confirm={(event) => finishChatDeleteConfirmation(event.detail)}
	on:cancel={() => finishChatDeleteConfirmation(null)}
>
	<svelte:fragment slot="description">
		<div class="mt-2 max-h-32 overflow-y-auto text-sm text-base-500">
			{#each $chatDeleteConfirmation?.chats ?? [] as chat}
				<p class="truncate">★ {chat.title}</p>
			{/each}
		</div>
	</svelte:fragment>
</ConfirmDialog>
