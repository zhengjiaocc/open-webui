import { describe, expect, it } from 'vitest';
import {
	estimateContextTokens,
	estimateMessagesTokens,
	estimateTokens,
	getActiveContext,
	getCompactionState
} from './contextUsage';

const usage = (value?: Record<string, unknown>) => Number(value?.total_tokens ?? 0);
const round = (id: string) => [
	{ type: 'reasoning', content: [{ text: `thought ${id}` }] },
	{ type: 'function_call', call_id: id, name: 'lookup', arguments: '{}' },
	{ type: 'function_call_output', call_id: id, output: [{ text: `result ${id}` }] }
];

describe('compaction visibility and active context', () => {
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
