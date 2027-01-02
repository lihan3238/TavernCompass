<script lang="ts">
	import { goto, refreshAll } from '$app/navigation';
	import { browser } from '$app/env';
	import { untrack } from 'svelte';
	import { post } from '#lib/api.ts';
	import { authorName, english, found, guideName, inEnglish, list, nm, t, ts } from '#lib/i18n.ts';
	import TierPip from '#lib/components/TierPip.svelte';
	import { GUIDE_FORMAT } from '#lib/links.ts';
	import type { Check } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	const PLACEHOLDER = t(
		'流派：亡灵复生\n赛季：37.2\n种族：亡灵\n核心：……、……、……\n辅助：……\n英雄：……\n成型：7 回合 5 本\n要点：……'
	);
	const KEY = 'compass-publish';
	// What each license lets others do, in a player's words.
	const LICENSE: Record<string, string> = {
		'CC0 1.0': t('放弃版权，任何人可以随意使用和修改'),
		'CC BY 4.0': t('可以转载和修改，但要署你的名'),
		'CC BY-SA 4.0': t('可以转载和修改，要署你的名，改后的版本也用这个许可')
	};
	// Kept in this browser: the author's name and license, and the text not published yet (of a new
	// guide, or of the improvement of `base`).
	const kept = () => (browser ? JSON.parse(localStorage.getItem(KEY) ?? '{}') : {});
	const saved = kept();
	const begun = (): string => {
		const draft = kept();
		return draft.text && draft.base === data.base ? draft.text : data.text;
	};

	let author = $state<string>(saved.author ?? '');
	let license = $state<string>(saved.license ?? untrack(() => data.site.licenses[0]));
	// What is being written is the author's: new data (a like somewhere, in another tab) does not touch it, only another guide.
	let base = untrack(() => data.base);
	let text = $state(untrack(begun));
	$effect.pre(() => {
		if (data.base === base) return;
		base = data.base;
		text = untrack(begun);
	});
	let agree = $state(false);
	let check = $state<Check | null>(null);
	let error = $state('');
	let busy = $state(false);

	$effect(() => {
		const draft = text !== data.text ? { base: data.base, text } : {};
		localStorage.setItem(KEY, JSON.stringify({ author, license, ...draft }));
	});

	// The live check: what the text parses to, run a moment after typing stops.
	let timer: ReturnType<typeof setTimeout> | undefined;
	let asked = 0; // an answer that comes late is not about what stands there now
	$effect(() => {
		const body = { text, author, license };
		const mine = ++asked;
		clearTimeout(timer);
		if (!text.trim()) {
			check = null;
			return;
		}
		timer = setTimeout(async () => {
			const r = await post<Check>('/api/web/check', body);
			if (r.ok && mine === asked) check = r.data;
		}, 350);
	});

	// The picker: search the pool, then append the name to the line of the chosen key.
	const TARGETS = [
		[t('核心'), 'cards'],
		[t('辅助'), 'cards'],
		[t('英雄'), 'heroes'],
		[t('时空扭曲'), 'picks']
	] as const;
	// A guide's lines may have their keys in either language: an improved one has those of its author.
	const isKey = (written: string, key: string) =>
		ts(written) === key || written.toLowerCase() === inEnglish(key).toLowerCase();
	let target = $state(0);
	let pick = $state('');
	let active = $state(0);
	const matches = $derived.by(() => {
		const q = pick.trim();
		if (!q) return [] as [string, number, string[]][];
		const kind = TARGETS[target][1];
		const rows: [string, number, string[]][] =
			kind === 'cards'
				? data.pool.cards
				: data.pool[kind].map((n) => [n, 0, []] as [string, number, string[]]);
		return rows.filter((r) => found(q, r[0], nm(r[0]))).slice(0, 8);
	});

	function add(name: string) {
		const key = TARGETS[target][0];
		const lines = text.split('\n');
		const i = lines.findIndex((l) => isKey(/^\s*(\S+?)\s*[:：]/.exec(l)?.[1] ?? '', key));
		if (i >= 0)
			lines[i] =
				lines[i].replace(/[、，,\s]*$/, '') +
				(/[:：]\s*$/.test(lines[i]) ? (english ? ' ' : '') : english ? ', ' : '、') +
				name;
		else {
			while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
			lines.push(`${key}${english ? ': ' : '：'}${name}`);
		}
		text = lines.join('\n');
		pick = '';
		active = 0;
	}
	function keys(e: KeyboardEvent) {
		if (e.key === 'ArrowDown') {
			active = Math.min(active + 1, matches.length - 1);
			e.preventDefault();
		} else if (e.key === 'ArrowUp') {
			active = Math.max(active - 1, 0);
			e.preventDefault();
		} else if (e.key === 'Enter' && matches[active]) {
			add(nm(matches[active][0]));
			e.preventDefault();
		} else if (e.key === 'Escape') pick = '';
	}

	async function publish(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = '';
		const r = await post<{ id: string }>('/api/web/guides', { author, text, license, agree });
		busy = false;
		if (r.status === 201) {
			text = data.text; // no draft any more
			await refreshAll();
			goto(`/guides/${r.data.id}`);
		} else error = r.data.error ?? r.data.detail ?? t('没发出去（{status}）', { status: r.status });
	}
</script>

<svelte:head><title>{t('发布攻略')} · {ts(data.site.name)}</title></svelte:head>

<section class="head">
	<h1>{data.base ? t('改进这篇攻略') : t('发布流派攻略')}</h1>
	{#if data.base}
		<p class="sub">
			{t('改自')} <a class="link" href="/guides/{data.base}">{guideName(data.base, data.baseName)}</a>
			{t('{author} 原作者的署名会保留', { author: authorName(data.baseAuthor) })}
		</p>
	{:else}
		<p class="sub">
			<a class="link" href={GUIDE_FORMAT}>{t('格式说明')}</a>
		</p>
	{/if}
</section>

<div class="cols">
	<form class="panel editor" onsubmit={publish}>
		<div class="two">
			<label>
				<span class="lab">{t('作者名')}</span>
				<input class="field" bind:value={author} maxlength="40" autocomplete="nickname" />
			</label>
			<label>
				<span class="lab">{t('许可')}</span>
				<select class="field" bind:value={license}>
					{#each data.site.licenses as l (l)}<option>{l}</option>{/each}
				</select>
				{#if LICENSE[license]}<span class="faint">{LICENSE[license]}</span>{/if}
			</label>
		</div>

		<div class="picker">
			<div class="seg" role="group" aria-label={t('加到')}>
				{#each TARGETS as [label], i (label)}
					<button type="button" class="chip" aria-pressed={target === i} onclick={() => (target = i)}>
						{label}
					</button>
				{/each}
			</div>
			<div class="combo">
				<input
					class="field"
					placeholder={target < 2
						? t('搜卡名，回车加入')
						: target === 2
							? t('搜英雄，回车加入')
							: t('搜时空扭曲，回车加入')}
					bind:value={pick}
					onkeydown={keys}
					role="combobox"
					aria-expanded={matches.length > 0}
					aria-controls="pick-list"
					aria-autocomplete="list"
				/>
				{#if matches.length}
					<ul id="pick-list" role="listbox" class="list">
						{#each matches as [name, tier, tribes], i (name)}
							<li role="option" aria-selected={i === active}>
								<button type="button" onclick={() => add(nm(name))} onpointerenter={() => (active = i)}>
									{#if tier}<TierPip {tier} />{/if}
									<span>{nm(name)}</span>
									{#if tribes.length}<span class="faint">{tribes.map((n) => nm(n)).join(' ')}</span>{/if}
								</button>
							</li>
						{/each}
					</ul>
				{/if}
			</div>
		</div>

		<label class="ta">
			<span class="lab">{t('正文')}</span>
			<textarea class="field" bind:value={text} placeholder={PLACEHOLDER} spellcheck="false" rows="16"
			></textarea>
		</label>

		<label class="agree">
			<input type="checkbox" bind:checked={agree} />
			<span>{t('是我自己写的（或改自许可允许修改的攻略），同意按所选许可公开')}</span>
		</label>
		{#if error}<p class="err" role="alert">{error}</p>{/if}
		<div class="submit">
			<button class="btn btn-gold" disabled={busy || !text.trim()}>{busy ? t('发布中…') : t('发布')}</button>
			{#if check}<span class="status" class:err={!!check.error} class:ok={!check.error}>
					{check.error || t('可以发布')}
				</span>{/if}
			<span class="faint">{t('以后只能在这个浏览器里撤回')}</span>
		</div>
	</form>

	{#if check}
		<aside class="panel block side" aria-live="polite">
			<h2 class="section-title">{t('检查')}</h2>
			{#if check.error}
				<p class="err">{check.error}</p>
			{:else}
				<p class="ok">{t('可以发布')}</p>
			{/if}
			{#if check.name}
				<p class="pname">
					<b>{check.name}</b>
					{#each check.tribes?.length ? check.tribes.map((n) => nm(n)) : [t('中立')] as tribe (tribe)}<span
							class="chip"
						>
							{tribe}
						</span>{/each}
				</p>
			{/if}
			{#if check.core?.length}
				<h3>{t('核心')} <span class="faint num">{check.core.length}</span></h3>
				<div class="chips">
					{#each check.core as [n, tier], i (i)}<span class="pc">
							<TierPip {tier} size={16} />{nm(n)}
						</span>{/each}
				</div>
			{/if}
			{#if check.extra?.length}
				<h3>{t('辅助')} <span class="faint num">{check.extra.length}</span></h3>
				<div class="chips">
					{#each check.extra as [n, tier], i (i)}<span class="pc">
							<TierPip {tier} size={16} />{nm(n)}
						</span>{/each}
				</div>
			{/if}
			{#if check.heroes?.length}
				<h3>{t('英雄')}</h3>
				<p class="plain">{list(check.heroes.map(nm))}</p>
			{/if}
			{#if check.unknown?.length}
				<h3 class="bad">{t('认不出的名字')}</h3>
				<div class="chips">
					{#each check.unknown as n, i (i)}<span class="chip unknown">{n}</span>{/each}
				</div>
			{/if}
			{#if check.hints.length}
				<h3>{t('还可以补')}</h3>
				<ul class="hints dots">
					{#each check.hints as h, i (i)}<li>{h}</li>{/each}
				</ul>
			{/if}
		</aside>
	{/if}
</div>

<style>
	.head {
		margin-bottom: 1rem;
	}
	h1 {
		margin: 0.1rem 0 0.2rem;
		font-size: 28px;
		font-weight: 750;
	}
	.sub {
		margin: 0;
		color: var(--color-dim);
		font-size: 13.5px;
		white-space: pre-wrap;
	}
	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 360px;
		gap: 1rem;
		align-items: start;
	}
	.editor {
		display: grid;
		gap: 0.9rem;
		padding: 1rem 1.1rem;
	}
	.two {
		display: grid;
		grid-template-columns: 1fr 1fr;
		align-items: start;
		gap: 0.8rem;
	}
	label {
		display: grid;
		gap: 0.3rem;
	}
	.lab {
		font-size: 13px;
		color: var(--color-dim);
	}
	.faint {
		color: var(--color-faint);
		font-size: 12.5px;
		font-weight: 400;
	}
	.picker {
		display: grid;
		gap: 0.5rem;
	}
	.seg {
		display: flex;
		gap: 0.35rem;
	}
	.combo {
		position: relative;
	}
	.list {
		position: absolute;
		z-index: 10;
		left: 0;
		right: 0;
		top: calc(100% + 4px);
		margin: 0;
		padding: 0.3rem;
		list-style: none;
		background: #221d17;
		border: 1px solid var(--color-line);
		border-radius: 10px;
		box-shadow: 0 16px 40px -12px rgb(0 0 0 / 0.9);
	}
	.list button {
		all: unset;
		box-sizing: border-box;
		display: flex;
		align-items: center;
		gap: 0.5rem;
		width: 100%;
		padding: 0.35rem 0.5rem;
		border-radius: 7px;
		cursor: pointer;
		font-size: 14px;
	}
	.list li[aria-selected='true'] button {
		background: var(--color-gold-wash);
		color: var(--color-gold);
	}
	.list .faint {
		margin-left: auto;
	}
	textarea {
		min-height: 360px;
		resize: vertical;
		font-family: var(--font-mono), var(--font-sans);
		font-size: 14px;
		line-height: 1.75;
	}
	.agree {
		display: flex;
		align-items: flex-start;
		gap: 0.5rem;
		font-size: 13.5px;
		color: var(--color-dim);
		cursor: pointer;
	}
	.agree input {
		margin-top: 0.3rem;
		accent-color: var(--color-gold);
		width: 15px;
		height: 15px;
		flex: none;
	}
	.submit {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 0.9rem;
	}
	.status {
		display: none;
		font-size: 13px;
	}
	.err {
		margin: 0;
		color: var(--color-alert);
		font-size: 13.5px;
	}
	.ok {
		margin: 0;
		color: var(--color-ok);
		font-size: 13.5px;
	}
	.side {
		position: sticky;
		top: 5rem;
	}
	.block {
		padding: 1rem 1.1rem;
	}
	.block h2 {
		margin: 0 0 0.6rem;
	}
	.block p {
		margin: 0;
	}
	h3 {
		margin: 0.8rem 0 0.35rem;
		font-size: 13px;
		font-weight: 600;
		color: var(--color-dim);
	}
	h3.bad {
		color: var(--color-alert);
	}
	.pname {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem;
		margin-top: 0.6rem !important;
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
	}
	.pc {
		display: inline-flex;
		align-items: center;
		gap: 0.3rem;
		font-size: 13px;
		padding: 0.1rem 0.5rem 0.1rem 0.2rem;
		border: 1px solid var(--color-line);
		border-radius: 999px;
	}
	.unknown {
		color: var(--color-alert);
		border-color: color-mix(in oklab, var(--color-alert) 50%, transparent);
	}
	.plain {
		font-size: 13.5px;
	}
	.hints {
		margin: 0;
		padding-left: 1.1rem;
		font-size: 13px;
		color: var(--color-dim);
	}
	@media (max-width: 960px) {
		.cols {
			grid-template-columns: 1fr;
		}
		.side {
			position: static;
		}
	}
	@media (max-width: 720px) {
		h1 {
			font-size: 23px;
		}
		.two {
			grid-template-columns: 1fr;
		}
		textarea {
			min-height: 280px;
		}
		.status {
			display: inline;
		}
	}
</style>
