<script lang="ts">
	import { t } from '#lib/i18n.ts';
	import type { Places } from '#lib/types.ts';
	import ChartFrame from './ChartFrame.svelte';
	import PlaceBars from './PlaceBars.svelte';

	// How many ended on each place, as bars or as a table. `unit`: what is counted.
	let { title, label, unit, places }: { title: string; label: string; unit: string; places: Places } =
		$props();
</script>

<ChartFrame {title} note={t('最终名次')}>
	<PlaceBars {places} {label} />
	{#snippet table()}
		<table>
			<thead>
				<tr>
					<th>{t('名次')}</th>{#each places.keys() as i (i)}<th>{i + 1}</th>{/each}
				</tr>
			</thead>
			<tbody>
				<tr>
					<td>{unit}</td>{#each places as n, i (i)}<td>{n}</td>{/each}
				</tr>
			</tbody>
		</table>
	{/snippet}
</ChartFrame>
