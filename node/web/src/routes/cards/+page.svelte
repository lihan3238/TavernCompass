<script lang="ts">
	import { page } from '$app/state';
	import { MediaQuery } from 'svelte/reactivity';
	import { count, PAGE, pct, PHONE, place, THIN } from '#lib/format.ts';
	import Empty from '#lib/components/Empty.svelte';
	import PlaceBars from '#lib/components/PlaceBars.svelte';
	import RangeDot from '#lib/components/RangeDot.svelte';
	import TierPip from '#lib/components/TierPip.svelte';
	import type { CardRow } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const phone = new MediaQuery(PHONE); // without the charts

	type Key = 'boards' | 'avg_place' | 'top4';
	const COLS: [Key, string][] = [
		['boards', '出现'],
		['avg_place', '平均名次'],
		['top4', '前四']
	];
	let key = $state<Key>('boards');
	let asc = $state(false);
	let q = $state('');
	const tier = $derived(Number(page.url.searchParams.get('tier')) || 0);
	const all = $derived(
		data.list.cards
			.filter((c) => (!tier || c.tier === tier) && (!q.trim() || c.name.includes(q.trim())))
			.sort((a: CardRow, b: CardRow) => (asc ? 1 : -1) * (a[key] - b[key]) || b.boards - a.boards)
	);
	let more = $state(false);
	const rows = $derived(more || q.trim() ? all : all.slice(0, PAGE));
	function sortBy(k: Key) {
		if (key === k) asc = !asc;
		else {
			key = k;
			asc = k === 'avg_place';
		}
	}
	const ariaSort = (k: Key) => (key === k ? (asc ? 'ascending' : 'descending') : undefined);
</script>

<svelte:head><title>卡牌 · {data.site.name}</title></svelte:head>

<section class="head">
	<p class="eyebrow">终局阵容</p>
	<h1>卡牌</h1>
	<p class="sub spaced num">
		<span>{count(data.list.boards)} 局终局阵容</span>
		{#if data.list.builds.length}<span>游戏版本 {data.list.builds.join('、')}</span>{/if}
	</p>
</section>

<div class="controls">
	<input class="field search" type="search" placeholder="搜卡名" aria-label="搜卡名" bind:value={q} />
	<div class="seg" role="group" aria-label="酒馆等级">
		<a class="chip" href="/cards" aria-current={tier === 0 ? 'true' : undefined} data-sveltekit-replacestate>
			全部
		</a>
		{#each [1, 2, 3, 4, 5, 6, 7] as t (t)}
			<a
				class="chip"
				href="/cards?tier={t}"
				aria-current={tier === t ? 'true' : undefined}
				data-sveltekit-replacestate
			>
				{t} 本
			</a>
		{/each}
	</div>
	<label class="sortsel">
		<span class="faint">排序</span>
		<select class="field" bind:value={key} onchange={() => (asc = key === 'avg_place')}>
			{#each COLS as [k, label] (k)}<option value={k}>{label}</option>{/each}
		</select>
	</label>
</div>

{#if data.list.cards.length}
	<div class="panel wrap">
		<table class="ct">
			<thead>
				<tr>
					<th>卡</th>
					{#each COLS as [k, label] (k)}
						<th class="n" aria-sort={ariaSort(k)}>
							<button type="button" onclick={() => sortBy(k)}>
								{label}{#if key === k}<span aria-hidden="true">{asc ? '↑' : '↓'}</span>{/if}
							</button>
						</th>
						{#if k === 'avg_place'}<th class="plot">
								<span>1</span><span title="95% 置信区间：真实的平均名次大概率在这个范围里，局数越少越宽">
									平均名次和可能范围
								</span><span>8</span>
							</th>{/if}
					{/each}
					<th class="dist">分布</th>
				</tr>
			</thead>
			<tbody>
				{#each rows as c (c.name)}
					<tr class:thin={c.boards < THIN}>
						<td class="nm">
							<a href="/cards/{encodeURIComponent(c.name)}">
								<TierPip tier={c.tier} /> <span>{c.name}</span>
							</a>
							{#if c.tribes.length}<span class="tribes">{c.tribes.map((t) => t.zh).join(' ')}</span>{/if}
						</td>
						<td class="n"><b>{c.boards}</b> <span class="faint">{pct(c.share)}</span></td>
						<td class="n strong">{place(c.avg_place)}</td>
						{#if !phone.current}<td class="plot">
								<RangeDot mean={c.avg_place} interval={c.interval} n={c.boards} />
							</td>{/if}
						<td class="n">{pct(c.top4)}</td>
						{#if !phone.current}<td class="dist">
								<PlaceBars places={c.places} mini label="{c.name}所在阵容的名次" />
							</td>{/if}
					</tr>
				{:else}
					<tr><td colspan="6" class="none">没有符合的卡</td></tr>
				{/each}
			</tbody>
		</table>
	</div>
	{#if all.length > rows.length}
		<button type="button" class="btn showall" onclick={() => (more = true)}>显示全部 {all.length}</button>
	{/if}
	<p class="foot-note">出现：终局阵容里有这张卡的对局数 一局只算一次</p>
{:else}
	<div class="panel">
		<Empty title="还没有对局数据" />
	</div>
{/if}

<style>
	.head {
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
	.controls {
		display: flex;
		flex-wrap: wrap;
		gap: 0.6rem 0.9rem;
		align-items: center;
		margin-bottom: 0.8rem;
	}
	.search {
		max-width: 220px;
		padding-block: 0.4rem;
	}
	.seg {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.faint {
		color: var(--color-faint);
		font-size: 12.5px;
	}
	.sortsel {
		display: none;
		align-items: center;
		gap: 0.4rem;
		font-size: 13px;
	}
	.sortsel select {
		width: auto;
		padding: 0.3rem 0.5rem;
	}
	.wrap {
		padding: 0.25rem 0.5rem;
	}
	.ct {
		width: 100%;
		border-collapse: collapse;
		font-size: 14px;
	}
	.ct th {
		font-weight: 500;
		font-size: 12.5px;
		color: var(--color-faint);
		text-align: left;
		padding: 0.6rem 0.6rem 0.5rem;
		border-bottom: 1px solid var(--color-line);
		white-space: nowrap;
	}
	.ct th button {
		all: unset;
		cursor: pointer;
	}
	.ct th button:hover,
	.ct th[aria-sort] button {
		color: var(--color-ink);
	}
	.ct th button:focus-visible {
		outline: 2px solid var(--color-gold);
	}
	.ct td {
		padding: 0.4rem 0.6rem;
		border-bottom: 1px solid var(--color-grid);
		white-space: nowrap;
	}
	.ct tbody tr:last-child td {
		border-bottom: 0;
	}
	.ct tbody tr:hover {
		background: rgb(255 255 255 / 0.025);
	}
	.nm a {
		display: inline-flex;
		align-items: center;
		gap: 0.45rem;
	}
	.nm a:hover span {
		color: var(--color-gold);
	}
	.tribes {
		margin-left: 0.5rem;
		font-size: 12px;
		color: var(--color-faint);
	}
	.n {
		text-align: right !important;
		font-variant-numeric: tabular-nums;
	}
	.strong {
		font-weight: 700;
	}
	.thin .strong,
	.thin .nm span {
		color: var(--color-dim);
	}
	.plot {
		width: 30%;
		min-width: 160px;
	}
	th.plot {
		color: var(--color-faint);
	}
	th.plot span:nth-child(2) {
		display: inline-block;
		width: calc(100% - 2.5rem);
		text-align: center;
	}
	.dist {
		width: 72px;
	}
	.none {
		text-align: center;
		color: var(--color-faint);
		padding: 2rem !important;
	}
	.showall {
		display: flex;
		margin: 0.7rem auto 0;
	}
	.foot-note {
		margin: 0.6rem 0.2rem 0;
		font-size: 12.5px;
		color: var(--color-faint);
		white-space: pre;
	}
	@media (max-width: 860px) {
		.plot,
		.dist,
		.tribes {
			display: none;
		}
		.sortsel {
			display: flex;
		}
		.search {
			max-width: none;
			flex: 1 1 100%;
		}
		.seg {
			flex-wrap: nowrap;
			overflow-x: auto;
			scrollbar-width: none;
			margin: 0 -0.9rem;
			padding: 0 0.9rem;
		}
		.ct th,
		.ct td {
			padding-inline: 0.35rem;
		}
		.wrap {
			padding-inline: 0.3rem;
		}
		h1 {
			font-size: 26px;
		}
	}
</style>
