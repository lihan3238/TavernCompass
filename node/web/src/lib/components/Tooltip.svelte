<script lang="ts">
	import type { Snippet } from 'svelte';

	// A chart's readout, placed above a point (x, y in the chart box) and kept inside it.
	let { x, y, width, children }: { x: number; y: number; width: number; children: Snippet } = $props();
	let w = $state(0);
	const left = $derived(Math.max(0, Math.min(x - w / 2, width - w)));
</script>

<div class="tip" role="status" bind:clientWidth={w} style:left="{left}px" style:top="{y}px">
	{@render children()}
</div>

<style>
	.tip {
		position: absolute;
		transform: translateY(calc(-100% - 8px));
		pointer-events: none;
		z-index: 20;
		background: #2a241d;
		border: 1px solid #4d4236;
		border-radius: 8px;
		padding: 0.3rem 0.6rem;
		font-size: 12.5px;
		line-height: 1.5;
		color: var(--color-dim);
		white-space: nowrap;
		box-shadow: 0 8px 24px -8px rgb(0 0 0 / 0.8);
	}
	.tip :global(b) {
		color: var(--color-ink);
		font-weight: 700;
		font-variant-numeric: tabular-nums;
	}
</style>
