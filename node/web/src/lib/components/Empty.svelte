<script lang="ts">
	import type { Snippet } from 'svelte';

	let { title, children }: { title: string; children?: Snippet } = $props();
</script>

<div class="em">
	<svg width="44" height="44" viewBox="0 0 32 32" aria-hidden="true">
		<circle cx="16" cy="16" r="14" fill="none" stroke="var(--color-axis)" stroke-width="1.5" />
		<path d="M16 6 18.4 16 16 26 13.6 16Z" fill="var(--color-axis)" />
	</svg>
	<p class="t">{title}</p>
	{#if children}<div class="b">{@render children()}</div>{/if}
</div>

<style>
	.em {
		display: grid;
		justify-items: center;
		gap: 0.4rem;
		padding: 2.5rem 1rem;
		text-align: center;
		color: var(--color-dim);
	}
	.t {
		margin: 0;
		color: var(--color-ink);
		font-weight: 600;
	}
	.b {
		font-size: 13.5px;
	}
</style>
