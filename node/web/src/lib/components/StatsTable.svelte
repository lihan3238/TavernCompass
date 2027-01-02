<script lang="ts" module>
	import type { Interval, Places } from '#lib/types.ts';

	export interface Row {
		name: string;
		games: number;
		avg_place: number;
		interval: Interval;
		places: Places;
	}
	/** A column: the number it sorts by, how a cell shows it, and what is said beside it or on hovering. */
	export interface Col<R> {
		key: keyof R & string;
		label: string;
		text: (r: R) => string;
		note?: (r: R) => string;
		title?: (r: R) => string;
	}
</script>

<script lang="ts" generics="R extends Row">
	import type { Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { PAGE, PAGE_PHONE, PHONE, THIN } from '#lib/format.ts';
	import { found, nm, t } from '#lib/i18n.ts';
	import Empty from './Empty.svelte';
	import PlaceBars from './PlaceBars.svelte';
	import RangeDot from './RangeDot.svelte';

	// Heroes or cards with their places: searched, filtered (`filter`, by the page), sorted by any column; the average place
	// has its range and the places drawn beside it. On a phone a table without the drawings, or a list where the page has one (`item`).
	let {
		rows,
		cols,
		sort,
		head,
		search,
		none,
		label,
		filter,
		name,
		item
	}: {
		rows: R[];
		cols: Col<R>[];
		sort: keyof R & string;
		head: string;
		search: string;
		none: string;
		label: (name: string) => string;
		filter: Snippet;
		name: Snippet<[R]>;
		item?: Snippet<[R]>;
	} = $props();
	const phone = new MediaQuery(PHONE);

	let pressed = $state<{ key: string; asc: boolean }>();
	const low = (key: string) => key === 'avg_place'; // the one number of which the low ones are good: they come first
	const by = $derived(pressed ?? { key: sort, asc: low(sort) });
	const press = (key: string) => (pressed = { key, asc: by.key === key ? !by.asc : low(key) });

	let q = $state('');
	let more = $state(false);
	const value = (r: R) => Number(r[by.key as keyof R] ?? -1);
	const all = $derived(
		rows
			.filter((r) => found(q, r.name, nm(r.name)))
			.sort((a, b) => (by.asc ? 1 : -1) * (value(a) - value(b)) || b.games - a.games)
	);
	const shown = $derived(more || q.trim() ? all : all.slice(0, item && phone.current ? PAGE_PHONE : PAGE));
</script>

<div class="controls">
	<input class="field search" type="search" placeholder={search} aria-label={search} bind:value={q} />
	{@render filter()}
	{#if phone.current}
		<label class="sort">
			<span class="faint">{t('排序')}</span>
			<select class="field" bind:value={() => by.key, (key) => (pressed = { key, asc: low(key) })}>
				{#each cols as c (c.key)}<option value={c.key}>{c.label}</option>{/each}
			</select>
		</label>
	{/if}
</div>

{#if !shown.length}
	<div class="panel"><Empty title={none} /></div>
{:else if item && phone.current}
	<div class="panel wrap">
		<p class="key spaced">
			<span>{t('圆点 平均名次')}</span><span>{t('横线 可能范围')}</span><span>{t('左 1 右 8')}</span>
		</p>
		<ul>
			{#each shown as r (r.name)}<li class:thin={r.games < THIN}>{@render item(r)}</li>{/each}
		</ul>
	</div>
{:else}
	<div class="panel wrap">
		<table>
			<thead>
				<tr>
					<th>{head}</th>
					{#each cols as c (c.key)}
						<th class="n" aria-sort={by.key === c.key ? (by.asc ? 'ascending' : 'descending') : undefined}>
							<button type="button" onclick={() => press(c.key)}>
								{c.label}{#if by.key === c.key}<span aria-hidden="true">{by.asc ? '↑' : '↓'}</span>{/if}
							</button>
						</th>
						{#if c.key === 'avg_place' && !phone.current}
							<th class="plot">
								<div title={t('95% 置信区间：真实的平均名次大概率在这个范围里，局数越少越宽')}>
									<span>1</span><span>{t('平均名次和可能范围')}</span><span>8</span>
								</div>
							</th>
							<th class="dist">{t('分布')}</th>
						{/if}
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each shown as r (r.name)}
					<tr class:thin={r.games < THIN}>
						<td class="name">{@render name(r)}</td>
						{#each cols as c (c.key)}
							<td class="n" class:main={c.key === 'avg_place'} title={c.title?.(r)}>
								{c.text(r)}
								{#if c.note}<span class="faint">{c.note(r)}</span>{/if}
							</td>
							{#if c.key === 'avg_place' && !phone.current}
								<td class="plot"><RangeDot mean={r.avg_place} interval={r.interval} n={r.games} /></td>
								<td class="dist"><PlaceBars places={r.places} mini label={label(nm(r.name))} /></td>
							{/if}
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
{/if}
{#if all.length > shown.length}
	<button type="button" class="btn all" onclick={() => (more = true)}>{t('显示全部')} {all.length}</button>
{/if}

<style>
	.controls {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.6rem 0.9rem;
		margin-bottom: 0.8rem;
	}
	.controls .search {
		max-width: 220px;
	}
	.sort {
		display: flex;
		align-items: center;
		gap: 0.4rem;
		font-size: 13px;
		white-space: nowrap;
	}
	.sort select {
		width: auto;
		padding: 0.3rem 0.5rem;
	}
	.wrap {
		padding: 0.25rem 0.5rem;
		overflow: hidden;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: 14px;
	}
	th {
		font-weight: 500;
		font-size: 12.5px;
		color: var(--color-faint);
		text-align: left;
		padding: 0.6rem 0.6rem 0.5rem;
		border-bottom: 1px solid var(--color-line);
		white-space: nowrap;
	}
	th button {
		cursor: pointer;
	}
	th button:hover,
	th[aria-sort] button {
		color: var(--color-ink);
	}
	td {
		padding: 0.42rem 0.6rem;
		border-bottom: 1px solid var(--color-grid);
		white-space: nowrap;
	}
	tbody tr:last-child td,
	li:last-child {
		border-bottom: 0;
	}
	tbody tr:hover {
		background: rgb(255 255 255 / 0.025);
	}
	.n {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	td .faint {
		font-size: 12.5px;
	}
	.main {
		font-weight: 700;
	}
	.thin .main,
	.thin .name,
	li.thin {
		color: var(--color-dim);
	}
	.plot {
		width: 32%;
		min-width: 170px;
	}
	.plot div {
		display: flex;
		justify-content: space-between;
	}
	.dist {
		width: 72px;
	}
	.key {
		padding: 0.5rem 0.5rem 0;
		font-size: 12.5px;
		color: var(--color-faint);
	}
	li {
		padding: 0.7rem 0.5rem 0.6rem;
		border-bottom: 1px solid var(--color-grid);
	}
	.all {
		display: flex;
		margin: 0.7rem auto 0;
	}
	@media (max-width: 860px) {
		.controls .search {
			max-width: none;
		}
		.wrap {
			padding-inline: 0.3rem;
		}
		th,
		td {
			padding-inline: 0.35rem;
		}
		.name {
			white-space: normal;
		}
	}
</style>
