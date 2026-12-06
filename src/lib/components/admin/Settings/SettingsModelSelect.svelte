<script lang="ts">
	import { getContext } from 'svelte';
	import Select from '$lib/components/common/Select.svelte';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import Search from '$lib/components/icons/Search.svelte';

	const i18n = getContext<typeof import('$lib/i18n').default>('i18n');
	type Tag = string | { name: string };
	type SettingsModel = {
		id: string;
		name?: string;
		tags?: Tag[];
		info?: { meta?: { tags?: Tag[] } };
		meta?: { tags?: Tag[] };
		connection_type?: string;
	};
	export let id = '';
	export let value = '';
	export let models: SettingsModel[] = [];
	export let ariaLabel = '';
	export let onChange: (value: string) => void = () => {};

	let search = '';
	let list: HTMLDivElement;
	const modelTags = (model: SettingsModel): string[] =>
		Array.from(
			new Set<string>(
				[...(model.tags ?? []), ...(model.info?.meta?.tags ?? []), ...(model.meta?.tags ?? [])]
					.map((tag) => (typeof tag === 'string' ? tag : tag?.name))
					.filter((tag): tag is string => typeof tag === 'string' && Boolean(tag.trim()))
			)
		);
	$: items = [
		{ value: '', label: $i18n.t('Current Model'), tags: [] as string[], local: false },
		...models.map((model) => ({
			value: model.id,
			label: model.name || model.id,
			tags: modelTags(model),
			local: model.connection_type === 'local'
		}))
	];
	$: selected = items.find((item) => item.value === value);
	$: filtered = items.filter((item) =>
		[item.label, item.value, ...item.tags, item.local ? $i18n.t('Local') : '']
			.join(' ')
			.toLocaleLowerCase()
			.includes(search.trim().toLocaleLowerCase())
	);

	function navigate(event: KeyboardEvent) {
		if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
		const options = Array.from(list?.querySelectorAll<HTMLButtonElement>('[role="option"]') ?? []);
		if (!options.length) return;
		event.preventDefault();
		const current = options.indexOf(document.activeElement as HTMLButtonElement);
		const next =
			current < 0
				? event.key === 'ArrowDown'
					? 0
					: options.length - 1
				: (current + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
		options[next].focus();
	}
</script>

<div class="w-full min-w-0 max-w-xl">
	<Select
		{id}
		{ariaLabel}
		bind:value
		{items}
		{onChange}
		triggerClass="flex min-h-7 w-full items-center gap-2 rounded-lg border border-base-100/50 bg-base-50/40 px-2.5 py-1 text-left text-xs text-base-700 outline-hidden transition-colors focus:border-blue-400 dark:border-base-0/[0.04] dark:bg-base-0/[0.03] dark:text-base-300 dark:focus:border-blue-500"
		contentClass="max-w-[calc(100vw-2rem)]"
		matchTriggerWidth={true}
		maxHeight="24rem"
		onClose={() => (search = '')}
	>
		<svelte:fragment slot="trigger">
			<span class="flex min-w-0 flex-1 flex-col gap-0.5">
				<span class="flex flex-wrap items-center gap-1.5">
					<span class="break-all">{selected?.label ?? value}</span>
					{#each selected?.tags ?? [] as tag}
						<span class="rounded bg-base-200/60 px-1.5 py-0.5 text-[0.625rem] dark:bg-base-700/60"
							>{tag}</span
						>
					{/each}
					{#if selected?.local}<span class="text-base-400">({$i18n.t('Local')})</span>{/if}
				</span>
				{#if value}<span class="break-all text-[0.625rem] text-base-500 dark:text-base-400"
						>{value}</span
					>{/if}
			</span>
			<ChevronDown className="size-3.5 shrink-0 text-base-400" />
		</svelte:fragment>
		<svelte:fragment let:selectItem>
			<div
				class="sticky top-0 z-10 flex items-center gap-2 rounded-t-xl bg-base-0 p-2 dark:bg-base-850"
			>
				<Search className="size-3.5 shrink-0 text-base-400" />
				<input
					bind:value={search}
					type="search"
					class="min-w-0 flex-1 bg-transparent text-xs outline-hidden"
					placeholder={$i18n.t('Search a model')}
					aria-label={$i18n.t('Search a model')}
					on:keydown={navigate}
				/>
			</div>
			<div bind:this={list} role="listbox" aria-label={ariaLabel} class="p-0.5">
				{#each filtered as item (item.value)}
					<button
						type="button"
						role="option"
						aria-selected={value === item.value}
						class="focus-ring flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-xs text-base-700 hover:bg-base-50/60 dark:text-base-100 dark:hover:bg-base-800/60"
						on:keydown={navigate}
						on:click={() => {
							selectItem(item);
							search = '';
						}}
					>
						<span class="min-w-0 flex-1">
							<span class="flex flex-wrap items-center gap-1.5">
								<span class="break-all">{item.label}</span>
								{#each item.tags as tag}
									<span
										class="rounded bg-base-200/60 px-1.5 py-0.5 text-[0.625rem] dark:bg-base-700/60"
										>{tag}</span
									>
								{/each}
								{#if item.local}<span class="text-base-400">({$i18n.t('Local')})</span>{/if}
							</span>
							{#if item.value}<span
									class="mt-0.5 block break-all text-[0.625rem] text-base-500 dark:text-base-400"
									>{item.value}</span
								>{/if}
						</span>
						{#if value === item.value}<Check className="size-3.5 shrink-0" />{/if}
					</button>
				{:else}
					<p class="px-2 py-3 text-xs text-base-500">{$i18n.t('No results found')}</p>
				{/each}
			</div>
		</svelte:fragment>
	</Select>
</div>
