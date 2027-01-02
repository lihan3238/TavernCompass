<script lang="ts">
	import { untrack } from 'svelte';
	import { nm, t, ts } from '#lib/i18n.ts';
	import { pct, place, THIN } from '#lib/format.ts';
	import Download from '#lib/components/Download.svelte';
	import GuideCard from '#lib/components/GuideCard.svelte';
	import PageHead from '#lib/components/PageHead.svelte';
	import PlaceBars from '#lib/components/PlaceBars.svelte';
	import RangeDot from '#lib/components/RangeDot.svelte';
	import Sample from '#lib/components/Sample.svelte';
	import StatsTable, { type Col } from '#lib/components/StatsTable.svelte';
	import type { Hero } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	const COLS: Col<Hero>[] = [
		{ key: 'avg_place', label: t('平均名次'), text: (h) => place(h.avg_place) },
		{ key: 'top4', label: t('前四'), text: (h) => pct(h.top4) },
		{ key: 'first', label: t('吃鸡'), text: (h) => pct(h.first) },
		{
			key: 'pick_rate',
			label: t('选取率'),
			text: (h) => pct(h.pick_rate),
			title: (h) => (h.offered ? t('出现在可选项里 {n} 次', { n: h.offered }) : '')
		},
		{ key: 'games', label: t('局数'), text: (h) => String(h.games) }
	];
	const MINS = [0, THIN, 20];
	const label = (name: string) => t('{name}的名次', { name });

	const heroes = $derived(data.heroes.heroes);
	const median = $derived.by(() => {
		const g = heroes.map((h) => h.games).sort((a, b) => a - b);
		return g.length ? g[Math.floor(g.length / 2)] : 0;
	});
	// Heroes with a handful of games would fill both ends of the table: hidden once most have more.
	let min = $state(untrack(() => (median >= THIN ? THIN : 0)));
</script>

<svelte:head><title>{ts(data.site.name)} · {t('酒馆战棋攻略与统计')}</title></svelte:head>

<section class="intro panel">
	<div class="pitch">
		<h1>{t('酒馆战棋的流派攻略和真实对局统计')}</h1>
		<p>{t('浮窗：出牌建议、致命提醒、战斗模拟、对手阵容、攻略提示')}</p>
	</div>
	<div class="cta">
		<Download release={data.release} gold other />
		<a class="btn" href="/guides">{t('看流派攻略')}</a>
	</div>
</section>

<PageHead title={t('英雄')} part><Sample {...data.heroes} /></PageHead>

<StatsTable
	rows={heroes.filter((h) => h.games >= min)}
	cols={COLS}
	sort="avg_place"
	head={t('英雄')}
	search={t('搜英雄')}
	none={heroes.length ? t('没有符合的英雄') : t('还没有对局数据')}
	{label}
>
	{#snippet filter()}
		<div class="seg" role="group" aria-label={t('局数')}>
			{#each MINS as m (m)}
				<button type="button" class="chip" aria-pressed={min === m} onclick={() => (min = m)}>
					{m ? t('{n} 局+', { n: m }) : t('全部')}
					<span class="num of">{heroes.filter((h) => h.games >= m).length}</span>
				</button>
			{/each}
		</div>
	{/snippet}
	{#snippet name(h)}{nm(h.name)}{/snippet}
	{#snippet item(h)}
		<div class="r1">
			<b>{nm(h.name)}</b>
			<b class="avg num">{place(h.avg_place)}</b>
			<span class="g num faint">{h.games} {t('局', { n: h.games })}</span>
		</div>
		<RangeDot mean={h.avg_place} interval={h.interval} n={h.games} />
		<div class="r3 num">
			<span>{t('前四')} <b>{pct(h.top4)}</b></span>
			<span>{t('吃鸡')} <b>{pct(h.first)}</b></span>
			<span>{t('选取率')} <b>{pct(h.pick_rate)}</b></span>
			<PlaceBars places={h.places} mini label={label(nm(h.name))} />
		</div>
	{/snippet}
</StatsTable>

{#if data.guides.length}
	<section class="more">
		<div class="mhead">
			<h2 class="section-title">{t('流派攻略')}</h2>
			<a class="link" href="/guides">{t('全部 {n} 篇', { n: data.active })}</a>
		</div>
		<div class="guides">
			{#each data.guides as g (g.id)}<GuideCard {g} />{/each}
		</div>
	</section>
{/if}

<style>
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
	h1 {
		font-size: 22px;
		font-weight: 700;
		letter-spacing: 0.02em;
		color: var(--color-gold);
	}
	.pitch p {
		margin-top: 0.3rem;
		color: var(--color-dim);
		font-size: 14px;
	}
	.cta {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 0.8rem;
	}
	.of {
		opacity: 0.65;
	}
	.r1 {
		display: flex;
		align-items: baseline;
		gap: 0.6rem;
		margin-bottom: 0.15rem;
	}
	.avg {
		margin-left: auto;
	}
	.g {
		font-size: 12.5px;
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
	.more {
		margin-top: 2.25rem;
	}
	.mhead {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.8rem;
	}
	@media (max-width: 860px) {
		h1 {
			font-size: 19px;
		}
	}
</style>
