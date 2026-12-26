<script lang="ts">
	import { goto, refreshAll } from '$app/navigation';
	import { browser } from '$app/env';
	import { untrack } from 'svelte';
	import { post } from '#lib/api.ts';
	import TierPip from '#lib/components/TierPip.svelte';
	import { GUIDE_FORMAT } from '#lib/links.ts';
	import type { Check } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();

	const PLACEHOLDER = `流派：亡灵复生
赛季：37.2
种族：亡灵
核心：……、……、……
辅助：……
英雄：……
成型：7 回合 5 本
要点：……`;
	const KEY = 'compass-publish';
	// What each license lets others do, in a player's words.
	const LICENSE_ZH: Record<string, string> = {
		'CC0 1.0': '放弃版权，任何人可以随意使用和修改',
		'CC BY 4.0': '可以转载和修改，但要署你的名',
		'CC BY-SA 4.0': '可以转载和修改，要署你的名，改后的版本也用这个许可'
	};
	// Kept in this browser: the author's name and license, and the text not published yet (of a new
	// guide, or of the improvement of `base`).
	const saved = browser ? JSON.parse(localStorage.getItem(KEY) ?? '{}') : {};

	let author = $state<string>(saved.author ?? '');
	let license = $state<string>(saved.license ?? untrack(() => data.site.licenses[0]));
	let text = $derived(saved.text && saved.base === data.base ? (saved.text as string) : data.text);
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
	$effect(() => {
		const body = { text, author, license };
		clearTimeout(timer);
		if (!text.trim()) {
			check = null;
			return;
		}
		timer = setTimeout(async () => {
			const r = await post<Check>('/api/v3/web/check', body);
			if (r.ok) check = r.data;
		}, 350);
	});

	// The picker: search the pool, then append the name to the line of the chosen key.
	const TARGETS = [
		['核心', 'cards'],
		['辅助', 'cards'],
		['英雄', 'heroes'],
		['饰品', 'trinkets']
	] as const;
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
		return rows.filter((r) => r[0].includes(q)).slice(0, 8);
	});

	function add(name: string) {
		const key = TARGETS[target][0];
		const lines = text.split('\n');
		const i = lines.findIndex((l) => /^\s*(\S+?)\s*[:：]/.exec(l)?.[1] === key);
		if (i >= 0)
			lines[i] = lines[i].replace(/[、，,\s]*$/, '') + (/[:：]\s*$/.test(lines[i]) ? '' : '、') + name;
		else {
			while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
			lines.push(`${key}：${name}`);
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
			add(matches[active][0]);
			e.preventDefault();
		} else if (e.key === 'Escape') pick = '';
	}

	async function publish(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = '';
		const r = await post<{ id: string }>('/api/v3/web/guides', { author, text, license, agree });
		busy = false;
		if (r.status === 201) {
			localStorage.setItem(KEY, JSON.stringify({ author, license }));
			await refreshAll();
			goto(`/guides/${r.data.id}`);
		} else error = r.data.error ?? r.data.detail ?? `没发出去（${r.status}）`;
	}
</script>

<svelte:head><title>发布攻略 · {data.site.name}</title></svelte:head>

<section class="head">
	<p class="eyebrow">写攻略</p>
	<h1>{data.base ? '改进这篇攻略' : '发布流派攻略'}</h1>
	{#if data.base}
		<p class="sub">
			改自 <a class="link" href="/guides/{data.base}">{data.baseName}</a>
			{data.baseAuthor} 原作者的署名会保留
		</p>
	{:else}
		<p class="sub">
			一篇写一个流派 每行写“项目：内容” 只发自己写的 <a class="link" href={GUIDE_FORMAT}>格式说明</a>
		</p>
	{/if}
	<p class="sub">发出去以后，所有社区站和每个连着社区站的浮窗都会收到；浮窗会在对局里按它提示你缺哪张卡</p>
</section>

<div class="cols">
	<form class="panel editor" onsubmit={publish}>
		<div class="two">
			<label>
				<span class="lab">作者名 <span class="faint">公开显示</span></span>
				<input class="field" bind:value={author} maxlength="40" autocomplete="nickname" />
			</label>
			<label>
				<span class="lab">许可 <span class="faint">别人可以怎么用</span></span>
				<select class="field" bind:value={license}>
					{#each data.site.licenses as l (l)}<option>{l}</option>{/each}
				</select>
				{#if LICENSE_ZH[license]}<span class="faint">{LICENSE_ZH[license]}</span>{/if}
			</label>
		</div>

		<div class="picker">
			<div class="seg" role="group" aria-label="加到">
				{#each TARGETS as [label], i (label)}
					<button type="button" class="chip" aria-pressed={target === i} onclick={() => (target = i)}>
						{label}
					</button>
				{/each}
			</div>
			<div class="combo">
				<input
					class="field"
					placeholder="搜{TARGETS[target][1] === 'cards' ? '卡名' : TARGETS[target][0]}，回车加入"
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
								<button type="button" onclick={() => add(name)} onpointerenter={() => (active = i)}>
									{#if tier}<TierPip {tier} />{/if}
									<span>{name}</span>
									{#if tribes.length}<span class="faint">{tribes.join(' ')}</span>{/if}
								</button>
							</li>
						{/each}
					</ul>
				{/if}
			</div>
		</div>

		<label class="ta">
			<span class="lab">正文</span>
			<textarea class="field" bind:value={text} placeholder={PLACEHOLDER} spellcheck="false" rows="16"
			></textarea>
		</label>

		<label class="agree">
			<input type="checkbox" bind:checked={agree} />
			<span>是我自己写的（或改自许可允许修改的攻略），同意按所选许可公开</span>
		</label>
		{#if error}<p class="err" role="alert">{error}</p>{/if}
		<div class="submit">
			<button class="btn btn-gold" disabled={busy || !text.trim()}>{busy ? '发布中…' : '发布'}</button>
			{#if check}<span class="status" class:err={!!check.error} class:ok={!check.error}>
					{check.error || '可以发布'}
				</span>{/if}
			<span class="faint sign">作者身份记在这个浏览器里，换浏览器或清掉本站的 cookie 就算另一位作者</span>
		</div>
	</form>

	<aside class="side">
		<section class="panel block" aria-live="polite">
			<h2 class="section-title">检查</h2>
			{#if !check}
				<p class="faint">写正文时，这里会检查每个卡名能不能认出来</p>
			{:else}
				{#if check.error}
					<p class="err">{check.error}</p>
				{:else}
					<p class="ok">可以发布</p>
				{/if}
				{#if check.name}
					<p class="pname">
						<b>{check.name}</b>
						{#each check.tribes?.length ? check.tribes : ['中立'] as t (t)}<span class="chip">
								{t}
							</span>{/each}
					</p>
				{/if}
				{#if check.core?.length}
					<h3>核心 <span class="faint num">{check.core.length}</span></h3>
					<div class="chips">
						{#each check.core as [n, t] (n)}<span class="pc"><TierPip tier={t} size={16} />{n}</span>{/each}
					</div>
				{/if}
				{#if check.extra?.length}
					<h3>辅助 <span class="faint num">{check.extra.length}</span></h3>
					<div class="chips">
						{#each check.extra as [n, t] (n)}<span class="pc"><TierPip tier={t} size={16} />{n}</span>{/each}
					</div>
				{/if}
				{#if check.heroes?.length}
					<h3>英雄</h3>
					<p class="plain">{check.heroes.join('、')}</p>
				{/if}
				{#if check.unknown?.length}
					<h3 class="bad">认不出的名字</h3>
					<div class="chips">
						{#each check.unknown as n (n)}<span class="chip unknown">{n}</span>{/each}
					</div>
				{/if}
			{/if}
		</section>
		<section class="panel block">
			<h2 class="section-title">完整度</h2>
			<div
				class="meter"
				role="meter"
				aria-valuemin="0"
				aria-valuemax="100"
				aria-valuenow={check?.completeness ?? 0}
			>
				<i style:width="{check?.completeness ?? 0}%"></i>
			</div>
			<p class="score num">
				<b>{check?.completeness ?? 0}</b> / 100 <span class="faint">只给你看 不影响发布</span>
			</p>
			{#if check?.hints.length}
				<ul class="hints dots">
					{#each check.hints as h (h)}<li>{h}</li>{/each}
				</ul>
			{/if}
		</section>
	</aside>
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
		display: grid;
		gap: 1rem;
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
	.meter {
		height: 8px;
		border-radius: 999px;
		background: rgb(200 146 47 / 0.18);
		overflow: hidden;
	}
	.meter i {
		display: block;
		height: 100%;
		background: var(--color-series);
		border-radius: 999px;
		transition: width 0.3s;
	}
	.score {
		margin-top: 0.4rem !important;
		font-size: 13px;
		color: var(--color-dim);
		white-space: pre;
	}
	.score b {
		font-size: 18px;
		color: var(--color-ink);
	}
	.hints {
		margin: 0.6rem 0 0;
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
