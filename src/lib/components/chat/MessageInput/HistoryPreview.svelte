<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import {
		previewOutgoingHistory,
		getRequestHistorySnapshot,
		type ContextHistory,
		type HistoryPreviewUsage
	} from '$lib/utils/contextUsage';
	const i18n = getContext<Writable<I18n>>('i18n');
	export let history: ContextHistory = { currentId: null, messages: {} };
	export let usage: HistoryPreviewUsage | null = null;
	export let draft = '';
	export let compactionEnabled = false;
	$: preview = previewOutgoingHistory(history, usage, draft, compactionEnabled);
	$: snapshot = getRequestHistorySnapshot(history);
	$: description = [
		$i18n.t(
			'The estimate counts historical user and assistant messages only; the current input is not included. One question and one reply count as two messages.'
		),
		$i18n.t('System prompts, compaction summaries and tool items are counted separately.'),
		preview.hasSummary
			? $i18n.t('Includes a compaction summary in addition to these messages.')
			: '',
		preview.predicted ? $i18n.t('This estimate includes the expected automatic compaction.') : '',
		preview.partial
			? $i18n.t('Only loaded history is counted; the actual request may include more messages.')
			: '',
		preview.willCompact && !preview.predicted
			? $i18n.t('Automatic compaction is expected; the final number may be smaller.')
			: '',
		snapshot
			? $i18n.t(
					'Last prepared request: {{messages}} historical messages, {{current}} current input, {{total}} API items; {{turns}} historical turns. Request {{request}}.',
					{
						messages: snapshot.history_messages,
						current: snapshot.current_messages,
						total: snapshot.api_messages,
						turns: snapshot.history_turns,
						request: snapshot.request_index
					}
				)
			: '',
		snapshot?.has_summary ? $i18n.t('The last request included a compaction summary.') : '',
		snapshot?.compacted ? $i18n.t('Compaction occurred during the last reply.') : '',
		snapshot?.api_format === 'responses'
			? $i18n.t('Responses API input items exclude separate instructions.')
			: ''
	]
		.filter(Boolean)
		.join('\n');
</script>

<Tooltip content={description} className="flex min-w-0 max-w-full" tippyOptions={{ maxWidth: 360 }}>
	<span
		data-testid="history-preview"
		class="min-w-0 truncate whitespace-nowrap text-[0.6875rem] leading-5 text-base-400 dark:text-base-500 cursor-default"
		aria-label={$i18n.t('Outgoing conversation history')}
	>
		{$i18n.t('Estimated history: {{messages}} messages', { messages: preview.messageCount })}
	</span>
</Tooltip>
