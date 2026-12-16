<script lang="ts">
	// A stat tile: a label, a value, and an optional line under it.
	let { label, value, sub = '' }: { label: string; value: string | number; sub?: string } = $props();
</script>

<div class="st">
	<div class="l">{label}</div>
	<div class="v">{value}</div>
	{#if sub}<div class="s">{sub}</div>{/if}
</div>

<style>
	.st {
		min-width: 0;
	}
	.l {
		font-size: 12.5px;
		color: var(--color-faint);
	}
	.v {
		font-size: 24px;
		font-weight: 650;
		line-height: 1.25;
		color: var(--color-ink);
	}
	.s {
		font-size: 12.5px;
		color: var(--color-dim);
		font-variant-numeric: tabular-nums;
	}
</style>
