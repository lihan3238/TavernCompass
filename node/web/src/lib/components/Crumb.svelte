<script lang="ts">
	import { t } from '#lib/i18n.ts';

	// Where a page is: the list it belongs to, and its own name.
	let { href, list, name }: { href: string; list: string; name: string } = $props();
</script>

<nav aria-label={t('位置')}>
	<a {href}>{list}</a><span aria-hidden="true">/</span><span>{name}</span>
</nav>

<style>
	nav {
		display: flex;
		gap: 0.5rem;
		font-size: 13px;
		color: var(--color-faint);
		margin-bottom: 0.6rem;
	}
	a:hover {
		color: var(--color-ink);
	}
</style>
