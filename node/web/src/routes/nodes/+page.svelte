<script lang="ts">
	import { page } from '$app/state';
	import { count } from '#lib/format.ts';
	import Download from '#lib/components/Download.svelte';
	import Stat from '#lib/components/Stat.svelte';
	import { DEFAULT_SITE, NODE_README, PROTOCOL, RELEASES } from '#lib/links.ts';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const t = $derived(data.nodes.totals);
	const origin = $derived(page.url.origin);
	const isDefault = $derived(origin === DEFAULT_SITE);

	// For people writing their own client; the formats are in docs/protocol.md.
	const API: [string, string][] = [
		['GET /api/v3/node', '站名、数据量、同步的社区站'],
		['GET /api/v3/buckets', '按种类和日期（对局和轨迹再按编号最后一位）分组的条数和编号哈希（同步用）'],
		['POST /api/v3/ids', '某几组里的条目编号，可以只要上次以后新到的'],
		['POST /api/v3/items/get', '按编号取条目（压缩好的二进制）'],
		['POST /api/v3/items', '提交签了名的条目（压缩好的二进制）'],
		['POST /api/v3/announce', '介绍知道的社区站（社区站也报上自己的网址），核对后加入同步'],
		['GET /api/v3/guides', '每篇攻略实战最好的版本，带全文'],
		['GET /api/v3/stats/heroes', '英雄统计（hero_stats.json 的格式）'],
		['GET /api/v2/release/latest.json', '浮窗最新版本的镜像']
	];
</script>

<svelte:head><title>关于本站 · {data.site.name}</title></svelte:head>

<section class="head">
	<p class="eyebrow">关于本站</p>
	<h1>{data.site.name}</h1>
	<p class="sub">酒馆罗盘浮窗的社区站：玩家写的流派攻略，按真实对局算出的攻略评级，英雄和卡牌统计</p>
</section>

<div class="panel tiles">
	<Stat label="对局" value={count(t.games)} sub="玩家匿名上传" />
	<Stat label="攻略" value={count(t.guides)} />
	<Stat label="同步的社区站" value={t.peers} />
</div>

<div class="cols">
	<section class="panel block">
		<h2 class="section-title">怎么参与</h2>
		<ol class="steps">
			<li>
				<h3>装上浮窗</h3>
				<p>
					酒馆罗盘是国服酒馆战棋的开源浮窗（Windows）：致命提醒、战斗模拟、对手阵容、流派攻略提示。下载后解压，
					双击文件夹里的 <code>酒馆罗盘.exe</code>，不用另装 Python。
				</p>
				<p class="row">
					<Download release={data.release} gold /><a class="link" href={RELEASES}>GitHub 发布页</a>
				</p>
			</li>
			<li>
				<h3>连上本站</h3>
				{#if isDefault}
					<p>
						浮窗默认就连本站，社区攻略和统计会自动同步过来。不想连，在浮窗的 <code>config.json</code> 里写
						<code>"nodes": []</code>。
					</p>
				{:else}
					<p>
						浮窗默认连 <a class="link" href={DEFAULT_SITE}>
							{DEFAULT_SITE.replace('https://', '')}
						</a>。要同时连本站，在
						<code>%APPDATA%\TavernCompass\config.json</code> 里写：
					</p>
					<pre><code>"nodes": ["{DEFAULT_SITE}", "{origin}"]</code></pre>
				{/if}
			</li>
			<li>
				<h3>你的对局 <span class="faint">默认匿名上传</span></h3>
				<p>
					装上浮窗，你打的每一局就会匿名算进英雄统计和攻略评级，也帮出牌 AI
					学习。上传的记录不带昵称、账号和具体时间，
					每局用一把新密钥签名，别人没法把你的几局连到一起。不想上传，在浮窗的 <code>config.json</code> 里写
					<code>"share_enabled": false</code>。
				</p>
				<p class="faint">想先看会传什么：在浮窗的文件夹里运行 <code>run-console.bat --share-preview</code></p>
			</li>
			<li>
				<h3>写攻略</h3>
				<p>
					点右上角“<a class="link" href="/guides/new">
						发布攻略
					</a>”，或在别人的攻略上点“改进这篇”。攻略会传到所有社区站和浮窗，评级看走这个流派的人实际打到第几名。
				</p>
			</li>
		</ol>
	</section>

	<section class="panel block">
		<h2 class="section-title">数据归谁</h2>
		<ul class="how dots">
			<li>
				没有中心服务器：每个社区站都存着一份完整数据，每个浮窗也存着全部攻略和最近的对局，互相同步，只补自己缺的
			</li>
			<li>每条数据都带发布者的数字签名，改一个字签名就对不上：谁转手都改不了，也冒充不了别人</li>
			<li>本站关了，数据还在别的社区站和每个玩家的电脑上</li>
			<li>站长只能在自己的站上下架攻略、屏蔽捣乱的人，删不掉别处的副本</li>
		</ul>

		<h2 class="section-title gap">同步的社区站</h2>
		{#if data.nodes.peers.length}
			<table class="pt">
				<thead><tr><th>社区站</th><th>上次同步</th><th>状态</th></tr></thead>
				<tbody>
					{#each data.nodes.peers as p (p.url)}
						<tr>
							<td class="url">{p.url}</td>
							<td class="num faint">{p.checked ?? '—'}</td>
							<td>
								{#if p.error}<span class="bad" title={p.error}>连不上</span>{:else if p.checked}<span
										class="ok"
									>
										正常
									</span>{:else}<span class="faint">还没同步</span>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{:else}
			<p class="faint">本站还没有和别的社区站同步</p>
		{/if}

		<h2 class="section-title gap">自己开一个社区站</h2>
		<p class="lead">
			任何人都能开，一台小服务器就够。开起来以后自动和本站互相同步，第一次同步就会拿到本站的全部数据；写上自己的网址，别的社区站和浮窗也会自己找到它；不写的话，同时连着它和本站的浮窗也会把它介绍给本站。以后的新版本它自己会换上。
		</p>
		<pre><code
				>docker build -f node/Dockerfile -t compassnode .
docker run -d --restart unless-stopped -p 127.0.0.1:8000:8000 -v compassnode-data:/data \
  -e COMPASSNODE_PEERS={origin} -e COMPASSNODE_URL=https://你的网址 compassnode</code
			></pre>
		<p class="faint">
			在 TavernCompass 源码的根目录里运行 详见 <a class="link" href={NODE_README}>开站说明</a>
		</p>
	</section>
</div>

<details class="panel block api">
	<summary>给开发者：开放接口</summary>
	<p class="faint">数据格式见 <a class="link" href={PROTOCOL}>docs/protocol.md</a></p>
	<dl>
		{#each API as [path, what] (path)}
			<div>
				<dt><code>{path}</code></dt>
				<dd>{what}</dd>
			</div>
		{/each}
	</dl>
</details>

<style>
	.head {
		margin-bottom: 1rem;
	}
	h1 {
		margin: 0.1rem 0 0.2rem;
		font-size: 30px;
		font-weight: 750;
		letter-spacing: 0.04em;
	}
	.sub {
		margin: 0;
		color: var(--color-dim);
		font-size: 13.5px;
		white-space: pre-wrap;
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
		margin: 0 0 0.7rem;
	}
	.gap {
		margin-top: 1.4rem !important;
	}
	.faint {
		color: var(--color-faint);
		font-size: 13px;
	}
	.pt {
		width: 100%;
		border-collapse: collapse;
		font-size: 13.5px;
	}
	.pt th {
		text-align: left;
		font-weight: 500;
		font-size: 12.5px;
		color: var(--color-faint);
		padding: 0.3rem 0.4rem;
		border-bottom: 1px solid var(--color-line);
	}
	.pt td {
		padding: 0.4rem;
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
	.how {
		margin: 0;
		padding-left: 1.1rem;
		color: var(--color-dim);
		font-size: 13.5px;
		white-space: pre-wrap;
		display: grid;
		gap: 0.3rem;
	}
	.lead {
		margin: 0 0 0.4rem;
		color: var(--color-dim);
		font-size: 13.5px;
		white-space: pre-wrap;
	}
	pre {
		margin: 0 0 0.8rem;
		padding: 0.7rem 0.8rem;
		background: var(--color-well);
		border: 1px solid var(--color-grid);
		border-radius: 8px;
		overflow-x: auto;
		font-size: 13px;
		line-height: 1.6;
	}
	.steps {
		margin: 0;
		padding: 0;
		list-style: none;
		counter-reset: step;
		display: grid;
		gap: 1.1rem;
	}
	.steps li {
		counter-increment: step;
		position: relative;
		padding-left: 2.1rem;
		color: var(--color-dim);
		font-size: 13.5px;
	}
	.steps li::before {
		content: counter(step);
		position: absolute;
		left: 0;
		top: 0.1rem;
		width: 1.45rem;
		height: 1.45rem;
		border-radius: 50%;
		display: grid;
		place-items: center;
		font-size: 12.5px;
		font-weight: 700;
		color: var(--color-gold);
		border: 1px solid var(--color-gold-soft);
	}
	.steps h3 {
		margin: 0 0 0.25rem;
		font-size: 15px;
		color: var(--color-ink);
	}
	.steps p {
		margin: 0 0 0.45rem;
	}
	.steps pre {
		margin-bottom: 0.3rem;
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.5rem 1rem;
	}
	.api {
		margin-top: 1rem;
	}
	.api summary {
		cursor: pointer;
		font-weight: 600;
		color: var(--color-dim);
	}
	.api[open] summary {
		margin-bottom: 0.6rem;
	}
	.api dl {
		margin: 0.6rem 0 0;
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 0.35rem 1.2rem;
		font-size: 13.5px;
	}
	.api dl div {
		display: contents;
	}
	.api dt code {
		color: var(--color-gold);
	}
	.api dd {
		margin: 0;
		color: var(--color-dim);
	}
	@media (max-width: 860px) {
		.cols {
			grid-template-columns: 1fr;
		}
		.tiles {
			grid-template-columns: repeat(2, 1fr);
		}
		.api dl {
			grid-template-columns: 1fr;
			gap: 0.1rem;
		}
		.api dd {
			margin-bottom: 0.5rem;
		}
		h1 {
			font-size: 26px;
		}
	}
</style>
