export type CompactionFailure = {
	code: 'context_compaction_failed';
	model?: string;
	reason?: string;
};

export function getCompactionFailure(value: unknown): CompactionFailure | null {
	if (!value || typeof value !== 'object') return null;
	const record = value as Record<string, unknown>;
	if (record.code === 'context_compaction_failed') return record as CompactionFailure;
	for (const key of ['detail', 'error', 'content']) {
		const nested = record[key];
		if (nested && typeof nested === 'object') {
			const failure = getCompactionFailure(nested);
			if (failure) return failure;
		}
	}
	return null;
}

export function compactionFailureMessage(
	failure: CompactionFailure,
	t: (key: string, options?: Record<string, string>) => string
): string {
	const reason =
		failure.reason === 'insufficient_balance'
			? t('The compaction provider has insufficient balance.')
			: failure.reason === 'authentication'
				? t('Compaction model authentication failed.')
				: failure.reason === 'rate_limit'
					? t('The compaction provider rate limit was reached.')
					: failure.reason === 'refused'
						? t('The compaction model refused to produce a summary. Waiting for your action.')
						: failure.reason === 'incomplete_summary'
							? t(
									'The compaction model returned no complete final summary. Waiting for your action.'
								)
							: t('The compaction model returned an error or no usable summary.');
	return [
		t(
			'Context compaction failed. Generation has stopped; original context and tool results are retained.'
		),
		failure.model ? t('Compaction model: {{model}}', { model: failure.model }) : '',
		reason,
		t(
			'Check the compaction model settings or provider balance, then retry. Queued messages will wait.'
		)
	]
		.filter(Boolean)
		.join(' ');
}
