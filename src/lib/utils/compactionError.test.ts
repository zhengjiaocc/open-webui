import { describe, expect, it } from 'vitest';
import { getCompactionFailure, compactionFailureMessage } from './compactionError';
import translations from '../i18n/locales/zh-CN/translation.json';

describe('compaction failure notifications', () => {
	const detail = {
		code: 'context_compaction_failed' as const,
		model: 'summary-model',
		reason: 'insufficient_balance'
	};

	it('recognizes HTTP, socket and reloaded persisted errors', () => {
		for (const error of [detail, { detail }, { error: { content: detail } }]) {
			expect(getCompactionFailure(JSON.parse(JSON.stringify(error)))).toEqual(detail);
		}
	});

	it('retains the blocking failure after the toast becomes a localized message', () => {
		const failure = getCompactionFailure({ content: detail });
		const persisted = { ...failure, content: '上下文压缩失败，已停止本次生成。' };
		expect(getCompactionFailure(JSON.parse(JSON.stringify(persisted)))?.code).toBe(detail.code);
	});

	it('explains the actual model, balance problem, stopped generation and waiting queue in Chinese', () => {
		const message = compactionFailureMessage(detail, (key, options) => {
			const translated = (translations as Record<string, string>)[key];
			expect(translated).toBeTruthy();
			return translated.replace('{{model}}', options?.model ?? '');
		});
		expect(message).toContain('summary-model');
		expect(message).toContain('余额不足');
		expect(message).toContain('已停止本次生成');
		expect(message).toContain('排队消息已暂停');
	});

	it('does not block ordinary provider errors', () => {
		expect(getCompactionFailure({ content: 'Other error' })).toBeNull();
		expect(getCompactionFailure(null)).toBeNull();
	});
	it('explains refused and incomplete summaries without continuing automatically', () => {
		for (const reason of ['refused', 'incomplete_summary']) {
			const message = compactionFailureMessage(
				{ ...detail, reason },
				(key) => (translations as Record<string, string>)[key] || key
			);
			expect(message).toContain('等待你调整配置或手动重试');
			expect(message).toContain('已停止本次生成');
		}
	});
});
