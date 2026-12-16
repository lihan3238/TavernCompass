<script lang="ts">
	import { page } from '$app/state';
	import { count } from '#lib/format.ts';
	import Stat from '#lib/components/Stat.svelte';
	import type { PageData } from './$types';

	let { data }: { data: PageData } = $props();
	const t = $derived(data.nodes.totals);
	const origin = $derived(page.url.origin);

	const API: [string, string][] = [
		['GET /api/v2/node', '概况和关注的节点'],
		['GET /api/v2/buckets', '按种类和日期分桶：条数和编号哈希'],
		['POST /api/v2/ids', '桶里的编号'],
		['POST /api/v2/items/get', '按编号取条目'],
		['POST /api/v2/items', '提交签过名的条目'],
		['GET /api/v2/guides', '每条攻略线最好的版本，带全文'],
		['GET /api/v2/stats/heroes', '英雄统计']
	];
</script>

<svelte:head><title>节点与数据 · {data.site.name}</title></svelte:head>

<section class="head">
	<p class="eyebrow">去中心化</p>
	<h1>节点与数据</h1>
	<p class="sub">没有中心服务器 每条数据都带作者签名 谁转手都改不了</p>
</section>

<div class="panel tiles">
	<Stat label="对局" value={count(t.games)} />
	<Stat label="攻略" value={count(t.guides)} />
	<Stat label="条目" value={count(t.items)} sub="对局 轨迹 攻略 赞 撤回" />
	<Stat label="关注的节点" value={t.peers} />
</div>

<div class="cols">
	<section class="panel block">
		<h2 class="section-title">关注的节点</h2>
		{#if data.nodes.peers.length}
			<table class="pt">
				<thead><tr><th>节点</th><th>上次</th><th>状态</th></tr></thead>
				<tbody>
					{#each data.nodes.peers as p (p.url)}
						<tr>
							<td class="url">{p.url}</td>
							<td class="num faint">{p.checked ?? '—'}</td>
							<td>
								{#if p.error}<span class="bad" title={p.error}>出错</span>{:else if p.checked}<span
										class="ok"
									>
										正常
									</span>{:else}<span class="faint">未同步</span>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{:else}
			<p class="faint">还没有 站长用 <code>COMPASSNODE_PEERS</code> 设置</p>
		{/if}

		<h2 class="section-title gap">怎么用</h2>
		<ul class="how dots">
			<li>每个节点、每个浮窗都存一份完整数据 互相比对只补缺的 逐条重新核对签名</li>
			<li>一个节点关了 数据还在别的节点和每个玩家电脑上</li>
			<li>站长下架、屏蔽只影响本节点</li>
		</ul>
	</section>

	<section class="panel block">
		<h2 class="section-title">上传对局</h2>
		<p class="lead">浮窗 <code>config.json</code>：</p>
		<pre><code>"nodes": ["{origin}"]</code></pre>
		<p class="lead">右键菜单打开“上传对局到社区” 先看要传什么：</p>
		<pre><code>python -m taverncompass --share-preview</code></pre>

		<h2 class="section-title gap">开一个节点</h2>
		<pre><code
				>docker build -f node/Dockerfile -t compassnode .
docker run -d -p 127.0.0.1:8000:8000 -v compassnode-data:/data \
  -e COMPASSNODE_PEERS={origin} compassnode</code
			></pre>
		<p class="faint">详见仓库 <code>node/README.md</code></p>
	</section>
</div>

<section class="panel block api">
	<h2 class="section-title">开放数据</h2>
	<p class="faint">格式见仓库 <code>docs/protocol.md</code></p>
	<dl>
		{#each API as [path, what] (path)}
			<div>
				<dt><code>{path}</code></dt>
				<dd>{what}</dd>
			</div>
		{/each}
	</dl>
</section>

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
		grid-template-columns: repeat(4, 1fr);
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
	.api {
		margin-top: 1rem;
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
