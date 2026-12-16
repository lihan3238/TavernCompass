import { get } from '#lib/api.ts';
import type { Site } from '#lib/types.ts';
import type { LayoutLoad } from './$types';

// A single-page app: the node serves the same shell for every page path and the data from
// /api/v2/web/.
export const ssr = false;
export const prerender = false;

export const load: LayoutLoad = async ({ fetch }) => ({ site: await get<Site>(fetch, 'site') });
