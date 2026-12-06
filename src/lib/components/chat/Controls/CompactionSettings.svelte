<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import type { Model } from '$lib/stores';
	import { getChatContext } from '$lib/components/chat/context';
	import ModelConfiguration from './ModelConfiguration.svelte';
	import SettingsSelect from '$lib/components/common/SettingsSelect.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	const { models } = getChatContext();
	export let params: Record<string, unknown> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	export let admin = false;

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
</script>

<ModelConfiguration
	bind:params={modelParams}
	onParamChange={updateModelParam}
	bind:prompt
	onPromptChange={(value) => update('compact_prompt_template', value)}
	{admin}
	compaction={true}
>
	<div slot="model" class="space-y-2">
		<p class="text-xs text-base-500 dark:text-base-400">
			{$i18n.t(
				'Only applies to this chat. Changes apply to the next automatic or manual compaction.'
			)}
		</p>
		<label class="block space-y-1 text-xs">
			<span>{$i18n.t('Model')}</span>
			<SettingsSelect
				value={selectedModel}
				className="w-full"
				ariaLabel={$i18n.t('Compaction Model')}
				on:change={(event) =>
					update('compact_model', (event.currentTarget as HTMLSelectElement).value)}
			>
				<option value="">{$i18n.t('Use global compaction model')}</option>
				{#if selectedModel && !modelOptions.some((model) => model.id === selectedModel)}<option
						value={selectedModel}>{selectedModel} ({$i18n.t('Unavailable')})</option
					>{/if}
				{#each modelOptions as model (model.id)}<option value={model.id}>{modelLabel(model)}</option
					>{/each}
			</SettingsSelect>
		</label>
	</div>
	<div slot="parameters" class="space-y-2 pb-2">
		<label class="block space-y-1 text-xs">
			<span>{$i18n.t('Thinking Mode')}</span>
			<SettingsSelect
				value={thinking}
				className="w-full"
				ariaLabel={$i18n.t('Thinking Mode')}
				on:change={(event) =>
					update('compact_thinking', (event.currentTarget as HTMLSelectElement).value)}
			>
				<option value="">{$i18n.t('Default')}</option><option value="disabled"
					>{$i18n.t('Off')}</option
				><option value="enabled">{$i18n.t('On')}</option>
			</SettingsSelect>
		</label>
		<p class="text-xs text-base-500 dark:text-base-400">
			{$i18n.t(
				'Thinking controls depend on provider support. An explicit thinking mode takes priority over custom thinking parameters.'
			)}
		</p>
	</div>
	<p slot="promptHelp" class="text-xs text-base-500 dark:text-base-400">
		{$i18n.t('Leave empty to use the global compaction prompt.')}
	</p>
	<p slot="promptVariables" class="text-xs text-base-500 dark:text-base-400">
		{$i18n.t(
			'Enter summarization instructions directly; conversation history is included automatically. Optional template variables:'
		)}
		<code>{'{{PREVIOUS_SUMMARY}}'}</code>, <code>{'{{COMPACTED_MESSAGES}}'}</code>,
		<code>{'{{RECENT_MESSAGES}}'}</code>
	</p>
</ModelConfiguration>
