<script lang="ts">
	import type { Snippet } from 'svelte';

	// A chart with its title and a switch to the same numbers as a table.
	let {
		title,
		note = '',
		children,
		table
	}: { title: string; note?: string; children: Snippet; table: Snippet } = $props();
	let asTable = $state(false);
</script>

<figure class="frame">
	<figcaption>
		<span class="t">{title}</span>
		{#if note}<span class="note">{note}</span>{/if}
		<button
			type="button"
			class="sw"
			aria-pressed={asTable}
			onclick={() => (asTable = !asTable)}
			title={asTable ? '看图' : '看数字'}
		>
			{asTable ? '图' : '表'}
		</button>
	</figcaption>
	{#if asTable}
		<div class="tbl">{@render table()}</div>
	{:else}
		{@render children()}
	{/if}
</figure>

<style>
	.frame {
		margin: 0;
	}
	figcaption {
		display: flex;
		align-items: baseline;
		gap: 0.6rem;
		margin-bottom: 0.5rem;
	}
	.t {
		font-size: 14px;
		font-weight: 600;
		color: var(--color-ink);
	}
	.note {
		font-size: 12.5px;
		color: var(--color-faint);
		font-variant-numeric: tabular-nums;
	}
	.sw {
		margin-left: auto;
		font-size: 12px;
		line-height: 1;
		padding: 0.3rem 0.45rem;
		border-radius: 6px;
		border: 1px solid var(--color-line);
		color: var(--color-faint);
		background: transparent;
		cursor: pointer;
	}
	.sw:hover {
		color: var(--color-ink);
		border-color: var(--color-gold-soft);
	}
	.tbl :global(table) {
		width: 100%;
		border-collapse: collapse;
		font-size: 13px;
		font-variant-numeric: tabular-nums;
	}
	.tbl :global(th),
	.tbl :global(td) {
		padding: 0.2rem 0.4rem;
		border-bottom: 1px solid var(--color-grid);
		text-align: right;
	}
	.tbl :global(th:first-child),
	.tbl :global(td:first-child) {
		text-align: left;
	}
	.tbl :global(th) {
		color: var(--color-faint);
		font-weight: 500;
	}
</style>
