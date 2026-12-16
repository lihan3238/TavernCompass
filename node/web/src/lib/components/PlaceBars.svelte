<script lang="ts">
	import { pct, sum } from '../format';
	import Tooltip from './Tooltip.svelte';

	// Games by final place 1..8. Places 1-4 (top four) in the series gold, 5-8 in the context grey:
	// the split a player reads first. `mini` is the in-row sparkline; the full chart has an axis,
	// a readout per column (hover or focus) and labels only its tallest column.
	let {
		places,
		mini = false,
		label = '名次分布'
	}: { places: number[]; mini?: boolean; label?: string } = $props();

	const total = $derived(sum(places));
	const top = $derived(Math.max(1, ...places));
	const tallest = $derived(places.indexOf(Math.max(...places)));
	const top4 = $derived(total ? sum(places.slice(0, 4)) / total : 0);
	const aria = $derived(
		total ? `${label}：${places.map((n, i) => `第${i + 1}名 ${n}`).join('，')}` : `${label}：没有对局`
	);

	let width = $state(0);
	let hover = $state<number | null>(null);
	const H = 84;
	const AX = 22;
	const slot = $derived(width / 8);
	const bw = $derived(Math.min(24, slot * 0.6));

	function bar(x: number, w: number, h: number, base: number, r: number): string {
		if (h <= 0) return '';
		const rr = Math.min(r, h, w / 2);
		return `M${x},${base}V${base - h + rr}Q${x},${base - h} ${x + rr},${base - h}H${x + w - rr}Q${x + w},${base - h} ${x + w},${base - h + rr}V${base}Z`;
	}
</script>

{#if mini}
	<svg class="mini" width="62" height="20" viewBox="0 0 62 20" role="img" aria-label={aria}>
		<line x1="0" x2="62" y1="19.5" y2="19.5" stroke="var(--color-axis)" />
		{#each places as n, i (i)}
			<path
				d={bar(i * 8, 6, total ? Math.max(n ? 2 : 0, (n / top) * 18) : 0, 19, 1.5)}
				fill={i < 4 ? 'var(--color-series)' : 'var(--color-context)'}
			/>
		{/each}
	</svg>
{:else}
	<div class="full" bind:clientWidth={width}>
		{#if width}
			<svg {width} height={H + AX} role="img" aria-label={aria}>
				<line x1="0" x2={width} y1={H + 0.5} y2={H + 0.5} stroke="var(--color-axis)" />
				{#each places as n, i (i)}
					{@const x = i * slot + (slot - bw) / 2}
					{@const h = (n / top) * (H - 18)}
					<g
						role="button"
						tabindex="0"
						aria-label="第 {i + 1} 名 {n} 局"
						onpointerenter={() => (hover = i)}
						onpointerleave={() => (hover = null)}
						onfocus={() => (hover = i)}
						onblur={() => (hover = null)}
					>
						<rect x={i * slot} y="0" width={slot} height={H + AX} fill="transparent" />
						<path
							d={bar(x, bw, h, H, 4)}
							fill={i < 4 ? 'var(--color-series)' : 'var(--color-context)'}
							opacity={hover === null || hover === i ? 1 : 0.55}
						/>
						<text x={i * slot + slot / 2} y={H + 16} text-anchor="middle" class="tick" class:on={hover === i}>
							{i + 1}
						</text>
						{#if i === tallest && n > 0 && hover === null}
							<text x={i * slot + slot / 2} y={H - h - 6} text-anchor="middle" class="cap">{n}</text>
						{/if}
					</g>
				{/each}
			</svg>
			{#if hover !== null}
				<Tooltip x={hover * slot + slot / 2} y={H - (places[hover] / top) * (H - 18)} {width}>
					第 {hover + 1} 名 <b>{places[hover]}</b> 局 {total ? pct(places[hover] / total) : ''}
				</Tooltip>
			{/if}
		{/if}
	</div>
	<div class="legend">
		<span><i style:background="var(--color-series)"></i>前四 <b>{total ? pct(top4) : '—'}</b></span>
		<span><i style:background="var(--color-context)"></i>五到八</span>
		<span class="n">{total} 局</span>
	</div>
{/if}

<style>
	.mini {
		display: block;
		flex: none;
	}
	.full {
		position: relative;
		width: 100%;
		min-height: 106px;
	}
	svg {
		display: block;
		overflow: visible;
	}
	g[role='button'] {
		cursor: default;
		outline: none;
	}
	g[role='button']:focus-visible path {
		stroke: var(--color-gold);
		stroke-width: 2;
	}
	.tick {
		fill: var(--color-faint);
		font-size: 12px;
		font-variant-numeric: tabular-nums;
	}
	.tick.on {
		fill: var(--color-ink);
		font-weight: 700;
	}
	.cap {
		fill: var(--color-dim);
		font-size: 12px;
		font-variant-numeric: tabular-nums;
	}
	.legend {
		display: flex;
		gap: 1rem;
		align-items: center;
		margin-top: 0.35rem;
		font-size: 12.5px;
		color: var(--color-dim);
	}
	.legend i {
		display: inline-block;
		width: 9px;
		height: 9px;
		border-radius: 2px;
		margin-right: 0.35rem;
		vertical-align: -0.5px;
	}
	.legend b {
		color: var(--color-ink);
		font-variant-numeric: tabular-nums;
	}
	.legend .n {
		margin-left: auto;
		color: var(--color-faint);
		font-variant-numeric: tabular-nums;
	}
</style>
