import { describe, expect, it } from 'vitest';
import {
	estimateContextTokens,
	estimateMessagesTokens,
	estimateTokens,
	getActiveContext,
	getCompactionHistory,
	getCompactionState
} from './contextUsage';

const usage = (value?: Record<string, unknown>) => Number(value?.total_tokens ?? 0);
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
			completed_at: 101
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
});
