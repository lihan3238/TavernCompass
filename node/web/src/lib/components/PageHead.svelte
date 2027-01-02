<script lang="ts">
	import type { Snippet } from 'svelte';

	// What a page (or its main part: `part`) is about, with a line of facts or links under it.
	let { title, part = false, children }: { title: string; part?: boolean; children?: Snippet } = $props();
</script>

<section>
	<svelte:element this={part ? 'h2' : 'h1'} class="t">{title}</svelte:element>
	{#if children}<p class="spaced num">{@render children()}</p>{/if}
</section>

<style>
	section {
		margin-bottom: 1rem;
	}
	.t {
		margin: 0.1rem 0 0.2rem;
		font-size: 30px;
		font-weight: 750;
		letter-spacing: 0.04em;
	}
	p {
		color: var(--color-dim);
		font-size: 13.5px;
	}
	@media (max-width: 860px) {
		.t {
			font-size: 26px;
		}
	}
</style>
