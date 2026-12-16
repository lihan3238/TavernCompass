<script lang="ts">
	import TierPip from './TierPip.svelte';

	// A shop card: its tier and name, linking to its statistics.
	let {
		name,
		tier,
		big = false,
		hot = false
	}: { name: string; tier: number; big?: boolean; hot?: boolean } = $props();
</script>

<a class="cc" class:big class:hot href="/cards/{encodeURIComponent(name)}">
	<TierPip {tier} size={big ? 20 : 17} />
	<span>{name}</span>
</a>

<style>
	.cc {
		display: inline-flex;
		align-items: center;
		gap: 0.4rem;
		padding: 0.15rem 0.6rem 0.15rem 0.22rem;
		border-radius: 999px;
		border: 1px solid var(--color-line);
		background: rgb(255 255 255 / 0.025);
		font-size: 13.5px;
		line-height: 1.5;
		white-space: nowrap;
		transition:
			border-color 0.15s,
			background 0.15s;
	}
	.cc:hover {
		border-color: var(--color-gold-soft);
		background: var(--color-gold-wash);
	}
	.big {
		font-size: 14.5px;
		padding: 0.25rem 0.75rem 0.25rem 0.28rem;
		background: linear-gradient(180deg, #2a2219, #211b15);
		border-color: #4a3d2c;
	}
	.hot {
		border-color: var(--color-gold-soft);
		color: var(--color-gold);
	}
</style>
