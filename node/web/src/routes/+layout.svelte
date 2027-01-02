<script lang="ts">
	import '../app.css';
	import { onMount } from 'svelte';
	import { onNavigate } from '$app/navigation';
	import { navigating, page } from '$app/state';
	import Download from '#lib/components/Download.svelte';
	import Logo from '#lib/components/Logo.svelte';
	import { mountedNow } from '#lib/fresh.ts';
	import { english, OTHER, switchLang, t, ts } from '#lib/i18n.ts';
	import { HUGGING_FACE, REPO } from '#lib/links.ts';
	import type { Snippet } from 'svelte';
	import type { LayoutData } from './$types';

	let { data, children }: { data: LayoutData; children: Snippet } = $props();
	onMount(mountedNow);

	const NAV: [href: string, label: string][] = [
		['/', t('英雄')],
		['/guides', t('流派')],
		['/cards', t('卡牌')],
		['/nodes', t('关于')]
	];
	// A cross-fade between pages (not between filters of one page), where the browser has it.
	onNavigate((nav) => {
		if (!document.startViewTransition || nav.from?.route.id === nav.to?.route.id) return;
		if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
		return new Promise((resolve) => {
			const fade = document.startViewTransition(async () => {
				resolve();
				await nav.complete.catch(() => {}); // another page was asked for meanwhile
			});
			fade.ready.catch(() => {});
		});
	});

	const here = (href: string) => {
		const p = page.url.pathname;
		if (href === '/') return p === '/';
		if (href === '/guides') return p.startsWith('/guides') && p !== '/guides/new';
		return p.startsWith(href);
	};
</script>

<div class="progress" class:on={navigating.to !== null} aria-hidden="true"></div>

<header class="top">
	<div class="bar">
		<a href="/" class="brand">
			<Logo size={32} />
			<span class="nm">
				<span class="site">{ts(data.site.name)}</span>
				<span class="sub">{t('酒馆战棋攻略与统计')}</span>
			</span>
		</a>
		<nav aria-label={t('页面')}>
			{#each NAV as [href, label] (href)}
				<a {href} aria-current={here(href) ? 'page' : undefined}>{label}</a>
			{/each}
		</nav>
		<div class="acts">
			<button type="button" class="lang" lang={english ? 'zh-CN' : 'en'} onclick={switchLang}>{OTHER}</button>
			{#if !['/', '/nodes'].includes(page.url.pathname)}<span class="get">
					<Download release={data.release} version={false} />
				</span>{/if}
			<a
				href="/guides/new"
				class="btn btn-gold publish"
				aria-current={page.url.pathname === '/guides/new' ? 'page' : undefined}
			>
				{t('发布攻略')}
			</a>
		</div>
	</div>
</header>

<main class:busy={navigating.to !== null}>
	{@render children()}
</main>

<footer class="foot">
	<p>
		<a class="link" href={REPO}>{t('浮窗源码')}</a><a class="link" href={HUGGING_FACE}>Hugging Face</a>
	</p>
	<p>{t('卡牌名称与数据 © Blizzard Entertainment 本站与暴雪、网易无关')}</p>
</footer>

<style>
	.progress {
		position: fixed;
		inset: 0 0 auto;
		height: 2px;
		z-index: 50;
		background: linear-gradient(90deg, transparent, var(--color-gold), transparent);
		background-size: 40% 100%;
		background-repeat: no-repeat;
		opacity: 0;
		transition: opacity 0.2s;
	}
	.progress.on {
		opacity: 1;
		animation: slide 1s linear infinite;
	}
	@keyframes slide {
		from {
			background-position: -40% 0;
		}
		to {
			background-position: 140% 0;
		}
	}
	.top {
		position: sticky;
		top: 0;
		z-index: 30;
		backdrop-filter: blur(12px) saturate(1.2);
		background: rgb(16 13 10 / 0.78);
		border-bottom: 1px solid rgb(230 180 80 / 0.12);
	}
	.bar {
		max-width: 1200px;
		margin: 0 auto;
		display: flex;
		align-items: center;
		gap: 1.5rem;
		padding: 0.55rem 1.25rem;
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 0.6rem;
		flex: none;
	}
	.brand :global(svg) {
		flex: none;
	}
	.nm {
		display: grid;
		line-height: 1.2;
	}
	.site {
		font-weight: 700;
		font-size: 16px;
		color: var(--color-gold);
		letter-spacing: 0.04em;
	}
	.sub {
		font-size: 11px;
		color: var(--color-faint);
		letter-spacing: 0.06em;
	}
	nav {
		display: flex;
		gap: 0.25rem;
	}
	nav a {
		position: relative;
		padding: 0.4rem 0.8rem;
		border-radius: 8px;
		color: var(--color-dim);
		font-size: 15px;
		transition:
			color 0.15s,
			background 0.15s;
	}
	nav a:hover {
		color: var(--color-ink);
		background: rgb(255 255 255 / 0.04);
	}
	nav a[aria-current='page'] {
		color: var(--color-ink);
		font-weight: 600;
	}
	nav a[aria-current='page']::after {
		content: '';
		position: absolute;
		left: 0.8rem;
		right: 0.8rem;
		bottom: -0.58rem;
		height: 2px;
		border-radius: 2px;
		background: var(--color-gold);
		box-shadow: 0 0 12px rgb(230 180 80 / 0.6);
	}
	.acts {
		margin-left: auto;
		display: flex;
		align-items: center;
		gap: 0.5rem;
	}
	.lang {
		padding: 0.4rem 0.6rem;
		border: 0;
		border-radius: 8px;
		background: none;
		color: var(--color-dim);
		font-size: 13.5px;
		cursor: pointer;
		white-space: nowrap;
	}
	.lang:hover {
		color: var(--color-ink);
		background: rgb(255 255 255 / 0.04);
	}
	main {
		max-width: 1200px;
		margin: 0 auto;
		padding: 1.6rem 1.25rem 3rem;
		transition: opacity 0.2s;
	}
	main.busy {
		opacity: 0.6;
	}
	.foot {
		max-width: 1200px;
		margin: 0 auto;
		padding: 1.5rem 1.25rem 2.5rem;
		border-top: 1px solid var(--color-grid);
		font-size: 12.5px;
		color: var(--color-faint);
		display: flex;
		flex-wrap: wrap;
		gap: 0.3rem 1.5rem;
	}
	.foot p {
		margin: 0;
		display: flex;
		gap: 0.9rem;
		white-space: pre;
	}
	/* The English words are longer. */
	@media (max-width: 1000px) {
		:global(html[lang='en']) .bar {
			column-gap: 1rem;
		}
		:global(html[lang='en']) .brand {
			flex: 1;
			min-width: 0;
		}
		:global(html[lang='en']) .site {
			font-size: 14px;
			letter-spacing: 0;
		}
		:global(html[lang='en']) .sub,
		:global(html[lang='en']) .get {
			display: none;
		}
	}
	@media (max-width: 720px) {
		.bar {
			flex-wrap: wrap;
			gap: 0.4rem 0.75rem;
			padding: 0.5rem 0.9rem 0;
		}
		.brand {
			flex: 1;
			min-width: 0;
		}
		.sub {
			display: none;
		}
		.lang {
			padding-inline: 0.4rem;
		}
		.get {
			display: none;
		}
		.publish {
			padding: 0.35rem 0.75rem;
			font-size: 13.5px;
		}
		nav {
			order: 3;
			width: calc(100% + 1.8rem);
			margin: 0 -0.9rem;
			padding: 0 0.5rem;
			overflow-x: auto;
			scrollbar-width: none;
		}
		nav a {
			flex: 1;
			text-align: center;
			padding: 0.55rem 0.5rem 0.6rem;
		}
		nav a[aria-current='page']::after {
			bottom: 0;
			left: 25%;
			right: 25%;
		}
		main {
			padding: 1.1rem 0.9rem 2.5rem;
		}
		.foot {
			padding: 1.25rem 0.9rem 2rem;
		}
		.foot p {
			white-space: normal;
		}
	}
</style>
