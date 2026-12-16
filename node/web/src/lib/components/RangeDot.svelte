<script lang="ts">
	import { place } from '../format';
	import Tooltip from './Tooltip.svelte';

	// A mean place on the 1..8 axis (1, the best, on the left) with its 95% interval: the width of
	// the line is how little the games so far say. The dashed line is 4.5, an even lobby's mean.
	let {
		mean,
		interval,
		n,
		unit = '局'
	}: { mean: number; interval: [number, number] | null; n: number; unit?: string } = $props();

	let width = $state(0);
	let hover = $state(false);
	const H = 22;
	const pad = 6;
	const x = (p: number) => pad + ((Math.min(8, Math.max(1, p)) - 1) / 7) * (width - 2 * pad);
</script>

<div
	class="rd"
	bind:clientWidth={width}
	role="img"
	aria-label="平均第 {place(mean)} 名，{n} {unit}"
	onpointerenter={() => (hover = true)}
	onpointerleave={() => (hover = false)}
>
	{#if width}
		<svg {width} height={H}>
			<line x1={x(1)} x2={x(8)} y1={H / 2} y2={H / 2} stroke="var(--color-grid)" stroke-width="1" />
			<line
				x1={x(4.5)}
				x2={x(4.5)}
				y1="2"
				y2={H - 2}
				stroke="var(--color-faint)"
				stroke-width="1.5"
				stroke-dasharray="3 3"
			/>
			{#if interval}
				<line
					x1={x(interval[0])}
					x2={x(interval[1])}
					y1={H / 2}
					y2={H / 2}
					stroke="var(--color-series)"
					stroke-opacity="0.45"
					stroke-width="2"
					stroke-linecap="round"
				/>
			{/if}
			<circle
				cx={x(mean)}
				cy={H / 2}
				r="4.5"
				fill="var(--color-series)"
				stroke="var(--color-panel)"
				stroke-width="2"
			/>
		</svg>
		{#if hover}
			<Tooltip x={x(mean)} y={2} {width}>
				平均 <b>{place(mean)}</b>
				{#if interval}区间 {place(Math.max(1, interval[0]), 1)}–{place(Math.min(8, interval[1]), 1)}{/if}
				{n}
				{unit}
			</Tooltip>
		{/if}
	{/if}
</div>

<style>
	.rd {
		position: relative;
		width: 100%;
		min-width: 90px;
		height: 22px;
	}
	svg {
		display: block;
		overflow: visible;
	}
</style>
