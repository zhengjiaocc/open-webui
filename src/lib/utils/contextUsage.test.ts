import { describe, expect, it } from 'vitest';
import {
	estimateContextTokens,
	resolveCompactionThreshold,
	previewOutgoingHistory,
	getRequestHistorySnapshot,
	estimateCompactionTurns,
	estimateMessagesTokens,
	estimateTokens,
	getActiveContext,
	getContextBreakdown,
	estimateRequestTokens,
	getCompactionHistory,
	getCompactionState
} from './contextUsage';

const usage = (value?: Record<string, unknown>) => Number(value?.total_tokens ?? 0);

describe('upstream context breakdown after compaction', () => {
	it('discards pre-summary usage until the saved reply boundary', () => {
		const messages = [
			{
				id: 'u',
				role: 'user',
				content: 'retained',
				contextSummary: 'summary',
				contextSummaryReplyId: 'a'
			},
			{
				id: 'a',
				role: 'assistant',
				content: 'reply',
				usage: { total_tokens: 90000 },
				contextBreakdown: { system: 20, tools: 10, summary: 5 }
			},
			{ id: 'next', role: 'user', content: 'new question' }
		];
		const before = JSON.stringify(messages);
		expect(estimateRequestTokens(messages, 'system')).toBeLessThan(100);
		const parts = getContextBreakdown(messages, 1000)!;
		expect(Object.values(parts).reduce((sum, value) => sum + value, 0)).toBe(1000);
		expect(parts.summary).toBeGreaterThan(0);
		expect(JSON.stringify(messages)).toBe(before);
	});
});

describe('history carried by the next message', () => {
	it('reads actual counts only from the selected response', () => {
		const snapshot = {
			history_turns: 3,
			history_messages: 6,
			current_messages: 1,
			api_messages: 12,
			api_format: 'chat',
			roles: { user: 4 },
			has_summary: true,
			compacted: false,
			request_index: 1,
			prepared_at: 10
		};
		const messages = {
			a: { role: 'assistant', meta: { request_context: snapshot } },
			b: { role: 'assistant' }
		};
		expect(getRequestHistorySnapshot({ currentId: 'a', messages })).toEqual(snapshot);
		expect(getRequestHistorySnapshot({ currentId: 'b', messages })).toBeNull();
	});
	const history = (turns: number) => {
		const messages = Object.fromEntries(
			Array.from({ length: turns * 2 }, (_, i) => [
				String(i),
				{
					id: String(i),
					parentId: i ? String(i - 1) : null,
					role: i % 2 ? 'assistant' : 'user',
					content: 'synthetic',
					done: true
				}
			])
		);
		return { currentId: String(turns * 2 - 1), messages };
	};
	it('counts one user/reply as a turn and never counts the draft', () => {
		expect(previewOutgoingHistory(history(10), null, 'new question', false)).toMatchObject({
			turns: 10,
			messageCount: 20,
			hasSummary: false,
			partial: false
		});
		expect(
			previewOutgoingHistory({ currentId: null, messages: {} }, null, 'first question', true).turns
		).toBe(0);
	});
	it('uses only the active branch and the latest summary boundary', () => {
		const data = history(10);
		Object.assign(data.messages['10'], { contextSummary: 'summary' });
		Object.assign(data.messages, { other: { role: 'user', content: 'another branch' } });
		expect(previewOutgoingHistory(data, null, '', true)).toMatchObject({
			turns: 5,
			messageCount: 10,
			hasSummary: true
		});
		expect(previewOutgoingHistory(data, null, '', false).turns).toBe(10);
	});
	it('predicts a whole-turn split including the draft when the threshold is crossed', () => {
		const data = history(10);
		const before = JSON.stringify(data);
		const usage = { estimated_tokens: 990, threshold: 1000, retention_percentage: 40 };
		expect(previewOutgoingHistory(data, usage, 'x'.repeat(100), true)).toMatchObject({
			turns: 4,
			messageCount: 8,
			hasSummary: true,
			willCompact: true,
			predicted: true
		});
		expect(previewOutgoingHistory(data, usage, '', true).turns).toBe(10);
		expect(JSON.stringify(data)).toBe(before);
	});
	it('uses server counts for lazy history and ignores stale counts from another branch', () => {
		const data = history(10);
		for (let i = 0; i < 16; i++) delete data.messages[String(i)];
		const usage = {
			current_message_id: '19',
			context_turns: 20,
			context_messages: 40,
			compaction_summary: 'saved'
		};
		expect(previewOutgoingHistory(data, usage, '', true)).toMatchObject({
			turns: 20,
			messageCount: 40,
			hasSummary: true,
			partial: false
		});
		expect(
			previewOutgoingHistory(data, { ...usage, current_message_id: 'other' }, '', true)
		).toMatchObject({ turns: 2, hasSummary: false, partial: true });
	});
	it('can identify a loaded boundary from server metadata without loading old text', () => {
		const data = history(10);
		for (let i = 0; i < 16; i++) delete data.messages[String(i)];
		expect(
			previewOutgoingHistory(
				data,
				{ current_message_id: '19', context_first_message_id: '16', compaction_summary: 'saved' },
				'',
				true
			)
		).toMatchObject({ turns: 2, hasSummary: true, partial: false });
	});
});

describe('compaction threshold precedence', () => {
	it('prefers the chat override and respects the administrator cap', () => {
		expect(resolveCompactionThreshold(300000, 200000, 300000, 400000)).toBe(300000);
		expect(resolveCompactionThreshold(null, 200000, 300000, 400000)).toBe(200000);
		expect(resolveCompactionThreshold(null, null, 300000, 400000)).toBe(300000);
		expect(resolveCompactionThreshold(500000, 200000, 300000, 400000)).toBe(400000);
		expect(resolveCompactionThreshold('300000', 200000, 300000, undefined)).toBe(300000);
		expect(resolveCompactionThreshold(0, NaN, undefined, 400000)).toBeNull();
	});
});
const round = (id: string) => [
	{ type: 'reasoning', content: [{ text: `thought ${id}` }] },
	{ type: 'function_call', call_id: id, name: 'lookup', arguments: '{}' },
	{ type: 'function_call_output', call_id: id, output: [{ text: `result ${id}` }] }
];

describe('compaction visibility and active context', () => {
	it('preserves repeated checkpoint runs and snapshot metadata without double-counting output', () => {
		const snapshot = {
			id: 'run',
			prompt_template: 'saved prompt',
			prompt_source: 'chat',
			model: 'summary-model',
			started_at: 100,
			completed_at: 101,
			compacted_start_id: 'oldest-user',
			compacted_end_id: 'latest-assistant',
			compacted_message_count: 12,
			checkpoint_message_id: 'u'
		};
		const records = getCompactionHistory([
			{
				id: 'u',
				contextSummary: 'new',
				meta: {
					contextCompactions: [{ summary: 'legacy' }, { summary: 'new', compaction: snapshot }]
				}
			},
			{
				id: 'a',
				output: [
					{
						type: 'open_webui:context_compaction',
						status: 'completed',
						summary: 'new',
						compaction: snapshot
					}
				]
			}
		]);
		expect(records).toHaveLength(2);
		expect(records[1]).toMatchObject({
			message_id: 'u',
			compacted_start_id: 'oldest-user',
			compacted_end_id: 'latest-assistant',
			compacted_message_count: 12
		});
		expect(records[0].compaction).toBeUndefined();
		expect(records[1].compaction?.prompt_template).toBe('saved prompt');
		expect(records[1].timestamp).toBe(101);
	});
	it('lists all saved compactions and deduplicates the automatic response marker', () => {
		const checkpoints = Array.from({ length: 7 }, (_, i) => ({
			id: `u${i}`,
			contextSummary: `summary ${i}`
		}));
		const messages = [
			...checkpoints,
			{
				id: 'a',
				output: [
					{ id: 'cc1', type: 'open_webui:context_compaction', call_id: 'call1', summary: 'tool 1' },
					{ id: 'cc2', type: 'open_webui:context_compaction', call_id: 'call2', summary: 'tool 2' },
					{
						id: 'cc3',
						type: 'open_webui:context_compaction',
						status: 'completed',
						summary: 'summary 6'
					}
				]
			}
		];
		expect(getCompactionHistory(messages)).toHaveLength(9);
		expect(
			getCompactionHistory(messages).filter((event) => event.kind === 'tool_loop')
		).toHaveLength(2);
	});
	it('shows idle, running and failed without treating stopped progress as still running', () => {
		expect(getCompactionState([{ content: 'hello' }]).status).toBe('idle');
		for (const [status, done, expected] of [
			['in_progress', false, 'in_progress'],
			['in_progress', true, 'idle'],
			['failed', true, 'failed']
		] as const) {
			expect(
				getCompactionState([{ done, output: [{ type: 'open_webui:context_compaction', status }] }])
					.status
			).toBe(expected);
		}
	});

	it('uses the selected branch checkpoint and discards pre-compaction usage on manual compaction', () => {
		const checkpoint = {
			id: 'a',
			role: 'assistant',
			content: 'recent reply',
			contextSummary: 'short summary',
			usage: { total_tokens: 90000 }
		};
		const messages = [{ id: 'old', content: 'old history'.repeat(1000) }, checkpoint];
		expect(getCompactionState(messages)).toMatchObject({
			status: 'completed',
			summary: 'short summary',
			checkpointId: 'a'
		});
		expect(estimateContextTokens(messages, '', usage)).toBe(
			estimateTokens('short summary') + estimateMessagesTokens([checkpoint])
		);
		const reply = { content: 'new reply', usage: { total_tokens: 1200 } };
		expect(estimateContextTokens([...messages, reply], '', usage)).toBe(1200);
		expect(getCompactionState([{ content: 'other branch' }]).summary).toBe('');
	});

	it('trims a tool-loop checkpoint, preserves retained reasoning and leaves the transcript untouched', () => {
		const output = [
			...round('old'),
			...round('kept'),
			{ type: 'open_webui:context_compaction', call_id: 'kept', summary: 'earlier rounds' }
		];
		const messages = [
			{ id: 'u', role: 'user', content: 'question' },
			{ id: 'a', role: 'assistant', output }
		];
		const before = JSON.stringify(messages);
		const active = getActiveContext(messages);
		expect(active.summary).toBe('earlier rounds');
		expect(active.messages[1].output).toEqual(round('kept'));
		expect(getCompactionState(messages).status).toBe('completed');
		expect(JSON.stringify(messages)).toBe(before);
	});

	it('a completed display marker does not replace or crash a whole-message checkpoint', () => {
		const messages = [
			{ id: 'boundary', role: 'user', contextSummary: 'active summary', content: 'retained' },
			{
				id: 'reply',
				role: 'assistant',
				output: [
					{ type: 'open_webui:context_compaction', status: 'completed', summary: 'display summary' }
				]
			}
		];
		expect(getActiveContext(messages).summary).toBe('active summary');
		expect(getCompactionState(messages).status).toBe('completed');
		expect(getCompactionState([messages[1]]).summary).toBe('display summary');
		expect(estimateMessagesTokens([messages[1]])).toBe(4);
	});

	it('newer checkpoints supersede older failures, while newer failures preserve the previous summary', () => {
		const failed = { output: [{ type: 'open_webui:context_compaction', status: 'failed' }] };
		const checkpoint = { id: 'u', context_summary: 'saved' };
		expect(getCompactionState([failed, checkpoint]).status).toBe('completed');
		expect(getCompactionState([checkpoint, failed])).toMatchObject({
			status: 'failed',
			summary: 'saved'
		});
	});
	it('retains a tool-loop boundary without counting tool calls as conversation turns', () => {
		const data = {
			currentId: '5',
			messages: {
				'4': { id: '4', parentId: null, role: 'user', content: 'question' },
				'5': { id: '5', parentId: '4', role: 'assistant', content: 'reply' }
			}
		};
		Object.assign(data.messages['5'], {
			output: [
				...round('old'),
				...round('kept'),
				{ type: 'open_webui:context_compaction', call_id: 'kept', summary: 'earlier turns' }
			]
		});
		expect(previewOutgoingHistory(data, null, 'next question', true)).toMatchObject({
			turns: 1,
			hasSummary: true,
			partial: false
		});
	});
});

describe('usage after a checkpoint saved on retained history', () => {
	it('ignores pre-save provider usage and accepts a later request report', () => {
		const checkpoint = {
			id: 'u',
			role: 'user',
			content: 'recent',
			contextSummary: 'summary',
			meta: {
				contextCompactions: [
					{
						summary: 'summary',
						compaction: {
							id: 'cc',
							prompt_template: 'fixture',
							prompt_source: 'chat',
							model: 'summary-model',
							started_at: 190,
							completed_at: 200
						}
					}
				]
			}
		};
		const snapshot = {
			history_turns: 1,
			history_messages: 2,
			current_messages: 1,
			api_messages: 4,
			api_format: 'chat',
			roles: {},
			has_summary: false,
			compacted: false,
			request_index: 1,
			prepared_at: 100
		};
		const reply = {
			role: 'assistant',
			content: 'reply',
			usage: { total_tokens: 358000 },
			meta: { request_context: snapshot }
		};
		expect(estimateContextTokens([checkpoint, reply], '', usage)).toBe(
			estimateTokens('summary') + estimateMessagesTokens([checkpoint, reply])
		);
		expect(
			estimateContextTokens(
				[
					checkpoint,
					reply,
					{
						...reply,
						usage: { total_tokens: 1200 },
						meta: { request_context: { ...snapshot, prepared_at: 201 } }
					}
				],
				'',
				usage
			)
		).toBe(1200);
	});
});

describe('turn forecast for automatic compaction', () => {
	const turn = (size = 400) => [
		{ role: 'user', content: 'u'.repeat(size) },
		{ role: 'assistant', content: 'a'.repeat(size), done: true }
	];
	it('estimates additional turns and the turn number from recent completed exchanges', () => {
		const messages = Array.from({ length: 10 }, () => turn()).flat();
		expect(estimateCompactionTurns(messages, 5000, 7080)).toMatchObject({
			remainingTokens: 2080,
			remainingTurns: 10,
			currentTurn: 10,
			targetTurn: 20,
			sampleTurns: 8,
			averageTokens: 208
		});
	});
	it('requires three samples, ignores partial turns, and reports a reached threshold immediately', () => {
		const messages = [
			...turn(),
			...turn(),
			{ role: 'user', content: 'pending' },
			{ role: 'assistant', content: 'streaming', done: false }
		];
		expect(estimateCompactionTurns(messages, 100, 1000)?.remainingTurns).toBeNull();
		expect(estimateCompactionTurns(messages, 1000, 1000)?.remainingTurns).toBe(0);
		expect(estimateCompactionTurns(messages, 1200, 1000)?.remainingTokens).toBe(0);
	});
	it('uses the latest eight exchanges instead of an old, much smaller pace', () => {
		const old = Array.from({ length: 20 }, () => turn(4)).flat();
		const recent = Array.from({ length: 8 }, () => turn(400)).flat();
		expect(estimateCompactionTurns([...old, ...recent], 5000, 7080)?.remainingTurns).toBe(10);
	});
	it('counts tool results and excludes compaction boundaries from the sampled pace', () => {
		const messages = [
			{ role: 'assistant', content: 'orphan' },
			{ role: 'user', content: 'checkpoint', contextSummary: 's'.repeat(10000) },
			{ role: 'assistant', content: 'reply', done: true },
			...Array.from({ length: 3 }, () => [
				{ role: 'user', content: 'u' },
				{
					role: 'assistant',
					done: true,
					output: [{ type: 'function_call_output', output: 'x'.repeat(4000) }]
				}
			]).flat()
		];
		const before = JSON.stringify(messages);
		const estimate = estimateCompactionTurns(messages, 5000, 7000)!;
		expect(estimate.currentTurn).toBe(4);
		expect(estimate.sampleTurns).toBe(3);
		expect(estimate.averageTokens).toBeGreaterThan(1000);
		expect(estimate.remainingTurns).toBe(2);
		expect(JSON.stringify(messages)).toBe(before);
	});
	it('returns no forecast without an enabled, valid threshold and usage', () => {
		for (const [tokens, threshold] of [
			[0, 0],
			[NaN, 1000],
			[0, Infinity],
			[-1, 1000]
		])
			expect(estimateCompactionTurns([], tokens, threshold)).toBeNull();
	});
});
