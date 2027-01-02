<script lang="ts">
	import { page } from '$app/state';
	import { t, ts, words } from '#lib/i18n.ts';
	import { count } from '#lib/format.ts';
	import Download from '#lib/components/Download.svelte';
	import Stat from '#lib/components/Stat.svelte';
	import {
		CONFIG,
		DEFAULT_SITE,
		HUGGING_FACE,
		LEADERBOARD,
		NODE_README,
		NODES,
		PROTOCOL,
		TRAIN
	} from '#lib/links.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const totals = $derived(data.nodes.totals);
	const origin = $derived(page.url.origin);
	const isDefault = $derived(origin === DEFAULT_SITE);

	// Texts with a file name or a setting inside.
	const install = words(
		t(
			'解压后，Windows 双击 {x}；Mac（M 系列芯片）拖进“应用程序”再打开，第一次要到“系统设置”的“隐私与安全性”里点“仍要打开”。'
		)
	);
	const connect = words(t('在 {x} 里写：'));
	const upload = words(
		t('打的每一局匿名算进统计和评级，不带昵称、账号和具体时间。不想上传，在 {x} 里写 {y}。')
	);
</script>

<svelte:head><title>{t('关于本站')} · {ts(data.site.name)}</title></svelte:head>

<h1>{ts(data.site.name)}</h1>

<div class="panel tiles">
	<Stat label={t('对局记录')} value={count(totals.games)} />
	<Stat label={t('攻略')} value={count(totals.guides)} />
	<Stat label={t('同步的社区站')} value={totals.peers} />
</div>

<div class="cols">
	<section class="panel block">
		<h2 class="section-title">{t('装上浮窗')}</h2>
		<p>{install[0]}<code>{t('酒馆罗盘.exe')}</code>{install[1]}</p>
		<p class="row"><Download release={data.release} gold other /></p>
		{#if !isDefault}
			<h2 class="section-title">{t('连上本站')}</h2>
			<p>{connect[0]}<code>{CONFIG}</code>{connect[1]}</p>
			<pre><code>"nodes": ["{DEFAULT_SITE}", "{origin}"]</code></pre>
		{/if}
		<h2 class="section-title">{t('你的对局')}</h2>
		<p>{upload[0]}<code>config.json</code>{upload[1]}<code>"share_enabled": false</code>{upload[2]}</p>
	</section>

	<section class="panel block">
		<h2 class="section-title">{t('同步的社区站')}</h2>
		<p>
			{t('没有中心服务器：每个社区站和浮窗都存着一份，互相同步。')}
			<a class="link" href={NODES}>{t('详细')}</a>
		</p>
		{#if data.nodes.peers.length}
			<table class="pt">
				<tbody>
					{#each data.nodes.peers as p (p.url)}
						<tr>
							<td class="url">{p.url.replace('https://', '')}</td>
							<td class="num faint">{p.checked ?? ''}</td>
							<td>
								{#if p.error}<span class="bad" title={p.error}>{t('连不上')}</span>{:else if p.checked}<span
										class="ok"
									>
										{t('正常')}
									</span>{:else}<span class="faint">{t('还没同步')}</span>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{/if}
		<p class="row">
			<a class="link" href={NODE_README}>{t('自己开一个社区站')}</a>
			<a class="link" href={PROTOCOL}>{t('开放接口')}</a>
		</p>
		<h2 class="section-title">{t('出牌 AI')}</h2>
		<p>
			{t('浮窗的出牌建议来自我们自己练的网络 Lodestar（北辰）。以前练的模型和测试集都公开，谁都可以接着练。')}
		</p>
		<p class="row">
			<a class="link" href={HUGGING_FACE}>{t('模型和测试集')}</a>
			<a class="link" href={LEADERBOARD}>{t('排行榜')}</a>
			<a class="link" href={TRAIN}>{t('一起练')}</a>
		</p>
	</section>
</div>

<style>
	h1 {
		margin: 0.1rem 0 1rem;
		font-size: 30px;
		font-weight: 750;
		letter-spacing: 0.04em;
	}
	.tiles {
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		gap: 1rem;
		padding: 0.9rem 1.2rem;
		margin-bottom: 1rem;
	}
	.cols {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 1rem;
		align-items: start;
	}
	.block {
		padding: 1rem 1.1rem;
		min-width: 0;
	}
	.block h2 {
		margin: 1.4rem 0 0.5rem;
	}
	.block h2:first-child {
		margin-top: 0;
	}
	.block p {
		margin: 0 0 0.6rem;
		color: var(--color-dim);
		font-size: 13.5px;
	}
	.faint {
		color: var(--color-faint);
	}
	.pt {
		width: 100%;
		margin-bottom: 0.8rem;
		border-collapse: collapse;
		font-size: 13.5px;
	}
	.pt td {
		padding: 0.4rem 0.4rem 0.4rem 0;
		border-bottom: 1px solid var(--color-grid);
	}
	.url {
		overflow-wrap: anywhere;
	}
	.ok {
		color: var(--color-ok);
	}
	.bad {
		color: var(--color-alert);
	}
	pre {
		margin: 0;
		padding: 0.7rem 0.8rem;
		background: var(--color-well);
		border: 1px solid var(--color-grid);
		border-radius: 8px;
		overflow-x: auto;
		font-size: 13px;
		line-height: 1.6;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
	}
	@media (max-width: 860px) {
		.cols {
			grid-template-columns: 1fr;
		}
		h1 {
			font-size: 26px;
		}
	}
</style>
