<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { Model } from '$lib/stores';
	import { getChatContext } from '$lib/components/chat/context';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import SettingsSelect from '$lib/components/common/SettingsSelect.svelte';
	import CustomParams from '../Settings/Advanced/CustomParams.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	const { models } = getChatContext();
	export let params: Record<string, unknown> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	let showParams = false;
	let showPrompt = false;
	const sectionClass =
		'w-full py-1 text-xs font-normal text-base-500 hover:text-base-900 dark:text-base-400 dark:hover:text-base-100 transition cursor-pointer select-none';
	const inputClass =
		'w-full rounded-lg border border-base-100/50 bg-base-50/40 px-2 py-1.5 text-xs text-base-700 outline-hidden focus:border-blue-400 dark:border-base-0/[0.04] dark:bg-base-0/[0.03] dark:text-base-300 dark:focus:border-blue-500';

	type TaggedModel = {
		id: string;
		name?: string;
		tags?: (string | { name: string })[];
		info?: { meta?: { tags?: (string | { name: string })[] } };
		meta?: { tags?: (string | { name: string })[] };
	};
	const modelLabel = (source: Model) => {
		const model = source as Model & TaggedModel;
		const tags = [
			...(model.tags ?? []),
			...(model.info?.meta?.tags ?? []),
			...(model.meta?.tags ?? [])
		]
			.map((tag) => (typeof tag === 'string' ? tag : tag.name))
			.filter(Boolean);
		return [model.name || model.id, ...new Set(tags.map((tag) => `[${tag}]`))].join(' ');
	};
	$: modelOptions = ($models ?? []).filter(
		(model) => model.owned_by !== 'machine' && model.owned_by !== 'terminal'
	);
	$: selectedModel = typeof params.compact_model === 'string' ? params.compact_model : '';
	$: thinking = typeof params.compact_thinking === 'string' ? params.compact_thinking : '';
	$: prompt =
		typeof params.compact_prompt_template === 'string' ? params.compact_prompt_template : '';
	$: modelParams = (params.compact_model_params ?? {}) as Record<string, unknown>;
	$: customParams = (modelParams.custom_params ?? {}) as Record<string, unknown>;

	const update = (key: string, value: unknown) => {
		params = { ...params, [key]: value };
		onParamChange(key, value);
	};
	const updateModelParam = (key: string, value: unknown) => {
		const next = { ...modelParams };
		if (value === null) delete next[key];
		else next[key] = value;
		update('compact_model_params', next);
	};
	const setNumber = (key: string, event: Event) => {
		const input = event.currentTarget as HTMLInputElement;
		if (!input.validity.valid) {
			input.value = String(modelParams[key] ?? '');
			return;
		}
		updateModelParam(key, input.value === '' ? null : input.valueAsNumber);
	};
</script>

<div class="space-y-2 pt-1 pb-2">
	<p class="text-xs text-base-500 dark:text-base-400">
		{$i18n.t(
			'Only applies to this chat. Changes apply to the next automatic or manual compaction.'
		)}
	</p>
	<label class="block space-y-1 text-xs">
		<span>{$i18n.t('Compaction Model')}</span>
		<SettingsSelect
			value={selectedModel}
			className="w-full"
			ariaLabel={$i18n.t('Compaction Model')}
			on:change={(event) =>
				update('compact_model', (event.currentTarget as HTMLSelectElement).value)}
		>
			<option value="">{$i18n.t('Use global compaction model')}</option>
			{#if selectedModel && !modelOptions.some((model) => model.id === selectedModel)}
				<option value={selectedModel}>{selectedModel} ({$i18n.t('Unavailable')})</option>
			{/if}
			{#each modelOptions as model (model.id)}
				<option value={model.id}>{modelLabel(model)}</option>
			{/each}
		</SettingsSelect>
	</label>

	<Collapsible
		title={$i18n.t('Compaction Model Parameters')}
		bind:open={showParams}
		buttonClassName={sectionClass}
		chevronClassName="size-2.5"
	>
		<div slot="content" class="space-y-3 py-1">
			<label class="block space-y-1 text-xs">
				<span>{$i18n.t('Thinking Mode')}</span>
				<SettingsSelect
					value={thinking}
					className="w-full"
					ariaLabel={$i18n.t('Thinking Mode')}
					on:change={(event) =>
						update('compact_thinking', (event.currentTarget as HTMLSelectElement).value)}
				>
					<option value="">{$i18n.t('Default')}</option>
					<option value="disabled">{$i18n.t('Off')}</option>
					<option value="enabled">{$i18n.t('On')}</option>
				</SettingsSelect>
			</label>
			<p class="text-xs text-base-500 dark:text-base-400">
				{$i18n.t(
					'Thinking controls depend on provider support. An explicit thinking mode takes priority over custom thinking parameters.'
				)}
			</p>
			<div class="grid grid-cols-2 gap-2">
				<label class="min-w-0 space-y-1 text-xs">
					<span>{$i18n.t('settings.personal.general.parameters.temperature.label')}</span>
					<input
						type="number"
						min="0"
						max="2"
						step="any"
						class={inputClass}
						value={modelParams.temperature ?? ''}
						placeholder={$i18n.t('Default')}
						on:change={(event) => setNumber('temperature', event)}
					/>
				</label>
				<label class="min-w-0 space-y-1 text-xs">
					<span>top_p</span>
					<input
						type="number"
						min="0"
						max="1"
						step="any"
						class={inputClass}
						value={modelParams.top_p ?? ''}
						placeholder={$i18n.t('Default')}
						on:change={(event) => setNumber('top_p', event)}
					/>
				</label>
			</div>
			<label class="block space-y-1 text-xs">
				<span>{$i18n.t('Compaction Max Output Tokens')}</span>
				<input
					type="number"
					min="1"
					step="1"
					class={inputClass}
					value={modelParams.max_tokens ?? ''}
					placeholder={$i18n.t('Default')}
					on:change={(event) => setNumber('max_tokens', event)}
				/>
			</label>
			<CustomParams
				value={customParams}
				onChange={(value) => updateModelParam('custom_params', value)}
			/>
		</div>
	</Collapsible>

	<Collapsible
		title={$i18n.t('Chat Compaction Prompt')}
		bind:open={showPrompt}
		buttonClassName={sectionClass}
		chevronClassName="size-2.5"
	>
		<div slot="content" class="space-y-2 py-1">
			<p class="text-xs text-base-500 dark:text-base-400">
				{$i18n.t('Leave empty to use the global compaction prompt.')}
			</p>
			<textarea
				class="{inputClass} resize-y"
				rows="7"
				aria-label={$i18n.t('Chat Compaction Prompt')}
				placeholder={$i18n.t(
					'For example: Preserve character relationships, the timeline, unresolved plot threads, and exact names. Summarize in Chinese.'
				)}
				value={prompt}
				on:input={(event) => (params.compact_prompt_template = event.currentTarget.value)}
				on:change={(event) => update('compact_prompt_template', event.currentTarget.value)}
			></textarea>
			<p class="text-xs text-base-500 dark:text-base-400">
				{$i18n.t(
					'Enter summarization instructions directly; conversation history is included automatically. Optional template variables:'
				)}
				<code>{'{{PREVIOUS_SUMMARY}}'}</code>, <code>{'{{COMPACTED_MESSAGES}}'}</code>,
				<code>{'{{RECENT_MESSAGES}}'}</code>
			</p>
		</div>
	</Collapsible>
</div>
