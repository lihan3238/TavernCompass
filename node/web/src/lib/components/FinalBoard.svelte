<script lang="ts">
	import { nm, t } from '#lib/i18n.ts';
	import type { Card, Place } from '#lib/types.ts';
	import TierPip from './TierPip.svelte';

	// The final board place by place: the card each waits for, what holds the place until then, and the
	// time-warped ones that are better but come by luck.
	let { places, note = [] }: { places: Place[]; note?: string[] } = $props();
</script>

{#snippet card([name, tier]: Card)}
	<a href="/cards/{encodeURIComponent(name)}"><TierPip {tier} size={17} /><span>{nm(name)}</span></a>
{/snippet}

<ol>
	{#each places as p, i (i)}
		<li class:core={p.core}>
			<span class="main">
				{@render card(p.card)}
				{#if p.times > 1}<b class="num">×{p.times}</b>{/if}
			</span>
			{#if p.until.length}
				<span class="other">
					<span class="how">{t('先用')}</span>
					{#each p.until as c (c[0])}{@render card(c)}{/each}
				</span>
			{/if}
			{#if p.luck.length}
				<span class="other">
					<span class="how">{t('更好，看运气')}</span>
					{#each p.luck as c (c[0])}<span>{nm(c[0])}</span>{/each}
				</span>
			{/if}
		</li>
	{/each}
</ol>
{#if note.length}<p>{note.join(t('；'))}</p>{/if}

<style>
	ol {
		list-style: none;
		margin: 0;
		padding: 0;
		border: 1px solid var(--color-line);
		border-radius: 8px;
	}
	li {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.2rem 1.1rem;
		padding: 0.4rem 0.7rem;
		font-size: 14px;
	}
	li + li {
		border-top: 1px solid var(--color-grid);
	}
	.main,
	.other {
		display: inline-flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.2rem 0.6rem;
	}
	.core .main {
		font-weight: 650;
		color: var(--color-gold);
	}
	.main b {
		color: var(--color-ink);
	}
	.other {
		font-size: 13px;
		color: var(--color-dim);
	}
	.how {
		color: var(--color-faint);
	}
	a {
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
	}
	a:hover span {
		text-decoration: underline;
	}
	p {
		margin: 0.5rem 0 0;
		font-size: 13px;
		color: var(--color-dim);
	}
</style>
