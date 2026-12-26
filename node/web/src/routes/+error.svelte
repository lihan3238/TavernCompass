<script lang="ts">
	import { page } from '$app/state';
	import Empty from '#lib/components/Empty.svelte';

	const what = $derived(page.route.id === null ? '没有这个页面' : (page.error?.message ?? '出错了'));
</script>

<svelte:head><title>{what}</title></svelte:head>

<Empty title={what}>
	<p class="num" style="color: var(--color-faint)">{page.status}</p>
	<p><a class="link" href="/">回首页</a> <a class="link" href="/guides">看流派攻略</a></p>
</Empty>
