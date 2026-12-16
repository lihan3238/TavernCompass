<script lang="ts">
	import { pct, place } from '#lib/format.ts';
	import ChartFrame from '#lib/components/ChartFrame.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import PlaceBars from '#lib/components/PlaceBars.svelte';
	import RangeDot from '#lib/components/RangeDot.svelte';
	import ShareBars from '#lib/components/ShareBars.svelte';
	import Stat from '#lib/components/Stat.svelte';
	import TierPip from '#lib/components/TierPip.svelte';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const c = $derived(data.card);
</script>

<svelte:head><title>{c.name} · {data.site.name}</title></svelte:head>

<nav class="crumb" aria-label="位置">
	<a href="/cards">卡牌</a><span aria-hidden="true">/</span><span>{c.name}</span>
</nav>

<header class="ch">
	<TierPip tier={c.tier} size={38} />
	<div>
		<h1>{c.name}</h1>
		<p class="sub">
			<a class="link" href="/cards?tier={c.tier}">{c.tier} 本</a>
			{#each c.tribes as t (t.key)}<span>{t.zh}</span>{/each}
		</p>
	</div>
</header>

<div class="cols">
	<section class="panel block">
		<h2 class="section-title">终局阵容</h2>
		{#if c.usage}
			<div class="tiles">
				<Stat label="出现" value="{c.usage.boards} 局" sub="占 {pct(c.usage.share)}" />
				<Stat label="平均名次" value={place(c.usage.avg_place)} />
				<Stat label="前四" value={pct(c.usage.top4)} />
			</div>
			<div class="rd">
				<span class="faint">1</span>
				<RangeDot mean={c.usage.avg_place} interval={c.usage.interval} n={c.usage.boards} />
				<span class="faint">8</span>
			</div>
			<div class="chart">
				<ChartFrame title="有它的阵容" note="最终名次">
					<PlaceBars places={c.places} label="终局阵容有{c.name}的对局名次" />
					{#snippet table()}
						<table>
							<thead>
								<tr>
									<th>名次</th>{#each [1, 2, 3, 4, 5, 6, 7, 8] as n (n)}<th>{n}</th>{/each}
								</tr>
							</thead>
							<tbody>
								<tr>
									<td>局</td>{#each c.places as n, i (i)}<td>{n}</td>{/each}
								</tr>
							</tbody>
						</table>
					{/snippet}
				</ChartFrame>
			</div>
		{:else}
			<p class="faint">还没出现在上传的终局阵容里</p>
		{/if}
	</section>

	<section class="panel block">
		<h2 class="section-title">常一起出现</h2>
		{#if c.together.length}
			<p class="faint note">有它的阵容里同场的比例</p>
			<ShareBars rows={c.together} />
		{:else}
			<p class="faint">还没有</p>
		{/if}
	</section>
</div>

<section class="uses">
	<h2 class="section-title">用到它的攻略 <span class="faint num">{c.guides.length}</span></h2>
	{#if c.guides.length}
		<div class="grid">
			{#each c.guides as g (g.id)}<GuideCard {g} role={g.role} />{/each}
		</div>
	{:else}
		<p class="faint">还没有 <a class="link" href="/guides/new">写一篇</a></p>
	{/if}
</section>

<style>
	.crumb {
		display: flex;
		gap: 0.5rem;
		font-size: 13px;
		color: var(--color-faint);
		margin-bottom: 0.6rem;
	}
	.crumb a:hover {
		color: var(--color-ink);
	}
	.ch {
		display: flex;
		align-items: center;
		gap: 0.9rem;
		margin-bottom: 1.2rem;
	}
	h1 {
		margin: 0;
		font-size: 28px;
		font-weight: 750;
		line-height: 1.3;
	}
	.sub {
		margin: 0.1rem 0 0;
		display: flex;
		gap: 0.8rem;
		font-size: 13.5px;
		color: var(--color-dim);
	}
	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: 1rem;
		align-items: start;
	}
	.block {
		padding: 1rem 1.1rem;
	}
	.block h2 {
		margin: 0 0 0.8rem;
	}
	.tiles {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		gap: 1rem;
	}
	.rd {
		display: flex;
		align-items: center;
		gap: 0.5rem;
		margin-top: 0.9rem;
		font-size: 12px;
	}
	.chart {
		margin-top: 1rem;
		padding-top: 0.9rem;
		border-top: 1px solid var(--color-grid);
	}
	.faint {
		color: var(--color-faint);
		font-size: 13px;
		font-weight: 400;
	}
	.note {
		margin: -0.4rem 0 0.7rem;
	}
	.uses {
		margin-top: 1.6rem;
	}
	.uses h2 {
		margin: 0 0 0.8rem;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
		gap: 0.9rem;
	}
	@media (max-width: 860px) {
		.cols {
			grid-template-columns: 1fr;
		}
		.grid {
			grid-template-columns: 1fr;
		}
		h1 {
			font-size: 23px;
		}
	}
</style>
