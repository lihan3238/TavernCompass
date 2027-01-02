<script lang="ts">
	import type { GuideSummary } from '../types';
	import { pct, sum } from '../format';
	import { authorName, guideName, nm, t, ts } from '#lib/i18n.ts';
	import CardChip from './CardChip.svelte';
	import PlaceBars from './PlaceBars.svelte';
	import RatingBadge from './RatingBadge.svelte';

	let { g, role = '' }: { g: GuideSummary; role?: string } = $props();
	const followers = $derived(sum(g.places));
</script>

<article class="gc panel" class:retired={g.status === 'retired'}>
	<header>
		<h3><a href="/guides/{g.id}" class="stretch">{guideName(g.id, g.name)}</a></h3>
		<RatingBadge tier={g.tier} n={g.n_eff} />
	</header>
	<p class="meta">
		{#each g.tribes as r (r.key)}<span class="tribe">{nm(r.zh)}</span>{:else}<span class="tribe">
				{t('中立')}
			</span>{/each}
		<span>{authorName(g.author)}</span>
		{#if g.likes}<span class="num" title={t('点赞')}>♥ {g.likes}</span>{/if}
		{#if g.versions > 1}<span class="num">{t('{n} 版', { n: g.versions })}</span>{/if}
		{#if role}<span class="role">
				{role === 'core' ? t('核心') : role === 'early' ? t('过渡') : t('辅助')}
			</span>{/if}
		{#if g.status === 'retired'}<span class="gone">{ts(g.why)}</span>{/if}
	</p>
	<div class="cards">
		{#each g.core as [name, tier], i (i)}<CardChip {name} {tier} />{/each}
	</div>
	<footer>
		<PlaceBars places={g.places} mini label={t('走这个流派的人的名次')} />
		{#if followers}
			<span class="num"><b>{followers}</b> {t('人', { n: followers })}</span>
			<span class="num">{t('前四')} <b>{pct(sum(g.places.slice(0, 4)) / followers)}</b></span>
		{:else}
			<span class="faint">{t('还没人走过')}</span>
		{/if}
	</footer>
</article>

<style>
	.gc {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: 0.55rem;
		padding: 0.9rem 1rem 0.8rem;
		transition:
			border-color 0.15s,
			transform 0.15s;
	}
	.gc:hover {
		border-color: #5a4a35;
	}
	.retired {
		opacity: 0.62;
	}
	header {
		display: flex;
		align-items: flex-start;
		justify-content: space-between;
		gap: 0.75rem;
	}
	h3 {
		margin: 0;
		font-size: 16.5px;
		font-weight: 700;
		line-height: 1.4;
	}
	.stretch::after {
		content: '';
		position: absolute;
		inset: 0;
		border-radius: inherit;
	}
	.gc:hover h3 {
		color: var(--color-gold);
	}
	.meta {
		margin: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 0.2rem 0.75rem;
		font-size: 13px;
		color: var(--color-dim);
	}
	.tribe {
		color: var(--color-ink);
	}
	.role {
		color: var(--color-gold);
	}
	.gone {
		color: var(--color-alert);
	}
	.cards {
		position: relative;
		z-index: 1;
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		width: fit-content;
	}
	footer {
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 0.25rem 0.85rem;
		padding-top: 0.55rem;
		margin-top: auto;
		border-top: 1px solid var(--color-grid);
		font-size: 12.5px;
		color: var(--color-dim);
	}
	footer b {
		color: var(--color-ink);
		font-weight: 600;
	}
	.faint {
		color: var(--color-faint);
	}
</style>
