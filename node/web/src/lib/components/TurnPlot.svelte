<script lang="ts">
	import type { TurnRow } from '../types';
	import { signed } from '../format';
	import Tooltip from './Tooltip.svelte';

	// Players who took up the comp at each landmark turn: their mean place against everyone alive at
	// that turn (left of 0 is better), with a 95% interval. Rows without players stay empty.
	let { rows }: { rows: TurnRow[] } = $props();

	let width = $state(0);
	let hover = $state<number | null>(null);
	const LW = 52;
	const NW = 46;
	const RH = 30;
	const D = 3;
	const H = $derived(rows.length * RH + 26);
	const x = (v: number) => LW + ((Math.max(-D, Math.min(D, v)) + D) / (2 * D)) * (width - LW - NW);
	const tone = (m: number) =>
		m <= -0.2 ? 'var(--color-t0)' : m >= 0.2 ? 'var(--color-t4)' : 'var(--color-t2)';
</script>

<div class="tp" bind:clientWidth={width}>
	{#if width}
		<svg {width} height={H} role="img" aria-label="各回合走上这个流派的人，比同回合在走攻略的人好多少名">
			{#each [-2, -1, 0, 1, 2] as t (t)}
				<line
					x1={x(t)}
					x2={x(t)}
					y1="0"
					y2={rows.length * RH}
					stroke={t === 0 ? 'var(--color-faint)' : 'var(--color-grid)'}
					stroke-width={t === 0 ? 1.5 : 1}
					stroke-dasharray={t === 0 ? '6 4' : undefined}
				/>
			{/each}
			{#each rows as r, i (r.turn)}
				{@const cy = i * RH + RH / 2}
				<g
					role="button"
					tabindex="0"
					aria-label="第 {r.turn} 回合 {r.games} 人 {r.mean == null ? '' : signed(r.mean) + ' 名'}"
					onpointerenter={() => (hover = i)}
					onpointerleave={() => (hover = null)}
					onfocus={() => (hover = i)}
					onblur={() => (hover = null)}
				>
					<rect
						x="0"
						y={i * RH}
						{width}
						height={RH}
						fill={hover === i ? 'rgb(255 255 255 / 0.03)' : 'transparent'}
					/>
					<text x="0" y={cy + 4} class="lab">{r.turn} 回合</text>
					{#if r.mean != null}
						{#if r.interval}
							<line
								x1={x(r.interval[0])}
								x2={x(r.interval[1])}
								y1={cy}
								y2={cy}
								stroke={tone(r.mean)}
								stroke-opacity="0.45"
								stroke-width="2"
								stroke-linecap="round"
							/>
						{/if}
						<circle
							cx={x(r.mean)}
							{cy}
							r="5"
							fill={tone(r.mean)}
							stroke="var(--color-panel)"
							stroke-width="2"
						/>
					{/if}
					<text x={width} y={cy + 4} text-anchor="end" class="n" class:zero={!r.games}>{r.games} 人</text>
				</g>
			{/each}
			{#each [-2, 0, 2] as t (t)}
				<text x={x(t)} y={rows.length * RH + 16} text-anchor="middle" class="tick">{signed(t, 0)}</text>
			{/each}
			<text x={LW} y={rows.length * RH + 16} class="tick end">更好</text>
			<text x={width - NW} y={rows.length * RH + 16} text-anchor="end" class="tick end">更差</text>
		</svg>
		{#if hover !== null && rows[hover].mean != null}
			{@const r = rows[hover]}
			<Tooltip x={x(r.mean ?? 0)} y={hover * RH + 4} {width}>
				第 {r.turn} 回合 {r.games} 人 <b>{signed(r.mean)}</b> 名
				{#if r.interval}区间 {signed(r.interval[0], 1)} 到 {signed(r.interval[1], 1)}{/if}
			</Tooltip>
		{/if}
	{/if}
</div>

<style>
	.tp {
		position: relative;
		width: 100%;
		min-height: 140px;
	}
	svg {
		display: block;
		overflow: visible;
	}
	g[role='button'] {
		outline: none;
	}
	g[role='button']:focus-visible rect {
		stroke: var(--color-gold);
	}
	.lab {
		fill: var(--color-dim);
		font-size: 12.5px;
	}
	.n {
		fill: var(--color-dim);
		font-size: 12.5px;
		font-variant-numeric: tabular-nums;
	}
	.n.zero {
		fill: var(--color-faint);
	}
	.tick {
		fill: var(--color-faint);
		font-size: 11.5px;
		font-variant-numeric: tabular-nums;
	}
	.end {
		font-size: 11px;
	}
</style>
