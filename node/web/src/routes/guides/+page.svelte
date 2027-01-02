<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { authorName, found, guideName, lang, nm, t, ts } from '#lib/i18n.ts';
	import Empty from '#lib/components/Empty.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import PageHead from '#lib/components/PageHead.svelte';
	import { COMP_RATING } from '#lib/links.ts';
	import type { GuideRow, Tribe } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	// How the list can be ordered: by the node's ranking as it comes, or by one of these.
	const SORTS: [key: string, label: string, by?: (g: GuideRow) => number][] = [
		['rank', t('综合')],
		['new', t('最新'), (g) => g.seq],
		['likes', t('点赞'), (g) => g.likes],
		['games', t('对局数'), (g) => g.games]
	];

	// Filters live in the URL (deep links, back button); the whole list is already here.
	const param = $derived((k: string) => page.url.searchParams.get(k) ?? '');
	const tribe = $derived(param('tribe'));
	const sort = $derived(param('sort') || 'rank');
	const retired = $derived(param('all') === '1');
	let q = $derived(param('q'));
	let timer: ReturnType<typeof setTimeout> | undefined;

	function set(changes: Record<string, string>) {
		const url = new URL(page.url.href);
		for (const [k, v] of Object.entries(changes)) {
			if (v) url.searchParams.set(k, v);
			else url.searchParams.delete(k);
		}
		goto(url.pathname + url.search, { replace: true, reset: false });
	}
	function typed() {
		clearTimeout(timer);
		timer = setTimeout(() => set({ q: q.trim() }), 400); // the address follows once typing stops
	}

	const listed = $derived(retired ? data.list.guides : data.list.guides.filter((g) => g.status === 'active'));
	const tribes = $derived.by(() => {
		const seen: Record<string, Tribe> = {};
		for (const g of listed) for (const r of g.tribes) seen[r.key] = r;
		return Object.values(seen).sort((a, b) =>
			nm(a.zh).localeCompare(nm(b.zh), lang === 'zh' ? 'zh-CN' : 'en')
		);
	});
	const has = (g: GuideRow, word: string) =>
		found(
			word,
			g.name,
			guideName(g.id, g.name),
			g.author,
			authorName(g.author),
			...[...g.core, ...g.extra].flatMap(([name]) => [name, nm(name)])
		);
	const rows = $derived.by(() => {
		const word = q.trim();
		const kept = listed.filter(
			(g) =>
				(!tribe || (tribe === 'NONE' ? !g.tribes.length : g.tribes.some((r) => r.key === tribe))) &&
				(!word || has(g, word))
		);
		const by = SORTS.find(([k]) => k === sort)?.[2];
		return by ? kept.sort((a, b) => by(b) - by(a)) : kept;
	});
</script>

<svelte:head><title>{t('流派攻略')} · {ts(data.site.name)}</title></svelte:head>

<PageHead title={t('流派攻略')}>
	<span>{t('{n} 篇', { n: rows.length })}</span>
	<a class="link" href={COMP_RATING}>{t('评级怎么算')}</a>
</PageHead>

<div class="filters panel">
	<div class="row">
		<input
			class="field search"
			type="search"
			placeholder={t('搜流派、作者或卡名')}
			aria-label={t('搜流派、作者或卡名')}
			bind:value={q}
			oninput={typed}
		/>
		<div class="seg" role="group" aria-label={t('排序')}>
			{#each SORTS as [k, label] (k)}
				<button
					type="button"
					class="chip"
					aria-pressed={sort === k}
					onclick={() => set({ sort: k === 'rank' ? '' : k })}
				>
					{label}
				</button>
			{/each}
		</div>
		<label class="all">
			<input
				type="checkbox"
				checked={retired}
				onchange={(e) => set({ all: e.currentTarget.checked ? '1' : '' })}
			/>
			{t('列出淘汰的')}
		</label>
	</div>
	<div class="seg" role="group" aria-label={t('种族')}>
		<button type="button" class="chip" aria-pressed={!tribe} onclick={() => set({ tribe: '' })}>
			{t('全部')}
		</button>
		{#each tribes as r (r.key)}
			<button type="button" class="chip" aria-pressed={tribe === r.key} onclick={() => set({ tribe: r.key })}>
				{nm(r.zh)}
			</button>
		{/each}
		<button type="button" class="chip" aria-pressed={tribe === 'NONE'} onclick={() => set({ tribe: 'NONE' })}>
			{t('中立')}
		</button>
	</div>
</div>

{#if rows.length}
	<div class="guides">
		{#each rows as g (g.id)}<GuideCard {g} />{/each}
	</div>
{:else}
	<div class="panel">
		<Empty title={t('没有符合的攻略')}>
			<a class="link" href="/guides/new">{t('发布一篇')}</a>
		</Empty>
	</div>
{/if}

<style>
	.filters {
		display: grid;
		gap: 0.7rem;
		padding: 0.8rem 0.9rem;
		margin-bottom: 0.6rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 0.6rem 0.9rem;
		align-items: center;
	}
	.all {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 13.5px;
		color: var(--color-dim);
		cursor: pointer;
		margin-left: auto;
	}
	.all input {
		accent-color: var(--color-gold);
		width: 15px;
		height: 15px;
	}
	@media (max-width: 720px) {
		.all {
			margin-left: 0;
		}
	}
</style>
