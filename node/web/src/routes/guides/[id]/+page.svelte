<script lang="ts">
	import { goto } from '$app/navigation';
	import { post } from '#lib/api.ts';
	import { authorName, english, guideName, list, nm, t, ts, words } from '#lib/i18n.ts';
	import { signed, sum } from '#lib/format.ts';
	import CardChip from '#lib/components/CardChip.svelte';
	import ChartFrame from '#lib/components/ChartFrame.svelte';
	import DeltaGauge from '#lib/components/DeltaGauge.svelte';
	import PlaceBars from '#lib/components/PlaceBars.svelte';
	import RatingBadge from '#lib/components/RatingBadge.svelte';
	import SampleMeter from '#lib/components/SampleMeter.svelte';
	import TurnPlot from '#lib/components/TurnPlot.svelte';
	import { COMP_RATING } from '#lib/links.ts';
	import type { Version } from '#lib/types.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const g = $derived(data.guide);

	let likes = $derived(data.guide.likes);
	let liked = $derived(data.guide.liked);
	// A link leads from one version to another on this same page: what was said or asked of one is not of the next.
	let said = $state({ id: '', text: '' });
	const note = $derived(said.id === g.id ? said.text : '');
	const say = (text: string) => (said = { id: g.id, text });
	let copied = $state(false);

	async function like() {
		if (liked) return;
		const r = await post<{ likes: number; liked: boolean }>(`/api/web/guides/${g.id}/like`, {});
		if (r.ok) {
			likes = r.data.likes;
			liked = true;
			say('');
		} else say(r.data.detail ?? r.data.error ?? t('没赞上'));
	}
	let asked = $state('');
	const sure = $derived(asked === g.id);
	async function takeBack() {
		if (!sure) {
			asked = g.id;
			return;
		}
		const r = await post<{ id: string }>(`/api/web/guides/${g.id}`, {}, 'DELETE');
		if (r.ok) await goto('/guides');
		else say(r.data.detail ?? r.data.error ?? t('没撤回成'));
	}
	async function copy() {
		await navigator.clipboard.writeText(g.text);
		copied = true;
		setTimeout(() => (copied = false), 1500);
	}

	const followers = $derived(sum(g.places));
	const name = $derived(guideName(g.id, g.name));
	// Our own guides are translated, all but where they come from (that is in the original text below).
	const timing = $derived((english && g.en?.timing) || g.timing);
	const tips = $derived((english && g.en?.tips) || g.tips);
	// The line as a tree: each version under the one it is "基于".
	const children = $derived.by(() => {
		const m: Record<string, Version[]> = {};
		for (const v of g.line) {
			const p = g.line.some((x) => x.id === v.parent) ? v.parent : '';
			(m[p] ??= []).push(v);
		}
		return m;
	});
</script>

<svelte:head><title>{name} · {ts(data.site.name)}</title></svelte:head>

<nav class="crumb" aria-label={t('位置')}>
	<a href="/guides">{t('流派攻略')}</a><span aria-hidden="true">/</span><span>{name}</span>
</nav>

<header class="gh">
	<div class="title">
		<h1>{name}</h1>
		<RatingBadge tier={g.tier} n={g.n_eff} large />
		{#if g.status === 'retired'}<span class="chip retired">{ts(g.why)}</span>{/if}
	</div>
	<p class="tags">
		{#each g.tribes as r (r.key)}<a class="chip" href="/guides?tribe={r.key}">{nm(r.zh)}</a>{:else}<a
				class="chip"
				href="/guides?tribe=NONE"
			>
				{t('中立')}
			</a>{/each}
		{#if g.season}<span class="chip">{t('赛季')} {g.season}</span>{/if}
	</p>
	<dl class="meta">
		<div>
			<dt>{t('作者')}</dt>
			<dd title={g.key}>{authorName(g.author)}</dd>
		</div>
		<div>
			<dt>{t('日期')}</dt>
			<dd class="num">{g.day}</dd>
		</div>
		<div>
			<dt>{t('许可')}</dt>
			<dd>{ts(g.license)}</dd>
		</div>
		{#if g.parent}
			<div>
				<dt>{t('改自')}</dt>
				<dd>
					<a class="link" href="/guides/{g.parent.id}">{guideName(g.parent.id, g.parent.name)}</a>
					{authorName(g.parent.author)}
				</dd>
			</div>
		{/if}
	</dl>
	<div class="actions">
		<button
			type="button"
			class="btn like"
			class:on={liked}
			onclick={like}
			disabled={liked}
			aria-pressed={liked}
		>
			<svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true">
				<path
					d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.7 4.5c2.1 0 3.6 1.1 5.3 3 1.7-1.9 3.2-3 5.3-3 3.7 0 5.8 3.9 4.3 7.3C19.5 16.4 12 21 12 21Z"
					fill={liked ? 'currentColor' : 'none'}
					stroke="currentColor"
					stroke-width="2"
				/>
			</svg>
			{liked ? t('已赞') : t('赞')} <span class="num">{likes}</span>
		</button>
		<a class="btn" href="/guides/new?base={g.id}">{t('改进这篇')}</a>
		<button type="button" class="btn" onclick={copy}>{copied ? t('已复制') : t('复制原文')}</button>
		{#if g.mine}
			<button
				type="button"
				class="btn"
				onclick={takeBack}
				title={t('所有社区站和浮窗都不再显示它，不能再发一样的')}
			>
				{sure ? t('再点一次就撤回') : t('撤回')}
			</button>
		{/if}
		{#if note}<span class="note">{note}</span>{/if}
	</div>
	{#if g.status === 'retired'}
		<p class="notice" class:bad={g.reason === 'gone'}>
			{#if g.reason === 'gone'}
				{t('{cards} 不在卡池里了', { cards: list(g.gone.map(nm)) })}
			{:else if g.reason === 'weak'}
				{t('走它的人比同回合在走攻略的人明显更差')}
			{:else if g.reason === 'idle'}
				{t('最近两周几乎没人走')}
			{:else if g.reason === 'loose'}
				{t('这几张核心卡在实战阵容里很少一起出现')}
			{/if}
			{#if g.by}
				{t('浮窗改用')} <a class="link" href="/guides/{g.by.id}">{guideName(g.by.id, g.by.name)}</a>
				<span class="faint">{authorName(g.by.author)}</span>
			{/if}
		</p>
	{/if}
</header>

<div class="cols">
	<div class="main">
		<section class="panel block">
			<h2 class="section-title">{t('卡单')}</h2>
			<h3>{t('核心')}</h3>
			<div class="chips">
				{#each g.core as [name, tier], i (i)}<CardChip {name} {tier} big />{/each}
			</div>
			{#if g.extra.length}
				<h3>{t('辅助')}</h3>
				<div class="chips">
					{#each g.extra as [name, tier], i (i)}<CardChip {name} {tier} />{/each}
				</div>
			{/if}
			{#if g.early.length}
				<h3>{t('过渡')}</h3>
				<div class="chips">
					{#each g.early as [name, tier], i (i)}<CardChip {name} {tier} />{/each}
				</div>
			{/if}
			{#if g.picks.length}
				<h3>{t('时空扭曲')}</h3>
				<div class="chips">
					{#each g.picks as x, i (i)}<span class="chip">{nm(x)}</span>{/each}
				</div>
			{/if}
			{#if g.heroes.length}
				<h3>{t('英雄')}</h3>
				<div class="chips">
					{#each g.heroes as h, i (i)}<span class="chip hero">{nm(h)}</span>{/each}
				</div>
			{/if}
			{#if timing}
				<h3>{t('成型')}</h3>
				<p class="timing">{timing}</p>
			{/if}
		</section>

		{#if tips}
			<section class="panel block">
				<h2 class="section-title">{t('要点')}</h2>
				<p class="prose-tips">{tips}</p>
				{#if g.source && !(english && g.en)}<p class="source">{t('来源')} {g.source}</p>{/if}
			</section>
		{/if}
	</div>

	<aside class="side">
		<section class="panel block">
			<h2 class="section-title">
				{t('实战')} <a class="link how" href={COMP_RATING}>{t('评级怎么算')}</a>
			</h2>
			{#if g.tier}
				{@const [before, after] = words(
					g.delta > 0 ? t('比同一回合在走攻略的人平均差 {x} 名') : t('比同一回合在走攻略的人平均好 {x} 名')
				)}
				<p class="lead">
					{before}<b class="num" style:color="var(--color-{g.tier.toLowerCase()})">
						{Math.abs(g.delta).toFixed(2)}
					</b>{after}
				</p>
				<DeltaGauge delta={g.delta} tier={g.tier} />
			{:else}
				<SampleMeter n={g.n_eff} />
			{/if}

			<div class="chart">
				<ChartFrame title={t('第几回合走上的')} note={t('名次差 负数更好')}>
					<TurnPlot rows={g.turns} />
					{#snippet table()}
						<table>
							<thead>
								<tr>
									<th>{t('回合')}</th><th>{t('人数')}</th><th>{t('有效局数')}</th><th>{t('名次差')}</th>
									<th>{t('可能范围')}</th>
								</tr>
							</thead>
							<tbody>
								{#each g.turns as r (r.turn)}
									<tr>
										<td>{r.turn}</td><td>{r.games}</td><td>{r.n_eff}</td><td>{signed(r.mean)}</td>
										<td>
											{r.interval
												? t('{a} 到 {b}', { a: signed(r.interval[0]), b: signed(r.interval[1]) })
												: '—'}
										</td>
									</tr>
								{/each}
							</tbody>
						</table>
					{/snippet}
				</ChartFrame>
			</div>

			<div class="chart">
				<ChartFrame title={t('走这个流派的人')} note={t('最终名次')}>
					{#if followers}
						<PlaceBars places={g.places} label={t('走这个流派的人的最终名次')} />
					{:else}
						<p class="empty">{t('还没人在第 6–12 回合走它')}</p>
					{/if}
					{#snippet table()}
						<table>
							<thead>
								<tr>
									<th>{t('名次')}</th>{#each [1, 2, 3, 4, 5, 6, 7, 8] as n (n)}<th>{n}</th>{/each}
								</tr>
							</thead>
							<tbody>
								<tr>
									<td>{t('人', { n: 0 })}</td>{#each g.places as n, i (i)}<td>{n}</td>{/each}
								</tr>
							</tbody>
						</table>
					{/snippet}
				</ChartFrame>
			</div>

			{#if g.suggest.length}
				<div class="final">
					<h3>{t('前四还常带')}</h3>
					<div class="chips">
						{#each g.suggest as [name, tier], i (i)}<CardChip {name} {tier} />{/each}
					</div>
				</div>
			{/if}
		</section>

		{#if g.line.length > 1}<section class="panel block">
				<h2 class="section-title">{t('各个版本')} <span class="faint num">{g.line.length}</span></h2>
				{#snippet tree(parent: string)}
					<ol class="tree">
						{#each children[parent] ?? [] as v (v.id)}
							<li>
								<div class="ver" class:here={v.id === g.id}>
									<a href="/guides/{v.id}" aria-current={v.id === g.id ? 'page' : undefined}>
										{guideName(v.id, v.name)}
									</a>
									<span class="vm">
										{authorName(v.author)} <span class="num">{v.day.slice(5)}</span>
										<span class="num">♥ {v.likes}</span>
										{#if v.status === 'active'}<span class="best">{t('在用')}</span>{:else}<span class="gone">
												{ts(v.why)}
											</span>{/if}
									</span>
								</div>
								{#if children[v.id]}{@render tree(v.id)}{/if}
							</li>
						{/each}
					</ol>
				{/snippet}
				{@render tree('')}
			</section>{/if}
	</aside>
</div>

<style>
	.crumb {
		display: flex;
		gap: 0.5rem;
		font-size: 13px;
		color: var(--color-faint);
		margin-bottom: 0.6rem;
	}
	.crumb a:hover {
		color: var(--color-ink);
	}
	.gh {
		margin-bottom: 1.25rem;
	}
	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 0.9rem;
	}
	h1 {
		margin: 0;
		font-size: 28px;
		font-weight: 750;
		line-height: 1.3;
	}
	.retired {
		color: var(--color-alert);
		border-color: var(--color-alert);
	}
	.tags {
		display: flex;
		flex-wrap: wrap;
		gap: 0.35rem;
		margin: 0.6rem 0 0.5rem;
	}
	.meta {
		display: flex;
		flex-wrap: wrap;
		gap: 0.3rem 1.4rem;
		margin: 0;
		font-size: 13px;
	}
	.meta div {
		display: flex;
		gap: 0.4rem;
	}
	.meta dt {
		flex: none;
		color: var(--color-faint);
	}
	.meta dd {
		min-width: 0;
		margin: 0;
		color: var(--color-dim);
		white-space: pre-wrap;
	}
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem;
		margin-top: 0.9rem;
	}
	.like.on {
		color: var(--color-t4);
		border-color: color-mix(in oklab, var(--color-t4) 50%, transparent);
		opacity: 1;
	}
	.like:not(.on):hover {
		color: var(--color-t4);
	}
	.note {
		font-size: 13px;
		color: var(--color-alert);
	}
	.notice {
		margin: 0.8rem 0 0;
		font-size: 13.5px;
		color: var(--color-dim);
		border-left: 2px solid var(--color-gold-soft);
		padding-left: 0.6rem;
		white-space: pre-wrap;
	}
	.notice.bad {
		border-color: var(--color-alert);
	}
	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 380px;
		gap: 1rem;
		align-items: start;
	}
	.main,
	.side {
		display: grid;
		gap: 1rem;
		min-width: 0;
	}
	.block {
		padding: 1rem 1.1rem;
	}
	.block h2 {
		margin: 0 0 0.6rem;
	}
	h3 {
		margin: 0.9rem 0 0.4rem;
		font-size: 13.5px;
		font-weight: 600;
		color: var(--color-dim);
	}
	.faint {
		color: var(--color-faint);
		font-weight: 400;
		font-size: 12.5px;
	}
	.chips {
		display: flex;
		flex-wrap: wrap;
		gap: 0.4rem;
	}
	.hero {
		color: var(--color-ink);
	}
	.timing {
		margin: 0;
	}
	.source {
		margin: 0.8rem 0 0;
		font-size: 13px;
		color: var(--color-faint);
		overflow-wrap: anywhere;
	}
	.lead {
		margin: 0 0 0.4rem;
		color: var(--color-dim);
		font-size: 13.5px;
	}
	.lead b {
		font-size: 22px;
		margin: 0 0.15rem;
	}
	.chart {
		margin-top: 1.1rem;
		padding-top: 0.9rem;
		border-top: 1px solid var(--color-grid);
	}
	.empty {
		margin: 0.3rem 0;
		color: var(--color-faint);
		font-size: 13px;
	}
	.final {
		margin-top: 0.9rem;
		padding-top: 0.7rem;
		border-top: 1px solid var(--color-grid);
	}
	.final h3 {
		margin-top: 0;
	}
	.how {
		margin-left: auto;
		font-size: 12.5px;
		font-weight: 400;
	}
	.tree {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	.tree .tree {
		margin-left: 0.55rem;
		padding-left: 0.9rem;
		border-left: 1px solid var(--color-line);
	}
	.ver {
		padding: 0.4rem 0.5rem;
		border-radius: 8px;
		display: grid;
	}
	.ver.here {
		background: var(--color-gold-wash);
	}
	.ver a {
		font-weight: 600;
	}
	.ver a:hover {
		color: var(--color-gold);
	}
	.vm {
		font-size: 12.5px;
		color: var(--color-faint);
		white-space: pre-wrap;
	}
	.best {
		color: var(--color-gold);
		margin-left: 0.4rem;
	}
	.gone {
		color: var(--color-alert);
		margin-left: 0.4rem;
	}
	@media (max-width: 960px) {
		.cols {
			grid-template-columns: 1fr;
		}
	}
	@media (max-width: 720px) {
		h1 {
			font-size: 23px;
		}
		.block {
			padding: 0.9rem;
		}
	}
</style>
