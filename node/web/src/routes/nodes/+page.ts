import { get } from '#lib/api.ts';
import type { Nodes } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch }) => ({ nodes: await get<Nodes>(fetch, 'nodes') });
