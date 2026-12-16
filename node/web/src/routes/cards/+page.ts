import { get } from '#lib/api.ts';
import type { CardList } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch, url }) => {
	const tier = Number(url.searchParams.get('tier')) || 0;
	return { list: await get<CardList>(fetch, tier ? `cards?tier=${tier}` : 'cards'), tier };
};
