import { get } from '#lib/api.ts';
import type { Guide, Pool } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch, url }) => {
	const base = url.searchParams.get('base') ?? '';
	const [pool, draft, guide] = await Promise.all([
		get<Pool>(fetch, 'pool'),
		base ? get<{ text: string }>(fetch, `guides/${encodeURIComponent(base)}/draft`) : null,
		base ? get<Guide>(fetch, `guides/${encodeURIComponent(base)}`) : null
	]);
	return {
		pool,
		base,
		text: draft?.text ?? '',
		baseName: guide?.name ?? '',
		baseAuthor: guide?.author ?? ''
	};
};
