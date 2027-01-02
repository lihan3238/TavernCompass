<script lang="ts">
	import { nm, t } from '#lib/i18n.ts';
	import type { Card, Lists } from '#lib/types.ts';
	import CardChip from './CardChip.svelte';
	import FinalBoard from './FinalBoard.svelte';

	// The cards of a guide, on its page and while it is written. The final board says which are core; only a guide
	// without one, or with a core card that is not on it, lists them apart.
	let { lists, aside }: { lists: Lists; aside: string[] } = $props();
	const apart = $derived(lists.core.some(([name]) => !lists.board.some((p) => p.core && p.card[0] === name)));
</script>

{#snippet cards(title: string, of: Card[], big = false)}
	{#if of.length}
		<h3>{title}</h3>
		<div class="chips">
			{#each of as [name, tier], i (i)}<CardChip {name} {tier} {big} />{/each}
		</div>
	{/if}
{/snippet}
{#snippet names(title: string, of: string[])}
	{#if of.length}
		<h3>{title}</h3>
		<div class="chips">
			{#each of as name, i (i)}<span class="chip">{nm(name)}</span>{/each}
		</div>
	{/if}
{/snippet}

{#if apart}{@render cards(t('核心'), lists.core, true)}{/if}
{#if lists.board.length}
	<h3>{t('成型阵容')} <span class="faint">{t('金色是核心')}</span></h3>
	<FinalBoard places={lists.board} note={aside} />
{/if}
{@render cards(t('辅助'), lists.extra)}
{@render cards(t('过渡'), lists.early)}
{@render names(t('时空扭曲'), lists.picks)}
{@render names(t('英雄'), lists.heroes)}

<style>
	h3 {
		margin: 0.9rem 0 0.4rem;
		font-size: 13.5px;
		font-weight: 600;
		color: var(--color-dim);
	}
	h3 .faint {
		margin-left: 0.3rem;
		font-size: 12.5px;
	}
	.chip {
		color: var(--color-ink);
	}
</style>
