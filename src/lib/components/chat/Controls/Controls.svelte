<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	const dispatch = createEventDispatcher();
	const i18n = getContext('i18n');

	import XMark from '$lib/components/icons/XMark.svelte';
	import ModelConfiguration from './ModelConfiguration.svelte';
	import { getChatContext } from '$lib/components/chat/context';
	import Valves from '$lib/components/chat/Controls/Valves.svelte';
	import FileItem from '$lib/components/common/FileItem.svelte';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import CompactionSettings from './CompactionSettings.svelte';

	import { config, user } from '$lib/stores';
	export let selectedModels: string[] = [];
	const { models: availableModels } = getChatContext();
	$: currentModelNames = selectedModels
		.map((id) => ($availableModels ?? []).find((model) => model.id === id)?.name || id)
		.join(', ');
	$: paramsAllowed = $user?.role === 'admin' || ($user?.permissions.chat?.params ?? true);
	$: promptAllowed = $user?.role === 'admin' || ($user?.permissions.chat?.system_prompt ?? true);
	export let chatFiles = [];
	export let params: Record<string, any> = {};
	export let onParamChange: (key: string, value: unknown) => void = () => {};
	export let embed = false;

	// Persist collapsible section open/close state
	const getOpen = (key: string, fallback = true): boolean => {
		const v = localStorage.getItem(`chatControls.${key}`);
		return v !== null ? v === 'true' : fallback;
	};
	const setOpen = (key: string) => (open: boolean) => {
		localStorage.setItem(`chatControls.${key}`, String(open));
	};

	let showFiles = getOpen('files');
	let showValves = getOpen('valves', false);
	let showConversationSettings = false;
	let showCompactionSettings = false;

	const compactSectionButtonClass =
		'w-full py-1 text-xs font-normal text-base-500 hover:text-base-900 dark:text-base-400 dark:hover:text-base-100 transition cursor-pointer select-none';
</script>

<div class=" dark:text-base-0">
	{#if !embed}
		<div class=" flex items-center justify-between dark:text-base-100 mb-2">
			<div class=" text-md self-center">{$i18n.t('Controls')}</div>
			<button
				class="self-center"
				aria-label={$i18n.t('Close chat controls')}
				on:click={() => {
					dispatch('close');
				}}
			>
				<XMark className="size-3.5" />
			</button>
		</div>
	{/if}

	{#if $user?.role === 'admin' || ($user?.permissions.chat?.controls ?? true)}
		<div class="space-y-1 dark:text-base-200 text-sm py-0.5 px-0.5">
			{#if chatFiles.length > 0}
				<Collapsible
					title={$i18n.t('Files')}
					bind:open={showFiles}
					onChange={setOpen('files')}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div class="flex flex-col gap-1 pt-1 pb-1 text-xs" slot="content">
						{#each chatFiles as file, fileIdx}
							<FileItem
								className="w-full"
								item={file}
								edit={true}
								url={file?.url ? file.url : null}
								name={file.name}
								type={file.type}
								size={file?.size}
								dismissible={true}
								small={true}
								on:dismiss={() => {
									// Remove the file from the chatFiles array

									chatFiles.splice(fileIdx, 1);
									chatFiles = chatFiles;
								}}
								on:click={() => {
									console.log(file);
								}}
							/>
						{/each}
					</div>
				</Collapsible>
			{/if}

			{#if ($config?.features?.enable_tools || $config?.features?.enable_functions) && ($user?.role === 'admin' || ($user?.permissions.chat?.valves ?? true))}
				<Collapsible
					bind:open={showValves}
					onChange={setOpen('valves')}
					title={$i18n.t('Valves')}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div class="pt-1 pb-1 text-xs" slot="content">
						<Valves show={showValves} />
					</div>
				</Collapsible>
			{/if}

			{#if paramsAllowed || promptAllowed}
				<Collapsible
					title={$i18n.t('Conversation Settings')}
					bind:open={showConversationSettings}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div slot="content">
						<ModelConfiguration
							bind:params
							prompt={params.system ?? ''}
							onPromptChange={(value) => {
								params.system = value;
								onParamChange('system', value);
							}}
							{onParamChange}
							admin={$user?.role === 'admin'}
							{paramsAllowed}
							{promptAllowed}
						>
							<div slot="model" class="space-y-1 text-xs">
								<span class="text-base-500">{$i18n.t('Model')}</span>
								<div class="break-words text-base-700 dark:text-base-300">
									{currentModelNames || $i18n.t('Current Model')}
								</div>
							</div>
						</ModelConfiguration>
					</div>
				</Collapsible>
			{/if}
			{#if $config?.features?.enable_context_compaction && paramsAllowed}
				<Collapsible
					title={$i18n.t('Compaction Settings')}
					bind:open={showCompactionSettings}
					buttonClassName={compactSectionButtonClass}
					chevronClassName="size-2.5"
					chevronStrokeWidth="2"
				>
					<div slot="content">
						<CompactionSettings bind:params {onParamChange} admin={$user?.role === 'admin'} />
					</div>
				</Collapsible>
			{/if}
		</div>
	{/if}
</div>
