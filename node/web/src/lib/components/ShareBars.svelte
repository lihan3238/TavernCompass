<script lang="ts">
	import CardChip from './CardChip.svelte';
	import { pct } from '../format';

	// Ranked shares (one series, largest first): a card per row, its bar, its share at the tip.
	let { rows }: { rows: [name: string, tier: number, share: number][] } = $props();
	const top = $derived(Math.max(0.01, ...rows.map((r) => r[2])));
</script>

<ul class="sb">
	{#each rows as [name, tier, share] (name)}
		<li>
			<span class="lab"><CardChip {name} {tier} /></span>
			<span class="track"><i style:width="{(share / top) * 100}%"></i></span>
			<span class="v num">{pct(share)}</span>
		</li>
	{/each}
</ul>

<style>
	.sb {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		grid-template-columns: minmax(0, max-content) minmax(60px, 1fr) 3.2em;
		gap: 0.4rem 0.75rem;
		align-items: center;
	}
	li {
		display: contents;
	}
	.lab {
		min-width: 0;
		overflow: hidden;
	}
	.track {
		height: 10px;
		display: block;
	}
	.track i {
		display: block;
		height: 100%;
		background: var(--color-series);
		border-radius: 0 4px 4px 0;
		min-width: 2px;
	}
	.v {
		text-align: right;
		font-size: 13px;
		color: var(--color-ink);
	}
</style>
