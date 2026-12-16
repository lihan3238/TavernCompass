import { get } from '#lib/api.ts';
import type { GuideList } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch, url }) => {
	const p = url.searchParams;
	const filters = {
		tribe: p.get('tribe') ?? '',
		sort: p.get('sort') ?? 'rank',
		q: p.get('q') ?? '',
		all: p.get('all') === '1'
	};
	const query = new URLSearchParams();
	if (filters.tribe) query.set('tribe', filters.tribe);
	if (filters.sort !== 'rank') query.set('sort', filters.sort);
	if (filters.q) query.set('q', filters.q);
	if (filters.all) query.set('all', '1');
	return { list: await get<GuideList>(fetch, `guides?${query}`), filters };
};
