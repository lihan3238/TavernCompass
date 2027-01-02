<script lang="ts">
	import { page } from '$app/state';
	import { nm, t, ts } from '#lib/i18n.ts';
	import { pct, place } from '#lib/format.ts';
	import PageHead from '#lib/components/PageHead.svelte';
	import Sample from '#lib/components/Sample.svelte';
	import StatsTable, { type Col } from '#lib/components/StatsTable.svelte';
	import TierPip from '#lib/components/TierPip.svelte';
	import type { CardRow } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	const COLS: Col<CardRow>[] = [
		{ key: 'games', label: t('出现'), text: (c) => String(c.games), note: (c) => pct(c.share) },
		{ key: 'avg_place', label: t('平均名次'), text: (c) => place(c.avg_place) },
		{ key: 'top4', label: t('前四'), text: (c) => pct(c.top4) }
	];
	const tier = $derived(Number(page.url.searchParams.get('tier')) || 0);
	const cards = $derived(data.list.cards);
</script>

<svelte:head><title>{t('卡牌')} · {ts(data.site.name)}</title></svelte:head>

<PageHead title={t('卡牌')}>
	<Sample {...data.list} />
	<span>{t('哪一回合上过场都算，中途卖掉的也算')}</span>
</PageHead>

<StatsTable
	rows={tier ? cards.filter((c) => c.tier === tier) : cards}
	cols={COLS}
	sort="games"
	head={t('卡')}
	search={t('搜卡名')}
	none={cards.length ? t('没有符合的卡') : t('还没有对局数据')}
	label={(name) => t('用过{name}的对局名次', { name })}
>
	{#snippet filter()}
		<div class="seg" role="group" aria-label={t('酒馆等级')}>
			{#each [0, 1, 2, 3, 4, 5, 6, 7] as n (n)}
				<a
					class="chip"
					href={n ? `/cards?tier=${n}` : '/cards'}
					aria-current={tier === n ? 'true' : undefined}
					data-sveltekit-replacestate
				>
					{n ? t('{tier} 本', { tier: n }) : t('全部')}
				</a>
			{/each}
		</div>
	{/snippet}
	{#snippet name(c)}
		<a href="/cards/{encodeURIComponent(c.name)}"><TierPip tier={c.tier} /> <span>{nm(c.name)}</span></a>
		{#if c.tribes.length}<span class="tribes faint">{c.tribes.map((r) => nm(r.zh)).join(' ')}</span>{/if}
	{/snippet}
</StatsTable>

<style>
	a:not(.chip) {
		display: inline-flex;
		align-items: center;
		gap: 0.45rem;
	}
	a:hover span {
		color: var(--color-gold);
	}
	.tribes {
		margin-left: 0.5rem;
		font-size: 12px;
	}
	@media (max-width: 860px) {
		.tribes {
			display: none;
		}
	}
</style>
