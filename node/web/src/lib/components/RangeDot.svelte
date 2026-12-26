<script lang="ts">
	import { place } from '../format';
	import type { Interval } from '../types';
	import Tooltip from './Tooltip.svelte';

	// A mean place on the 1..8 axis (1, the best, on the left) with its 95% interval: the width of
	// the line is how little the games so far say. The dashed line is 4.5, an even lobby's mean.
	let { mean, interval, n }: { mean: number; interval: Interval; n: number } = $props();

	let width = $state(0); // under the pointer; 0: it is elsewhere
	const H = 22;
	const x = (p: number) => ((Math.min(8, Math.max(1, p)) - 1) / 7) * 100;
</script>

<div
	class="rd"
	role="img"
	aria-label="平均第 {place(mean)} 名，{n} 局"
	onpointerenter={(e) => (width = e.currentTarget.clientWidth)}
	onpointerleave={() => (width = 0)}
>
	<svg width="100%" height={H}>
		<line x1="0" x2="100%" y1={H / 2} y2={H / 2} stroke="var(--color-grid)" stroke-width="1" />
		<line
			x1="50%"
			x2="50%"
			y1="2"
			y2={H - 2}
			stroke="var(--color-faint)"
			stroke-width="1.5"
			stroke-dasharray="3 3"
		/>
		<line
			x1="{x(interval[0])}%"
			x2="{x(interval[1])}%"
			y1={H / 2}
			y2={H / 2}
			stroke="var(--color-series)"
			stroke-opacity="0.45"
			stroke-width="2"
			stroke-linecap="round"
		/>
		<circle
			cx="{x(mean)}%"
			cy={H / 2}
			r="4.5"
			fill="var(--color-series)"
			stroke="var(--color-panel)"
			stroke-width="2"
		/>
	</svg>
	{#if width}
		<Tooltip x={(x(mean) / 100) * width} y={2} {width}>
			平均 <b>{place(mean)}</b>
			区间 {place(Math.max(1, interval[0]), 1)}–{place(Math.min(8, interval[1]), 1)}
			{n} 局
		</Tooltip>
	{/if}
</div>

<style>
	.rd {
		position: relative;
		margin: 0 6px;
		min-width: 78px;
		height: 22px;
	}
	svg {
		display: block;
		overflow: visible;
	}
</style>
