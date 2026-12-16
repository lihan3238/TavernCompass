import { get } from '#lib/api.ts';
import type { CardPage } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch, params }) => ({
	card: await get<CardPage>(fetch, `cards/${encodeURIComponent(params.name)}`)
});
