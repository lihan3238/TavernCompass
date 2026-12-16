<script lang="ts">
	// Get the overlay: from this site's mirror when it has the newest release (GitHub is slow
	// from some networks), else from GitHub's release page.
	import { RELEASES } from '#lib/links.ts';
	import type { Release } from '#lib/types.ts';

	let {
		release,
		gold = false,
		version = true,
		label = '下载浮窗'
	}: { release: Release | null; gold?: boolean; version?: boolean; label?: string } = $props();
	const mb = $derived(release?.size ? `${(release.size / 1048576).toFixed(1)} MB` : '');
</script>

{#if release}
	<a
		class="btn"
		class:btn-gold={gold}
		href="/api/v2/release/{encodeURIComponent(release.file)}"
		download={release.file}
		data-sveltekit-reload
		title="{release.file}{mb ? `  ${mb}` : ''}"
	>
		{label}{#if version}<span class="v">v{release.version}</span>{/if}
	</a>
{:else}
	<a class="btn" class:btn-gold={gold} href={RELEASES}>{label}</a>
{/if}

<style>
	.v {
		font-weight: 500;
		opacity: 0.75;
		font-variant-numeric: tabular-nums;
	}
</style>
