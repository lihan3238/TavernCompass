<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Empty from '#lib/components/Empty.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import { COMP_RATING } from '#lib/links.ts';
	import type { GuideRow, Tribe } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	// How the list can be ordered: by the node's ranking as it comes, or by one of these.
	const SORTS: [key: string, label: string, by?: (g: GuideRow) => number][] = [
		['rank', '综合'],
		['new', '最新', (g) => g.seq],
		['likes', '点赞', (g) => g.likes],
		['games', '对局数', (g) => g.games]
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
		for (const g of listed) for (const t of g.tribes) seen[t.key] = t;
		return Object.values(seen).sort((a, b) => a.zh.localeCompare(b.zh, 'zh-CN'));
	});
	const has = (g: GuideRow, word: string) =>
		[g.name, g.author, ...g.core.map((c) => c[0]), ...g.extra.map((c) => c[0])].some((s) =>
			s.toLowerCase().includes(word)
		);
	const rows = $derived.by(() => {
		const word = q.trim().toLowerCase();
		const kept = listed.filter(
			(g) =>
				(!tribe || (tribe === 'NONE' ? !g.tribes.length : g.tribes.some((t) => t.key === tribe))) &&
				(!word || has(g, word))
		);
		const by = SORTS.find(([k]) => k === sort)?.[2];
		return by ? kept.sort((a, b) => by(b) - by(a)) : kept;
	});
	const rated = $derived(rows.filter((g) => g.tier).length);
</script>

<svelte:head><title>流派攻略 · {data.site.name}</title></svelte:head>

<section class="head">
	<div>
		<p class="eyebrow">玩家写的</p>
		<h1>流派攻略</h1>
		<p class="sub spaced num">
			<span>{rows.length} 篇{retired ? '（含淘汰的）' : ''}</span>
			<span>有实战评级 {rated}</span>
			<span>数据不足 {rows.length - rated}</span>
		</p>
	</div>
</section>

<div class="filters panel">
	<div class="row">
		<input
			class="field search"
			type="search"
			placeholder="搜流派、作者或卡名"
			aria-label="搜流派、作者或卡名"
			bind:value={q}
			oninput={typed}
		/>
		<div class="seg" role="group" aria-label="排序">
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
			列出淘汰的
		</label>
	</div>
	<div class="tribes" role="group" aria-label="种族">
		<button type="button" class="chip" aria-pressed={!tribe} onclick={() => set({ tribe: '' })}>
			全部
		</button>
		{#each tribes as t (t.key)}
			<button type="button" class="chip" aria-pressed={tribe === t.key} onclick={() => set({ tribe: t.key })}>
				{t.zh}
			</button>
		{/each}
		<button type="button" class="chip" aria-pressed={tribe === 'NONE'} onclick={() => set({ tribe: 'NONE' })}>
			中立
		</button>
	</div>
</div>

<details class="how">
	<summary>评级怎么算</summary>
	<ul class="dots">
		<li>第 6、8、10、12 回合场上有这篇的 2 张以上核心卡，就算这个玩家在走这个流派</li>
		<li>拿他的最终名次和同一回合在走攻略的人比：比他们平均好几名，负数是更好</li>
		<li>
			局数少时评级往中间靠，免得几局运气好就排到前面；有效局数（两周前的一局算半局）到 15 给初步评级（带
			?），到 50 定级
		</li>
		<li>每篇攻略单独评级，核心卡一样的几篇共用同一批对局</li>
		<li>
			淘汰：核心卡退环境、数据显示明显偏弱、最近两周几乎没人走、核心卡很少一起出现，或同类（改自同一篇、核心卡大多相同）有明显更好的一篇；默认不列，数据变了会恢复
		</li>
		<li><a class="link" href={COMP_RATING}>完整算法</a></li>
	</ul>
</details>

{#if rows.length}
	<div class="grid">
		{#each rows as g (g.id)}<GuideCard {g} />{/each}
	</div>
{:else}
	<div class="panel">
		<Empty title="没有符合的攻略">
			<a class="link" href="/guides/new">发布一篇</a>
		</Empty>
	</div>
{/if}

<style>
	.head {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		gap: 1rem;
		margin-bottom: 1rem;
	}
	h1 {
		margin: 0.1rem 0 0.2rem;
		font-size: 30px;
		font-weight: 750;
		letter-spacing: 0.04em;
	}
	.sub {
		margin: 0;
		color: var(--color-dim);
		font-size: 13.5px;
	}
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
	.search {
		max-width: 300px;
		padding-block: 0.4rem;
	}
	.seg,
	.tribes {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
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
	.how {
		margin: 0 0 1rem;
		font-size: 13px;
		color: var(--color-dim);
	}
	.how summary {
		cursor: pointer;
		color: var(--color-faint);
		width: fit-content;
	}
	.how summary:hover {
		color: var(--color-ink);
	}
	.how ul {
		margin: 0.4rem 0 0;
		padding-left: 1.2rem;
		white-space: pre-wrap;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
		gap: 0.9rem;
	}
	@media (max-width: 720px) {
		.search {
			max-width: none;
			flex: 1 1 100%;
		}
		.all {
			margin-left: 0;
		}
		.grid {
			grid-template-columns: 1fr;
		}
		h1 {
			font-size: 26px;
		}
		.tribes {
			flex-wrap: nowrap;
			overflow-x: auto;
			scrollbar-width: none;
			margin: 0 -0.9rem;
			padding: 0 0.9rem;
		}
	}
</style>
