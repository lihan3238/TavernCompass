<script lang="ts">
	import { tierText } from '../format';

	// The learned tier of a comp line ("T1", "T1?" while tentative), or how many games it has
	// while there are too few for one; the author's own rating only as a faint aside.
	let {
		tier,
		firm,
		games,
		author = '',
		large = false
	}: { tier: string | null; firm: boolean; games: number; author?: string; large?: boolean } = $props();
</script>

<span class="wrap">
	{#if tier}
		<span
			class="rb"
			class:large
			style:--c="var(--color-{tier.toLowerCase()})"
			title={firm ? `实战评级 ${tier}  ${games} 局` : `初步评级 ${tier}  ${games} 局 对局再多些才定级`}
		>
			<i aria-hidden="true"></i>{tierText(tier, firm)}
		</span>
	{:else}
		<span class="rb thin" class:large title="有效局数不到 15，还没有实战评级">
			数据不足<span class="n">{games} 局</span>
		</span>
		{#if author && !large}<span class="author" title="作者自己写的评级">作者评 {author}</span>{/if}
	{/if}
</span>

<style>
	.wrap {
		display: inline-flex;
		align-items: center;
		gap: 0.5rem;
		flex-wrap: wrap;
		justify-content: flex-end;
	}
	.rb {
		display: inline-flex;
		align-items: center;
		gap: 0.35rem;
		padding: 0.05rem 0.55rem;
		border-radius: 999px;
		border: 1px solid color-mix(in oklab, var(--c) 55%, transparent);
		background: color-mix(in oklab, var(--c) 14%, transparent);
		color: var(--color-ink);
		font-weight: 700;
		font-size: 13px;
		white-space: nowrap;
		font-variant-numeric: tabular-nums;
	}
	.rb i {
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--c);
		box-shadow: 0 0 0 2px var(--color-panel);
	}
	.large {
		font-size: 17px;
		padding: 0.15rem 0.8rem;
	}
	.large i {
		width: 10px;
		height: 10px;
	}
	.thin {
		border: 1px dashed var(--color-axis);
		background: transparent;
		color: var(--color-dim);
		font-weight: 500;
	}
	.n {
		color: var(--color-faint);
		font-variant-numeric: tabular-nums;
	}
	.author {
		font-size: 12.5px;
		color: var(--color-faint);
		white-space: nowrap;
	}
</style>
