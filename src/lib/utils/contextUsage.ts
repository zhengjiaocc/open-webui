import { getUsageTokenCount } from '$lib/utils';

export type ContextBreakdown = { system: number; tools: number; summary: number };

export type ContextMessage = {
	contextSummaryReplyId?: string | null;
	contextBreakdown?: ContextBreakdown;
	error?: unknown;
	id?: string;
	role?: string;
	done?: boolean;
	timestamp?: number;
	contextSummary?: string | null;
	context_summary?: string | null;
	content?: unknown;
	output?: unknown[];
	tool_calls?: unknown;
	files?: unknown[];
	usage?: Record<string, unknown>;
	info?: { usage?: Record<string, unknown> };
	meta?: {
		request_context?: RequestHistorySnapshot;
		contextCompactions?: { summary: string; compaction?: CompactionSnapshot }[];
		[key: string]: unknown;
	};
};

export type RequestHistorySnapshot = {
	history_turns: number;
	history_messages: number;
	current_messages: number;
	api_messages: number;
	api_format: string;
	roles: Record<string, number>;
	has_summary: boolean;
	compacted: boolean;
	request_index: number;
	prepared_at: number;
};

export const getRequestHistorySnapshot = (
	history: ContextHistory
): RequestHistorySnapshot | null => {
	const message = history.currentId ? history.messages[history.currentId] : undefined;
	return message?.role === 'assistant' ? (message.meta?.request_context ?? null) : null;
};

export type ContextHistory = {
	currentId: string | null;
	messages: Record<string, ContextMessage & { parentId?: string | null }>;
};

export const resolveCompactionThreshold = (
	chatThreshold: unknown,
	modelThreshold: unknown,
	globalThreshold: unknown,
	tokenCap: unknown
): number | null => {
	const positive = (value: unknown) => {
		const parsed = Number(value);
		return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : null;
	};
	const threshold =
		positive(chatThreshold) ?? positive(modelThreshold) ?? positive(globalThreshold);
	const cap = positive(tokenCap);
	return threshold === null ? null : cap === null ? threshold : Math.min(threshold, cap);
};

type CompactionItem = {
	type?: string;
	status?: string;
	summary?: string;
	call_id?: string;
	checkpoint_message_id?: string;
	compaction?: CompactionSnapshot;
	[key: string]: unknown;
};

const summaryOf = (message: ContextMessage) => {
	const value = message.contextSummary || message.context_summary;
	return typeof value === 'string' && value.trim() ? value : '';
};

export type CompactionSnapshot = {
	id: string;
	prompt_template: string;
	prompt_source: string;
	model: string;
	started_at: number;
	completed_at?: number;
	method?: string;
	compacted_start_id?: string;
	compacted_end_id?: string;
	compacted_message_count?: number;
	checkpoint_message_id?: string;
};

export type CompactionRecord = {
	id: string;
	message_id?: string;
	kind: string;
	summary: string;
	summary_chars: number;
	timestamp?: number;
	timestamp_is_boundary?: boolean;
	compaction?: CompactionSnapshot | null;
	compacted_start_id?: string;
	compacted_end_id?: string;
	compacted_message_count?: number;
	checkpoint_message_id?: string;
};

export const getCompactionHistory = (messages: ContextMessage[]): CompactionRecord[] => {
	const checkpoints = new Set(messages.map(summaryOf).filter(Boolean));
	const seen = new Set<string>();
	return messages.flatMap((message) => {
		const records: CompactionRecord[] = [];
		const summary = summaryOf(message);
		const saved = message.meta?.contextCompactions?.length
			? message.meta.contextCompactions
			: summary
				? [{ summary, compaction: undefined }]
				: [];
		for (const [index, record] of saved.entries()) {
			const snapshot = record.compaction;
			const id = snapshot?.id ?? `checkpoint:${message.id}:${index}`;
			seen.add(id);
			checkpoints.add(record.summary);
			records.push({
				id,
				message_id: snapshot?.checkpoint_message_id ?? message.id,
				kind: 'checkpoint',
				summary: record.summary,
				summary_chars: record.summary.length,
				timestamp: snapshot?.completed_at ?? message.timestamp,
				timestamp_is_boundary: !snapshot?.completed_at,
				compaction: snapshot,
				compacted_start_id: snapshot?.compacted_start_id,
				compacted_end_id: snapshot?.compacted_end_id,
				compacted_message_count: snapshot?.compacted_message_count
			});
		}
		for (const [index, item] of ((message.output ?? []) as CompactionItem[]).entries()) {
			if (
				item.type !== 'open_webui:context_compaction' ||
				!item.summary ||
				['in_progress', 'failed'].includes(item.status ?? '')
			)
				continue;
			if (
				(item.compaction?.id && seen.has(item.compaction.id)) ||
				(!item.call_id && checkpoints.has(item.summary))
			)
				continue;
			const id = String(item.compaction?.id ?? item.id ?? `output:${message.id}:${index}`);
			seen.add(id);
			records.push({
				id,
				message_id: item.compaction?.checkpoint_message_id ?? message.id,
				kind: item.call_id ? 'tool_loop' : 'automatic',
				summary: item.summary,
				summary_chars: item.summary.length,
				timestamp: item.compaction?.completed_at ?? message.timestamp,
				timestamp_is_boundary: !item.compaction?.completed_at,
				compaction: item.compaction,
				compacted_start_id: item.compaction?.compacted_start_id,
				compacted_end_id: item.compaction?.compacted_end_id,
				compacted_message_count: item.compaction?.compacted_message_count
			});
		}
		return records;
	});
};

// Match the server's checkpoint boundary, including compaction within a tool loop.
// Always return copies when trimming output; the visible transcript stays intact.
export const getActiveContext = (
	messages: ContextMessage[]
): {
	messages: ContextMessage[];
	summary: string;
	checkpointId?: string;
} => {
	for (let index = messages.length - 1; index >= 0; index--) {
		const message = messages[index];
		const summary = summaryOf(message);
		if (summary) {
			const trimmed = message.output?.length
				? {
						...message,
						output: getActiveContext([{ ...message, contextSummary: '', context_summary: '' }])
							.messages[0].output
					}
				: message;
			return {
				messages: [trimmed, ...messages.slice(index + 1)],
				summary,
				checkpointId: message.id
			};
		}
		const marker = [...((message.output ?? []) as CompactionItem[])]
			.reverse()
			.find(
				(item) => item?.type === 'open_webui:context_compaction' && item.call_id && item.summary
			);
		if (!marker) continue;
		for (let cut = index; cut >= 0; cut--) {
			const output = (messages[cut].output ?? []) as CompactionItem[];
			let start = output.findIndex(
				(item) => item.type === 'function_call' && item.call_id === marker.call_id
			);
			if (start < 0) {
				if (cut < index && summaryOf(messages[cut])) break;
				continue;
			}
			while (start > 0 && output[start - 1].type !== 'function_call_output') start--;
			return {
				messages: [
					...messages.slice(Math.max(0, cut - 1), cut),
					{
						...messages[cut],
						output: output
							.slice(start)
							.filter((item) => item.type !== 'open_webui:context_compaction')
					},
					...messages.slice(cut + 1)
				],
				summary: marker.summary!,
				checkpointId: message.id
			};
		}
	}
	return { messages, summary: '' };
};

export const getCompactionState = (messages: ContextMessage[]) => {
	const active = getActiveContext(messages);
	let latest: CompactionItem | undefined;
	let pending = false;
	for (let index = messages.length - 1; index >= 0; index--) {
		const message = messages[index];
		latest = [...((message.output ?? []) as CompactionItem[])]
			.reverse()
			.find((item) => item?.type === 'open_webui:context_compaction');
		if (latest) {
			pending = latest.status === 'in_progress' && message.done !== true;
			break;
		}
		// A newer whole-message checkpoint supersedes an older failure or tool-loop marker.
		if (summaryOf(message)) break;
	}
	const summary =
		typeof latest?.summary === 'string' && latest.status === 'completed'
			? latest.summary
			: active.summary;
	return {
		status: pending
			? 'in_progress'
			: latest?.status === 'failed'
				? 'failed'
				: summary
					? 'completed'
					: 'idle',
		summary,
		checkpointId: active.checkpointId,
		retainedMessages: active.messages.length
	};
};

export const estimateContextTokens = (
	messages: ContextMessage[],
	system: string,
	usageTokenCount: (usage?: Record<string, unknown>) => number
) => {
	const active = getActiveContext(messages);
	const completedAt = Math.max(
		0,
		...getCompactionHistory(messages).map((record) => record.compaction?.completed_at ?? 0)
	);
	for (let index = active.messages.length - 1; index >= 0; index--) {
		const message = active.messages[index];
		// A summary saved on this reply was created AFTER its provider usage report.
		// Its old usage must not make a successful manual compaction look uncompressed.
		if (summaryOf(message)) break;
		const preparedAt = message.meta?.request_context?.prepared_at;
		if (completedAt && (!preparedAt || preparedAt <= completedAt)) continue;
		const tokens = usageTokenCount(message.usage ?? message.info?.usage);
		if (tokens)
			return (
				tokens +
				estimateUsageGrowth(message) +
				estimateMessagesTokens(active.messages.slice(index + 1))
			);
	}
	return (
		estimateTokens(system) +
		estimateTokens(active.summary) +
		estimateMessagesTokens(active.messages)
	);
};

type CheckpointItem = { type?: string; status?: string; call_id?: string; summary?: string };

export const estimateTokens = (value: unknown): number => {
	if (value === null || value === undefined || value === '') return 0;
	if (typeof value !== 'string') {
		try {
			value = JSON.stringify(value);
		} catch {
			value = String(value);
		}
	}
	return Math.max(1, Math.floor(String(value).length / 4));
};

// Not counted: our own bookkeeping, plus reasoning ciphertext whose length says nothing about its tokens.
const OUTPUT_METADATA_KEYS = new Set([
	'encrypted_content',
	'id',
	'original_arguments',
	'display_labels',
	'tool_id',
	'tool_type',
	'started_at',
	'ended_at',
	'duration'
]);

const estimateOutputTokens = (output: unknown[]): number =>
	estimateTokens(
		output.map((item) =>
			item && typeof item === 'object'
				? Object.fromEntries(Object.entries(item).filter(([key]) => !OUTPUT_METADATA_KEYS.has(key)))
				: item
		)
	);

export const estimateMessagesTokens = (messages: ContextMessage[]): number =>
	messages.reduce((total, message) => {
		// Structured output already includes the assistant text and tool calls.
		let next = total + 4;
		const output = (message.output ?? []).filter(
			(item) => (item as CompactionItem)?.type !== 'open_webui:context_compaction'
		);
		next += message.output?.length
			? estimateTokens(output.length ? output : null)
			: estimateTokens(message.content) + estimateTokens(message.tool_calls);
		if (message.files?.length) {
			next += estimateTokens(
				JSON.stringify(message.files).replace(/data:[\w/+.;=%-]*;base64,[A-Za-z0-9+/=]*/g, '')
			);
		}
		return next;
	}, 0);

export type HistoryPreviewUsage = {
	current_message_id?: string;
	context_turns?: number;
	context_messages?: number;
	context_first_message_id?: string;
	compaction_summary?: string;
	estimated_tokens?: number;
	tokens?: number;
	threshold?: number | null;
	retention_percentage?: number;
};

export const previewOutgoingHistory = (
	history: ContextHistory,
	usage: HistoryPreviewUsage | null,
	draft: string,
	compactionEnabled: boolean
) => {
	const branch: ContextMessage[] = [];
	const visited = new Set<string>();
	let id = history.currentId;
	while (id && !visited.has(id)) {
		const message = history.messages[id];
		if (!message) break;
		visited.add(id);
		branch.push(message);
		id = message.parentId ?? null;
	}
	branch.reverse();
	const serverMatches = Boolean(
		history.currentId && usage?.current_message_id === history.currentId
	);
	const active = compactionEnabled ? getActiveContext(branch) : { messages: branch, summary: '' };
	let messages = active.messages;
	let hasSummary = Boolean(active.summary);
	if (compactionEnabled && serverMatches) hasSummary ||= Boolean(usage?.compaction_summary);
	let complete = !id || Boolean(active.checkpointId);
	if (compactionEnabled && serverMatches && usage?.context_first_message_id) {
		const boundary = branch.findIndex((message) => message.id === usage.context_first_message_id);
		if (boundary >= 0 && !active.summary) {
			messages = branch.slice(boundary);
			complete = true;
		}
		hasSummary ||= Boolean(usage.compaction_summary);
	}
	let turns = messages.filter((message) => message.role === 'user').length;
	const countMessages = (items: ContextMessage[]) =>
		items.filter((message) => message.role === 'user' || message.role === 'assistant').length;
	let messageCount = countMessages(messages);
	if (!complete && compactionEnabled && serverMatches && usage?.context_turns !== undefined) {
		turns = usage.context_turns;
		messageCount = usage.context_messages ?? messageCount;
	}
	const threshold = Number(usage?.threshold);
	const tokens = Number(usage?.estimated_tokens ?? usage?.tokens);
	const willCompact =
		compactionEnabled &&
		threshold > 0 &&
		Number.isFinite(tokens) &&
		tokens + estimateMessagesTokens([{ role: 'user', content: draft }]) > threshold;
	let predicted = false;
	if (willCompact && complete) {
		// Mirror the server's whole-turn boundary with the draft appended. The draft
		// participates in the split but is never counted as historical conversation.
		const candidates = [...messages, { role: 'user', content: draft }];
		const retention = Math.min(50, Math.max(10, usage?.retention_percentage ?? 40));
		const keep = Math.max(2, Math.floor((candidates.length * retention) / 100));
		const boundaries = candidates
			.flatMap((message, index) => (message.role === 'user' ? [index] : []))
			.slice(1);
		const target = Math.max(1, candidates.length - keep, boundaries[0] ?? 0);
		const boundary = boundaries.filter((index) => index <= target).at(-1) ?? 0;
		if (boundary > 0) {
			turns = messages.slice(boundary).filter((message) => message.role === 'user').length;
			messageCount = countMessages(messages.slice(boundary));
			hasSummary = true;
			predicted = true;
		}
	}
	return {
		turns,
		messageCount,
		hasSummary,
		willCompact,
		predicted,
		partial:
			!complete && !(compactionEnabled && serverMatches && usage?.context_turns !== undefined)
	};
};

// A turn is one user message and its assistant replies/tools. Ignore unfinished
// turns and partial turns at a compaction boundary when learning the recent pace.
export const estimateCompactionTurns = (
	messages: ContextMessage[],
	tokens: number,
	threshold: number
) => {
	if (!Number.isFinite(tokens) || tokens < 0 || !Number.isFinite(threshold) || threshold <= 0)
		return null;
	const turns: ContextMessage[][] = [];
	for (const message of messages) {
		if (message.role === 'user') turns.push([message]);
		else if (turns.length) turns[turns.length - 1].push(message);
	}
	const completed = turns.filter(
		(turn) =>
			turn.some(
				(message) =>
					message.role === 'assistant' &&
					message.done !== false &&
					(Boolean(message.content) || Boolean(message.output?.length))
			) && !turn.some((message) => message.role === 'assistant' && message.done === false)
	);
	const recent = completed
		.filter(
			(turn) =>
				!turn.some(
					(message) =>
						summaryOf(message) ||
						(message.output ?? []).some(
							(item) => (item as CompactionItem)?.type === 'open_webui:context_compaction'
						)
				)
		)
		.slice(-8);
	const remainingTokens = Math.max(0, threshold - tokens);
	const averageTokens = recent.length
		? recent.reduce((sum, turn) => sum + estimateMessagesTokens(turn), 0) / recent.length
		: 0;
	const remainingTurns =
		remainingTokens === 0
			? 0
			: recent.length >= 3 && averageTokens > 0
				? Math.ceil(remainingTokens / averageTokens)
				: null;
	return {
		remainingTokens,
		remainingTurns,
		currentTurn: completed.length,
		targetTurn: remainingTurns === null ? null : completed.length + remainingTurns,
		sampleTurns: recent.length,
		averageTokens
	};
};

// Usage objects survive message copies between streaming events. Weak keys let old
// checkpoints disappear when a new usage snapshot or chat replaces them.
const usageCheckpoints = new WeakMap<object, number>();

export const captureUsageCheckpoint = (message: ContextMessage): void => {
	const usage = message.usage ?? message.info?.usage;
	// Tool results that end the reply came back after the report.
	const output = [...(message.output ?? [])] as { type?: string }[];
	while (output.at(-1)?.type === 'function_call_output') output.pop();
	if (usage) usageCheckpoints.set(usage, estimateMessagesTokens([{ ...message, output }]));
};

export const estimateUsageGrowth = (message: ContextMessage): number => {
	const usage = message.usage ?? message.info?.usage;
	if (!usage) return 0;
	const tokens = estimateMessagesTokens([message]);
	if (!usageCheckpoints.has(usage)) {
		// shortcut: loaded chats anchor here; persist checkpoints if reloads must retain in-flight estimates.
		captureUsageCheckpoint(message);
	}
	return Math.max(0, tokens - usageCheckpoints.get(usage)!);
};

const getContextSummary = (message: ContextMessage): string | null => {
	const value = message.contextSummary ?? message.context_summary;
	return typeof value === 'string' && value.trim() ? value : null;
};

const withoutUsage = (message: ContextMessage): ContextMessage => ({
	...message,
	usage: undefined,
	info: message.info && { ...message.info, usage: undefined }
});

const applyLatestSummaryCheckpoint = (messages: ContextMessage[]): [ContextMessage[], string] => {
	for (let idx = messages.length - 1; idx >= 0; idx -= 1) {
		const message = messages[idx];
		const summary = getContextSummary(message);
		if (summary) {
			const [[trimmedMessage]] = applyLatestSummaryCheckpoint([
				{ ...message, contextSummary: null, context_summary: null }
			]);
			// Replies counted before the summary still carry the replaced history's usage.
			messages = [trimmedMessage, ...messages.slice(idx + 1)];
			idx = Math.max(
				0,
				messages.findIndex((entry) => entry.id === message.contextSummaryReplyId)
			);
			return [
				messages.map((entry, position) => (position <= idx ? withoutUsage(entry) : entry)),
				summary
			];
		}

		const output = (message.output ?? []) as CheckpointItem[];
		const marker = output
			.filter((item) => item.type === 'open_webui:context_compaction' && item.summary)
			.at(-1);
		if (!marker?.summary) continue;

		for (let cutIdx = idx; cutIdx >= 0; cutIdx -= 1) {
			const cutOutput = (messages[cutIdx].output ?? []) as CheckpointItem[];
			let start = cutOutput.findIndex(
				(item) => item.type === 'function_call' && item.call_id === marker.call_id
			);
			if (start === -1) {
				if (cutIdx < idx && getContextSummary(messages[cutIdx])) break;
				continue;
			}
			while (start && cutOutput[start - 1].type !== 'function_call_output') start -= 1;

			// No model call answered after the compaction, so the usage up to it predates it.
			const answered =
				!message.error &&
				output
					.slice(output.indexOf(marker) + 1)
					.some((item) => item.type !== 'reasoning' && item.status === 'completed');
			const usableMessages = answered
				? messages
				: messages.map((entry, position) => (position <= idx ? withoutUsage(entry) : entry));
			return [
				[
					...usableMessages.slice(Math.max(0, cutIdx - 1), cutIdx),
					{
						...usableMessages[cutIdx],
						output: cutOutput
							.slice(start)
							.filter((item) => item.type !== 'open_webui:context_compaction')
					},
					...usableMessages.slice(cutIdx + 1)
				],
				marker.summary
			];
		}
	}
	return [messages, ''];
};

export const estimateRequestTokens = (messages: ContextMessage[], system: string): number => {
	const [sentMessages, summary] = applyLatestSummaryCheckpoint(messages);
	// Growth is measured against the untrimmed reply.
	const savedMessages = messages.slice(messages.length - sentMessages.length);
	for (let idx = sentMessages.length - 1; idx >= 0; idx -= 1) {
		const usageTokens = getUsageTokenCount(
			sentMessages[idx].usage ?? sentMessages[idx].info?.usage
		);
		if (usageTokens) {
			return (
				usageTokens +
				estimateUsageGrowth(savedMessages[idx]) +
				estimateMessagesTokens(sentMessages.slice(idx + 1))
			);
		}
	}
	return estimateTokens(system) + estimateTokens(summary) + estimateMessagesTokens(sentMessages);
};

export const getContextBreakdown = (messages: ContextMessage[], total: number) => {
	const parts = messages.findLast((message) => message.contextBreakdown)?.contextBreakdown;
	if (!parts) return null;
	// The parts are chars/4 estimates while the total is usually measured, so split the total by
	// each part's estimated share instead of subtracting estimates from it.
	const [sentMessages, contextSummary] = applyLatestSummaryCheckpoint(messages);
	const conversation = estimateMessagesTokens(sentMessages);
	const summaryTokens = estimateTokens(contextSummary) || parts.summary;
	const scale = total / (parts.system + parts.tools + summaryTokens + conversation || 1);
	const system = Math.round(parts.system * scale);
	const tools = Math.round(parts.tools * scale);
	const summary = Math.round(summaryTokens * scale);
	return { system, tools, summary, conversation: Math.max(0, total - system - tools - summary) };
};
