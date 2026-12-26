import { get } from '#lib/api.ts';
import type { GuideList, Heroes } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch }) => {
	const [heroes, guides] = await Promise.all([get<Heroes>(fetch, 'heroes'), get<GuideList>(fetch, 'guides')]);
	const active = guides.guides.filter((g) => g.status === 'active');
	return { heroes, guides: active.slice(0, 4), active: active.length };
};
