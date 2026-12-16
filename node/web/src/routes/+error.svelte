<script lang="ts">
	import { page } from '$app/state';
	import Empty from '#lib/components/Empty.svelte';
</script>

<svelte:head><title>{page.status}</title></svelte:head>

<Empty title={page.error?.message ?? '出错了'}>
	<p class="num" style="color: var(--color-faint)">{page.status}</p>
	<p><a class="link" href="/">回首页</a> <a class="link" href="/guides">看流派攻略</a></p>
</Empty>
