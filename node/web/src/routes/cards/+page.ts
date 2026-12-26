import { get } from '#lib/api.ts';
import type { CardList } from '#lib/types.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ fetch }) => ({ list: await get<CardList>(fetch, 'cards') });
