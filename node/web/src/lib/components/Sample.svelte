<script lang="ts">
	import { count } from '#lib/format.ts';
	import { list, t } from '#lib/i18n.ts';

	// What the statistics of a page are made of: a game that several players sent counts once, Duos not at all.
	let { games, builds }: { games: number; builds: string[] } = $props();
</script>

<span>{t('{n} 局单人对局', { n: count(games) })}</span>
{#if builds.length}<span>{t('游戏版本 {builds}', { builds: list(builds) })}</span>{/if}
