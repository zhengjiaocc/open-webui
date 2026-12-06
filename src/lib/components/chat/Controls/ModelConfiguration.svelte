<script lang="ts">
	import { getContext } from 'svelte';
	import type { Writable } from 'svelte/store';
	import type { i18n as I18n } from 'i18next';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import AdvancedParams from '../Settings/Advanced/AdvancedParams.svelte';

	const i18n = getContext<Writable<I18n>>('i18n');
	export let params: Record<string, unknown> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	export let prompt = '';
	export let onPromptChange: (value: string) => void = () => {};
	export let promptAllowed = true;
	export let paramsAllowed = true;
	export let admin = false;
	export let compaction = false;
	let showParams = false;
	let showPrompt = false;
	const sectionClass =
		'w-full py-1 text-xs font-normal text-base-500 hover:text-base-900 dark:text-base-400 dark:hover:text-base-100 transition cursor-pointer select-none';
</script>

<div class="space-y-2 pt-1 pb-2">
	<slot name="model" />
	{#if paramsAllowed}
		<Collapsible
			title={$i18n.t('Model Parameters')}
			bind:open={showParams}
			buttonClassName={sectionClass}
			chevronClassName="size-2.5"
		>
			<div
				slot="content"
				class="pt-1 pb-1 text-xs [&_label]:truncate [&_label]:pb-1 [&_label]:-mb-1 [&_label+div]:shrink-0 [&_.inline-tooltip_label]:cursor-help!"
			>
				<slot name="parameters" />
				<div class="[&>div]:space-y-0 [&>div>div]:py-0">
					<AdvancedParams {admin} custom={true} {compaction} bind:params {onParamChange} />
				</div>
			</div>
		</Collapsible>
	{/if}
	{#if promptAllowed}
		<Collapsible
			title={$i18n.t('Model Prompt')}
			bind:open={showPrompt}
			buttonClassName={sectionClass}
			chevronClassName="size-2.5"
		>
			<div slot="content" class="space-y-2 py-1">
				<slot name="promptHelp" />
				<textarea
					class="w-full resize-y rounded-lg border border-base-100/50 bg-base-50/40 px-2 py-1.5 text-xs text-base-700 outline-hidden focus:border-blue-400 dark:border-base-0/[0.04] dark:bg-base-0/[0.03] dark:text-base-300 dark:focus:border-blue-500"
					rows="7"
					aria-label={$i18n.t('Model Prompt')}
					placeholder={$i18n.t('Enter system prompt')}
					bind:value={prompt}
					on:change={() => onPromptChange(prompt)}
				></textarea>
				<slot name="promptVariables" />
			</div>
		</Collapsible>
	{/if}
</div>
