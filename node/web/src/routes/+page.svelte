<script lang="ts">
	import { untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { count, PAGE, PAGE_PHONE, pct, PHONE, place, THIN } from '#lib/format.ts';
	import Download from '#lib/components/Download.svelte';
	import Empty from '#lib/components/Empty.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import PlaceBars from '#lib/components/PlaceBars.svelte';
	import RangeDot from '#lib/components/RangeDot.svelte';
	import Stat from '#lib/components/Stat.svelte';
	import type { Hero } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	type Key = 'avg_place' | 'top4' | 'first' | 'pick_rate' | 'games';
	const COLS: [Key, string][] = [
		['avg_place', '平均名次'],
		['top4', '前四'],
		['first', '吃鸡'],
		['pick_rate', '选取率'],
		['games', '局数']
	];
	const MINS = [0, THIN, 20];
	const phone = new MediaQuery(PHONE);

	let key = $state<Key>('avg_place');
	let asc = $state(true);
	let q = $state('');

	const heroes = $derived(data.heroes.heroes);
	const median = $derived.by(() => {
		const g = heroes.map((h) => h.games).sort((a, b) => a - b);
		return g.length ? g[Math.floor(g.length / 2)] : 0;
	});
	// Heroes with a handful of games would fill both ends of the table: hidden once most have more.
	let min = $state(untrack(() => (median >= THIN ? THIN : 0)));
	const value = (h: Hero, k: Key) => h[k] ?? -1;
	const all = $derived(
		heroes
			.filter((h) => h.games >= min && (!q || h.name.includes(q.trim())))
			.sort((a, b) => (asc ? 1 : -1) * (value(a, key) - value(b, key)) || b.games - a.games)
	);
	let more = $state(false);
	const rows = $derived(more || q.trim() ? all : all.slice(0, phone.current ? PAGE_PHONE : PAGE));

	function sortBy(k: Key) {
		if (key === k) asc = !asc;
		else {
			key = k;
			asc = k === 'avg_place';
		}
	}
	const ariaSort = (k: Key) => (key === k ? (asc ? 'ascending' : 'descending') : undefined);
</script>

<svelte:head><title>{data.site.name} · 酒馆战棋攻略与统计</title></svelte:head>

<section class="intro panel">
	<div class="pitch">
		<h1>酒馆战棋的流派攻略和真实对局统计</h1>
		<ul class="dots">
			<li>攻略由玩家来写、互相改进，评级看走这个流派的人实际打到第几名</li>
			<li>英雄和卡牌的名次统计，来自玩家用酒馆罗盘浮窗匿名上传的国服对局</li>
			<li>
				数据不归任何公司：每条都带发布者的数字签名，谁转手都改不了，每个社区站和浮窗都存着一份 <a
					class="link"
					href="/nodes"
				>
					详细
				</a>
			</li>
		</ul>
	</div>
	<div class="cta">
		<Download release={data.release} gold />
		<a class="btn" href="/guides">看流派攻略</a>
		<p class="faint">浮窗：致命提醒、战斗模拟、对手阵容、攻略提示<br />Windows 版 免费开源</p>
	</div>
</section>

<section class="head">
	<div>
		<p class="eyebrow">社区统计</p>
		<h2 class="h1">英雄</h2>
		{#if data.heroes.builds.length > 1}
			<p class="src spaced num">
				<span>新版本的对局还少</span><span>也算上了之前 {data.heroes.builds.length - 1} 个版本</span>
			</p>
		{/if}
	</div>
	<div class="tiles panel">
		<Stat
			label="对局"
			value={count(data.heroes.games)}
			sub={data.heroes.builds.length ? `游戏版本 ${data.heroes.builds.join('、')}` : ''}
		/>
		<Stat label="英雄" value={heroes.length} sub={heroes.length ? `中位数 ${median} 局` : ''} />
		<Stat
			label="攻略"
			value={data.active}
			sub={data.site.totals.peers ? `和 ${data.site.totals.peers} 个社区站同步` : ''}
		/>
	</div>
</section>

{#if heroes.length}
	<div class="controls">
		<input class="field search" type="search" placeholder="搜英雄" bind:value={q} aria-label="搜英雄" />
		<div class="seg" role="group" aria-label="局数">
			{#each MINS as m (m)}
				<button type="button" class="chip" aria-pressed={min === m} onclick={() => (min = m)}>
					{m ? `${m} 局+` : '全部'}
					<span class="num faint">{heroes.filter((h) => h.games >= m).length}</span>
				</button>
			{/each}
		</div>
		<label class="sortsel">
			<span class="faint">排序</span>
			<select class="field" bind:value={key} onchange={() => (asc = key === 'avg_place')}>
				{#each COLS as [k, label] (k)}<option value={k}>{label}</option>{/each}
			</select>
		</label>
		{#if median < THIN}<span class="honest">多数英雄不到 {THIN} 局</span>{/if}
	</div>

	<div class="panel tablewrap">
		{#if phone.current}
			<p class="key spaced">
				<span>圆点 平均名次</span><span>横线 可能范围</span><span>左 1 右 8</span><span>虚线 4.5</span>
			</p>
			<ul class="hl">
				{#each rows as h (h.id)}
					<li class:thin={h.games < THIN}>
						<div class="r1">
							<span class="nm">{h.name}</span>
							<span class="avg num">{place(h.avg_place)}</span>
							<span class="g num">{h.games} 局</span>
						</div>
						<RangeDot mean={h.avg_place} interval={h.interval} n={h.games} />
						<div class="r3 num">
							<span>前四 <b>{pct(h.top4)}</b></span>
							<span>吃鸡 <b>{pct(h.first)}</b></span>
							<span>选取率 <b>{pct(h.pick_rate)}</b></span>
							<PlaceBars places={h.places} mini label="{h.name}的名次" />
						</div>
					</li>
				{:else}
					<li class="none">没有符合的英雄</li>
				{/each}
			</ul>
		{:else}
			<table class="ht">
				<thead>
					<tr>
						<th class="name">英雄</th>
						{#each COLS as [k, label] (k)}
							<th class="n" aria-sort={ariaSort(k)} class:wide={k === 'avg_place'}>
								<button type="button" onclick={() => sortBy(k)}>
									{label}{#if key === k}<span aria-hidden="true">{asc ? '↑' : '↓'}</span>{/if}
								</button>
							</th>
							{#if k === 'avg_place'}
								<th class="plot">
									<span class="faint">1</span><span
										class="faint"
										title="95% 置信区间：真实的平均名次大概率在这个范围里，局数越少越宽"
									>
										平均名次和可能范围
									</span><span class="faint"> 8 </span>
								</th>
								<th class="dist">分布</th>
							{/if}
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each rows as h (h.id)}
						<tr class:thin={h.games < THIN}>
							<td class="name">{h.name}</td>
							<td class="n strong">{place(h.avg_place)}</td>
							<td class="plot"><RangeDot mean={h.avg_place} interval={h.interval} n={h.games} /></td>
							<td class="dist"><PlaceBars places={h.places} mini label="{h.name}的名次" /></td>
							<td class="n">{pct(h.top4)}</td>
							<td class="n">{pct(h.first)}</td>
							<td class="n" title={h.offered ? `出现在选项里 ${h.offered} 次` : ''}>{pct(h.pick_rate)}</td>
							<td class="n dim">{h.games}</td>
						</tr>
					{:else}
						<tr><td colspan="8" class="none">没有符合的英雄</td></tr>
					{/each}
				</tbody>
			</table>
		{/if}
	</div>
	{#if all.length > rows.length}
		<button type="button" class="btn showall" onclick={() => (more = true)}>显示全部 {all.length}</button>
	{/if}
	<p class="foot-note">
		名次：一局 8 个英雄都算，上传的人出局时还活着的几家按剩下的名次平均
		选取率：英雄出现在可选项里时被选的比例，不算没解锁的 同一局不会重复计算
	</p>
{:else}
	<div class="panel">
		<Empty title="还没有对局数据">
			装上酒馆罗盘浮窗，开着上传（默认开），你打的对局就会算进这里 <a class="link" href="/nodes">
				怎么连上本站
			</a>
		</Empty>
	</div>
{/if}

{#if data.guides.length}
	<section class="more">
		<div class="mhead">
			<h2 class="section-title">流派攻略</h2>
			<a class="link" href="/guides">全部 {data.active} 篇</a>
		</div>
		<div class="grid">
			{#each data.guides as g (g.id)}<GuideCard {g} />{/each}
		</div>
	</section>
{/if}

<style>
	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		justify-content: space-between;
		gap: 1rem 2rem;
		margin-bottom: 1.25rem;
	}
	.intro {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 1rem 2rem;
		padding: 1.1rem 1.4rem;
		margin-bottom: 1.75rem;
	}
	.pitch {
		flex: 1 1 520px;
		min-width: 0;
	}
	.intro h1 {
		margin: 0 0 0.4rem;
		font-size: 22px;
		font-weight: 700;
		letter-spacing: 0.02em;
		color: var(--color-gold);
	}
	.intro ul {
		margin: 0;
		display: grid;
		gap: 0.2rem;
		color: var(--color-dim);
		font-size: 14px;
	}
	.cta {
		flex: 0 1 340px;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
	}
	.cta p {
		flex-basis: 100%;
		margin: 0.1rem 0 0;
		font-size: 12.5px;
	}
	.h1 {
		margin: 0.1rem 0 0.2rem;
		font-size: 30px;
		font-weight: 750;
		letter-spacing: 0.04em;
	}
	.src {
		margin: 0;
		color: var(--color-dim);
		font-size: 13.5px;
	}
	.tiles {
		display: grid;
		grid-template-columns: repeat(3, minmax(90px, auto));
		gap: 1.5rem;
		padding: 0.8rem 1.2rem;
	}
	.controls {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem 0.9rem;
		margin-bottom: 0.8rem;
	}
	.search {
		max-width: 220px;
		padding-block: 0.4rem;
	}
	.seg {
		display: flex;
		gap: 0.35rem;
	}
	.faint {
		color: var(--color-faint);
	}
	.chip[aria-pressed='true'] .faint {
		color: inherit;
		opacity: 0.7;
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
	.honest {
		font-size: 12.5px;
		color: var(--color-dim);
		border-left: 2px solid var(--color-gold-soft);
		padding-left: 0.6rem;
		white-space: pre;
	}
	.tablewrap {
		padding: 0.25rem 0.5rem;
		overflow: hidden;
	}
	.ht {
		width: 100%;
		border-collapse: collapse;
		font-size: 14px;
	}
	.ht th {
		font-weight: 500;
		font-size: 12.5px;
		color: var(--color-faint);
		text-align: left;
		padding: 0.6rem 0.6rem 0.5rem;
		border-bottom: 1px solid var(--color-line);
		white-space: nowrap;
	}
	.ht th button {
		all: unset;
		cursor: pointer;
		display: inline-flex;
		gap: 0.2rem;
	}
	.ht th button:hover,
	.ht th[aria-sort] button {
		color: var(--color-ink);
	}
	.ht th button:focus-visible {
		outline: 2px solid var(--color-gold);
		outline-offset: 2px;
	}
	.ht td {
		padding: 0.45rem 0.6rem;
		border-bottom: 1px solid var(--color-grid);
		white-space: nowrap;
	}
	.ht tbody tr:last-child td {
		border-bottom: 0;
	}
	.ht tbody tr:hover {
		background: rgb(255 255 255 / 0.025);
	}
	.n {
		text-align: right !important;
		font-variant-numeric: tabular-nums;
	}
	.strong {
		font-weight: 700;
	}
	.dim {
		color: var(--color-dim);
	}
	.thin .strong,
	.thin .name {
		color: var(--color-dim);
	}
	.plot {
		width: 34%;
		min-width: 180px;
	}
	th.plot {
		display: table-cell;
	}
	th.plot span {
		margin-right: 0.5rem;
	}
	th.plot {
		text-align: left;
	}
	th.plot span:nth-child(2) {
		display: inline-block;
		width: calc(100% - 3.5rem);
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
	.key {
		padding: 0.5rem 0.5rem 0;
		font-size: 12.5px;
		color: var(--color-faint);
	}
	.showall {
		display: flex;
		margin: 0.7rem auto 0;
	}
	.foot-note {
		margin: 0.6rem 0.2rem 0;
		font-size: 12.5px;
		color: var(--color-faint);
	}
	.more {
		margin-top: 2.25rem;
	}
	.mhead {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.8rem;
	}
	.mhead h2 {
		margin: 0;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
		gap: 0.9rem;
	}
	@media (max-width: 860px) {
		.hl li {
			padding: 0.7rem 0.5rem 0.6rem;
			border-bottom: 1px solid var(--color-grid);
		}
		.hl li:last-child {
			border-bottom: 0;
		}
		.r1 {
			display: flex;
			align-items: baseline;
			gap: 0.6rem;
			margin-bottom: 0.15rem;
		}
		.nm {
			font-weight: 600;
		}
		.thin .nm,
		.thin .avg {
			color: var(--color-dim);
		}
		.avg {
			margin-left: auto;
			font-weight: 700;
		}
		.g {
			font-size: 12.5px;
			color: var(--color-faint);
			min-width: 3.2em;
			text-align: right;
		}
		.r3 {
			display: flex;
			align-items: center;
			gap: 0.9rem;
			margin-top: 0.2rem;
			font-size: 12.5px;
			color: var(--color-dim);
		}
		.r3 b {
			color: var(--color-ink);
			font-weight: 600;
		}
		.r3 :global(svg) {
			margin-left: auto;
		}
		.sortsel {
			display: flex;
		}
		.search {
			max-width: none;
			flex: 1 1 100%;
		}
		.honest {
			white-space: normal;
		}
		.grid {
			grid-template-columns: 1fr;
		}
		.tiles {
			width: 100%;
			gap: 1rem;
			grid-template-columns: repeat(3, 1fr);
		}
		.h1 {
			font-size: 26px;
		}
		.intro h1 {
			font-size: 19px;
		}
	}
</style>
