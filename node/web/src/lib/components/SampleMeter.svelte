<script lang="ts">
	// Effective games against the two thresholds of docs/comp-rating.md: 15 for a tentative tier,
	// 50 for a firm one.
	let { n }: { n: number } = $props();
	const MAX = 50;
	const PRELIM = 15;
	const fill = $derived(Math.min(1, n / MAX));
	const goal = $derived(n < PRELIM ? PRELIM : n < MAX ? MAX : 0);
	// Rounded down: 14.6 shown as 15 would read as enough for a tier it does not have yet.
	const shown = $derived(n < 10 ? (Math.floor(n * 10) / 10).toFixed(1) : String(Math.floor(n)));
</script>

<div class="sm">
	<div class="row">
		<span title="按时间折算的局数：两周前的一局算半局">有效局数</span>
		<span class="v">
			<b>{shown}</b>{#if goal}<span class="of">/ {goal}</span>{/if}<span class="of"> 局 </span>
		</span>
	</div>
	<div
		class="track"
		role="meter"
		aria-valuemin="0"
		aria-valuemax={MAX}
		aria-valuenow={Math.min(n, MAX)}
		aria-label="有效局数"
	>
		<div class="bar" style:width="{fill * 100}%"></div>
		<i style:left="{(PRELIM / MAX) * 100}%" title="15 局：初步评级"></i>
	</div>
	<div class="row marks">
		<span style:left="{(PRELIM / MAX) * 100}%">初步</span>
		<span style:left="100%">定级</span>
	</div>
</div>

<style>
	.sm {
		font-size: 12.5px;
		color: var(--color-dim);
	}
	.row {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}
	.v {
		font-variant-numeric: tabular-nums;
	}
	.of {
		margin-left: 0.3em;
	}
	.v b {
		color: var(--color-ink);
		font-size: 14px;
	}
	.track {
		position: relative;
		height: 6px;
		margin-top: 0.3rem;
		border-radius: 999px;
		background: rgb(200 146 47 / 0.18);
	}
	.bar {
		height: 100%;
		border-radius: 999px;
		background: var(--color-series);
		min-width: 3px;
	}
	.track i {
		position: absolute;
		top: -3px;
		width: 2px;
		height: 12px;
		background: var(--color-panel);
		transform: translateX(-1px);
	}
	.marks {
		position: relative;
		height: 1.2em;
		margin-top: 0.2rem;
		font-size: 11px;
		color: var(--color-faint);
	}
	.marks span {
		position: absolute;
		white-space: nowrap;
		transform: translateX(-50%);
	}
	.marks span:last-child {
		transform: translateX(-100%);
	}
</style>
