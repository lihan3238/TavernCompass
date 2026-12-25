<script lang="ts">
	import { post } from '#lib/api.ts';
	import { pct, signed, sum } from '#lib/format.ts';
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
	let note = $state('');
	let copied = $state(false);

	async function like() {
		if (liked) return;
		const r = await post<{ likes: number; liked: boolean }>(`/api/v3/web/guides/${g.id}/like`, {});
		if (r.ok) {
			likes = r.data.likes;
			liked = true;
			note = '';
		} else note = r.data.detail ?? r.data.error ?? '没赞上';
	}
	async function copy() {
		await navigator.clipboard.writeText(g.text);
		copied = true;
		setTimeout(() => (copied = false), 1500);
	}

	const followers = $derived(sum(g.places));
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

<svelte:head><title>{g.name} · {data.site.name}</title></svelte:head>

<nav class="crumb" aria-label="位置">
	<a href="/guides">流派攻略</a><span aria-hidden="true">/</span><span>{g.name}</span>
</nav>

<header class="gh">
	<div class="title">
		<h1>{g.name}</h1>
		<RatingBadge tier={g.tier} firm={g.firm} games={g.games} large />
		{#if g.status === 'retired'}<span class="chip retired" title="已淘汰，浮窗不再推荐">{g.why}</span>{/if}
	</div>
	<p class="tags">
		{#each g.tribes as t (t.key)}<a class="chip" href="/guides?tribe={t.key}">{t.zh}</a>{:else}<a
				class="chip"
				href="/guides?tribe=NONE"
			>
				中立
			</a>{/each}
		{#if g.season}<span class="chip">赛季 {g.season}</span>{/if}
		{#if g.author_rating}<span class="chip" title="作者自己写的评级">作者评 {g.author_rating}</span>{/if}
	</p>
	<dl class="meta">
		<div>
			<dt>作者</dt>
			<dd>{g.author} <code title="作者识别码：同名的作者靠它区分，别人冒充不了">{g.key}</code></dd>
		</div>
		<div>
			<dt>日期</dt>
			<dd class="num">{g.day}</dd>
		</div>
		<div>
			<dt>许可</dt>
			<dd>{g.license}</dd>
		</div>
		<div>
			<dt>编号</dt>
			<dd><code title="攻略编号：内容改一个字就会变">{g.id}</code></dd>
		</div>
		{#if g.parent}
			<div>
				<dt>改自</dt>
				<dd><a class="link" href="/guides/{g.parent.id}">{g.parent.name}</a> {g.parent.author}</dd>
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
			{liked ? '已赞' : '赞'} <span class="num">{likes}</span>
		</button>
		<a class="btn" href="/guides/new?base={g.id}">改进这篇</a>
		<a class="btn" href="/guides/{g.id}.txt" download="guide-{g.id}.txt" data-sveltekit-reload>下载文件</a>
		<button type="button" class="btn" onclick={copy}>{copied ? '已复制' : '复制原文'}</button>
		{#if note}<span class="note">{note}</span>{/if}
	</div>
	{#if g.status === 'retired'}
		<p class="notice" class:bad={g.reason === 'gone'}>
			已淘汰：{g.why}
			{#if g.reason === 'gone'}
				{g.gone.join('、')} 不在卡池里了 可以点“改进这篇”写新赛季的版本
			{:else if g.reason === 'weak'}
				走它的人比同回合在走攻略的人明显更差
			{:else if g.reason === 'idle'}
				最近两周几乎没人走
			{:else if g.reason === 'loose'}
				这几张核心卡在实战阵容里很少一起出现
			{/if}
			{#if g.by}
				浮窗改用 <a class="link" href="/guides/{g.by.id}">{g.by.name}</a>
				<span class="faint">{g.by.author}</span>
			{/if}
			<span class="faint">数据变了会自动恢复</span>
		</p>
	{/if}
</header>

<div class="cols">
	<div class="main">
		<section class="panel block">
			<h2 class="section-title">卡单</h2>
			<h3>核心 <span class="faint">成型必需</span></h3>
			<div class="chips">
				{#each g.core as [name, tier] (name)}<CardChip {name} {tier} big />{/each}
			</div>
			{#if g.extra.length}
				<h3>辅助 <span class="faint">过渡或加分</span></h3>
				<div class="chips">
					{#each g.extra as [name, tier] (name)}<CardChip {name} {tier} />{/each}
				</div>
			{/if}
			{#if g.trinkets.length}
				<h3>饰品</h3>
				<div class="chips">
					{#each g.trinkets as t (t)}<span class="chip">{t}</span>{/each}
				</div>
			{/if}
			{#if g.heroes.length}
				<h3>英雄</h3>
				<div class="chips">
					{#each g.heroes as h (h)}<span class="chip hero">{h}</span>{/each}
				</div>
			{/if}
			{#if g.timing}
				<h3>成型</h3>
				<p class="timing">{g.timing}</p>
			{/if}
		</section>

		{#if g.tips}
			<section class="panel block">
				<h2 class="section-title">要点</h2>
				<p class="prose-tips">{g.tips}</p>
				{#if g.source}<p class="source">来源 {g.source}</p>{/if}
			</section>
		{/if}

		<details class="panel block raw">
			<summary>原文 <span class="faint">浮窗连着社区站时会自动同步，不用手动下载</span></summary>
			<pre>{g.text}</pre>
		</details>
	</div>

	<aside class="side">
		<section class="panel block">
			<h2 class="section-title">实战</h2>
			{#if g.tier}
				<p class="lead">
					比同一回合在走攻略的人平均{g.delta > 0 ? '差' : '好'}
					<b class="num" style:color="var(--color-{g.tier.toLowerCase()})">{Math.abs(g.delta).toFixed(2)}</b>
					名
				</p>
				<DeltaGauge delta={g.delta} tier={g.tier} />
			{:else}
				<p class="lead"><b class="thin">数据不足</b>{g.games} 人走过 有效局数到 15 给初步评级</p>
			{/if}
			<SampleMeter n={g.n_eff} />

			<div class="chart">
				<ChartFrame title="第几回合走上的" note="比同回合在走攻略的人 负数是更好">
					<TurnPlot rows={g.turns} />
					{#snippet table()}
						<table>
							<thead>
								<tr><th>回合</th><th>人数</th><th>有效局数</th><th>名次差</th><th>可能范围</th></tr>
							</thead>
							<tbody>
								{#each g.turns as r (r.turn)}
									<tr>
										<td>{r.turn}</td><td>{r.games}</td><td>{r.n_eff}</td><td>{signed(r.mean)}</td>
										<td>{r.interval ? `${signed(r.interval[0])} 到 ${signed(r.interval[1])}` : '—'}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					{/snippet}
				</ChartFrame>
			</div>

			<div class="chart">
				<ChartFrame title="走这个流派的人" note="最终名次">
					{#if followers}
						<PlaceBars places={g.places} label="走这个流派的人的最终名次" />
					{:else}
						<p class="empty">还没人在第 6–12 回合走它</p>
					{/if}
					{#snippet table()}
						<table>
							<thead>
								<tr>
									<th>名次</th>{#each [1, 2, 3, 4, 5, 6, 7, 8] as n (n)}<th>{n}</th>{/each}
								</tr>
							</thead>
							<tbody>
								<tr>
									<td>人</td>{#each g.places as n, i (i)}<td>{n}</td>{/each}
								</tr>
							</tbody>
						</table>
					{/snippet}
				</ChartFrame>
			</div>

			<div class="final">
				<h3>成型以后 <span class="faint">终局凑齐六成核心卡的对局</span></h3>
				{#if g.final_games}
					<p class="num">
						<b>{g.final_games}</b> 局 均 <b>{g.final_avg?.toFixed(2)}</b> 名 前四 <b>{pct(g.final_top4)}</b>
					</p>
				{:else}
					<p class="empty">还没有</p>
				{/if}
			</div>

			{#if g.suggest.length}
				<div class="final">
					<h3>前四常带 <span class="faint">攻略里没写的卡</span></h3>
					<div class="chips">
						{#each g.suggest as [name, tier] (name)}<CardChip {name} {tier} />{/each}
					</div>
				</div>
			{/if}

			<details class="how">
				<summary>怎么算</summary>
				<ul class="dots">
					<li>第 6、8、10、12 回合场上有 2 张以上核心卡，就算在走这个流派</li>
					<li>名次和同一回合在走攻略的人比，并扣掉英雄强弱的影响</li>
					<li>
						局数少时评级往中间靠（先当作有 40 局不好不坏的对局）；有效局数按时间折算，两周前的一局算半局
					</li>
					<li>
						同类有明显更好的一篇、明显偏弱、两周几乎没人走、核心卡很少一起出现或退环境时淘汰，浮窗不再推荐
					</li>
					<li><a class="link" href={COMP_RATING}>完整算法</a></li>
				</ul>
			</details>
		</section>

		<section class="panel block">
			<h2 class="section-title">各个版本 <span class="faint num">{g.line.length}</span></h2>
			{#snippet tree(parent: string)}
				<ol class="tree">
					{#each children[parent] ?? [] as v (v.id)}
						<li>
							<div class="ver" class:here={v.id === g.id}>
								<a href="/guides/{v.id}" aria-current={v.id === g.id ? 'page' : undefined}>{v.name}</a>
								<span class="vm">
									{v.author} <span class="num">{v.day.slice(5)}</span> <span class="num">♥ {v.likes}</span>
									{#if v.status === 'active'}<span class="best" title="没被淘汰，浮窗会推荐">
											在用
										</span>{:else}<span class="gone">{v.why}</span>{/if}
								</span>
							</div>
							{#if children[v.id]}{@render tree(v.id)}{/if}
						</li>
					{/each}
				</ol>
			{/snippet}
			{@render tree('')}
			<a class="btn small" href="/guides/new?base={g.id}">改进这篇</a>
		</section>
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
	.meta code {
		color: var(--color-faint);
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
	.raw summary {
		cursor: pointer;
		font-weight: 600;
		white-space: pre;
	}
	.raw pre {
		margin: 0.8rem 0 0;
		padding: 0.8rem;
		background: var(--color-well);
		border-radius: 8px;
		white-space: pre-wrap;
		font-size: 13px;
		line-height: 1.7;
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
	.lead b.thin {
		font-size: 17px;
		margin: 0 0.6rem 0 0;
		color: var(--color-dim);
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
	.final p {
		margin: 0;
		color: var(--color-dim);
		white-space: pre;
	}
	.final b {
		color: var(--color-ink);
	}
	.how {
		margin-top: 0.9rem;
		font-size: 12.5px;
		color: var(--color-dim);
	}
	.how summary {
		cursor: pointer;
		color: var(--color-faint);
	}
	.how ul {
		margin: 0.4rem 0 0;
		padding-left: 1.1rem;
		white-space: pre-wrap;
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
	.small {
		margin-top: 0.7rem;
		font-size: 13px;
		padding: 0.35rem 0.8rem;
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
		.raw summary {
			white-space: normal;
		}
	}
</style>
