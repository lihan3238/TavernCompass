<script lang="ts">
	import { signed } from '../format';

	// A line's shrunk rating (places against those alive at the same turn; negative is better) on
	// the fixed tier bands of docs/comp-rating.md. Without a tier the bands stay faint.
	let { delta, tier }: { delta: number; tier: string | null } = $props();

	const BANDS: [string, number, number][] = [
		['T0', -1, -0.5],
		['T1', -0.5, -0.2],
		['T2', -0.2, 0.2],
		['T3', 0.2, 0.5],
		['T4', 0.5, 1]
	];
	let width = $state(0);
	const x = (v: number) => ((Math.max(-1, Math.min(1, v)) + 1) / 2) * width;
	const GAP = 2;
</script>

<div class="dg" bind:clientWidth={width}>
	{#if width}
		<svg {width} height="58" role="img" aria-label="评级 {tier ?? '数据不足'}，{signed(delta)} 名">
			<g transform="translate(0 22)">
				{#each BANDS as [t, a, b], i (t)}
					{@const x0 = x(a) + (i ? GAP / 2 : 0)}
					{@const x1 = x(b) - (i < 4 ? GAP / 2 : 0)}
					<rect
						x={x0}
						y="0"
						width={x1 - x0}
						height="8"
						rx={i === 0 || i === 4 ? 4 : 1}
						fill="var(--color-{t.toLowerCase()})"
						opacity={tier === t ? 1 : tier ? 0.28 : 0.16}
					/>
					<text x={(x0 + x1) / 2} y="26" text-anchor="middle" class="band" class:on={tier === t}>{t}</text>
				{/each}
				<path
					d="M{x(delta) - 6},-9 L{x(delta) + 6},-9 L{x(delta)},-1 Z"
					fill={tier ? 'var(--color-ink)' : 'none'}
					stroke="var(--color-ink)"
					stroke-width="1.5"
					stroke-linejoin="round"
				/>
				<text x={Math.max(18, Math.min(width - 18, x(delta)))} y="-13" text-anchor="middle" class="val">
					{signed(delta)}
				</text>
			</g>
		</svg>
	{/if}
</div>

<style>
	.dg {
		width: 100%;
		min-height: 58px;
	}
	svg {
		display: block;
		overflow: visible;
	}
	.band {
		fill: var(--color-faint);
		font-size: 11.5px;
	}
	.band.on {
		fill: var(--color-ink);
		font-weight: 700;
	}
	.val {
		fill: var(--color-ink);
		font-size: 12.5px;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
	}
</style>
