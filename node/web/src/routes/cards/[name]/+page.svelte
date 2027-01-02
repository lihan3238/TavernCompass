<script lang="ts">
	import { nm, t, ts } from '#lib/i18n.ts';
	import { pct, place } from '#lib/format.ts';
	import Crumb from '#lib/components/Crumb.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import PlaceChart from '#lib/components/PlaceChart.svelte';
	import RangeDot from '#lib/components/RangeDot.svelte';
	import ShareBars from '#lib/components/ShareBars.svelte';
	import Stat from '#lib/components/Stat.svelte';
	import TierPip from '#lib/components/TierPip.svelte';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const c = $derived(data.card);
</script>

<svelte:head><title>{nm(c.name)} · {ts(data.site.name)}</title></svelte:head>

<Crumb href="/cards" list={t('卡牌')} name={nm(c.name)} />

<header class="ch">
	<TierPip tier={c.tier} size={38} />
	<div>
		<h1>{nm(c.name)}</h1>
		<p class="sub">
			<a class="link" href="/cards?tier={c.tier}">{t('{tier} 本', { tier: c.tier })}</a>
			{#each c.tribes as r (r.key)}<span>{nm(r.zh)}</span>{/each}
		</p>
	</div>
</header>

<div class="cols">
	<section class="panel block">
		<h2 class="section-title">{t('上过场的对局')}</h2>
		{#if c.usage}
			{@const use = c.usage}
			<div class="tiles">
				<Stat
					label={t('出现')}
					value={t('{n} 局', { n: use.games })}
					sub={t('占 {share}', { share: pct(use.share) })}
				/>
				<Stat label={t('平均名次')} value={place(use.avg_place)} />
				<Stat label={t('前四')} value={pct(use.top4)} />
			</div>
			<div class="rd">
				<span class="faint">1</span>
				<RangeDot mean={use.avg_place} interval={use.interval} n={use.games} />
				<span class="faint">8</span>
			</div>
			<div class="chart">
				<PlaceChart
					title={t('用过它的对局')}
					label={t('用过{name}的对局名次', { name: nm(c.name) })}
					unit={t('局', { n: 0 })}
					places={use.places}
				/>
			</div>
		{:else}
			<p class="faint">{c.spell ? t('法术不上场，没有统计') : t('上传的对局里还没人用过')}</p>
		{/if}
	</section>

	<section class="panel block">
		<h2 class="section-title">{t('常一起出现')}</h2>
		{#if c.together.length}
			<ShareBars rows={c.together} />
		{:else}
			<p class="faint">{t('还没有')}</p>
		{/if}
	</section>
</div>

<section class="uses">
	<h2 class="section-title">{t('用到它的攻略')} <span class="faint num">{c.guides.length}</span></h2>
	{#if c.guides.length}
		<div class="guides">
			{#each c.guides as g (g.id)}<GuideCard {g} role={g.role} />{/each}
		</div>
	{:else}
		<p class="faint">{t('还没有')} <a class="link" href="/guides/new">{t('写一篇')}</a></p>
	{/if}
</section>

<style>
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
	.uses {
		margin-top: 1.6rem;
	}
	.uses h2 {
		margin: 0 0 0.8rem;
	}
	@media (max-width: 860px) {
		.cols {
			grid-template-columns: 1fr;
		}
		h1 {
			font-size: 23px;
		}
	}
</style>
