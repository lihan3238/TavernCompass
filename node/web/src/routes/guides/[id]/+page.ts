import { get } from '#lib/api.ts';
import type { Guide } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch, params }) => ({
	guide: await get<Guide>(fetch, `guides/${encodeURIComponent(params.id)}`)
});
