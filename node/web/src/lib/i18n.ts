// The pages in Chinese or English. The Chinese text is the key: t('流派攻略') is itself in Chinese and
// looked up in en.ts in English. The language is decided once as the page loads and switching reloads
// it, so nothing here is reactive.
import { browser } from '$app/env';
import { en } from './en.ts';

export type Lang = 'zh' | 'en';
type Params = Record<string, string | number>;

const KEY = 'lang';

function decide(): Lang {
	if (!browser) return 'zh';
	try {
		const chosen = localStorage.getItem(KEY);
		if (chosen === 'zh' || chosen === 'en') return chosen;
	} catch {
		/* a browser that keeps nothing: its own language */
	}
	return (navigator.languages?.[0] ?? navigator.language).toLowerCase().startsWith('zh') ? 'zh' : 'en';
}

export const lang: Lang = decide();
export const english = lang === 'en';

/** What the switch shows: the other language's own name (EN, 中文). */
export const OTHER = english ? '\u4e2d\u6587' : 'EN';

export function switchLang(): void {
	try {
		localStorage.setItem(KEY, english ? 'zh' : 'en');
	} catch {
		return;
	}
	location.reload();
}

/** {name} is a value; {name:one|many} the word that goes with that count. */
const fill = (s: string, params: Params): string =>
	s.replace(/\{(\w+)(?::([^|}]*)\|([^}]*))?\}/g, (whole, k, one, many) =>
		one === undefined ? String(params[k] ?? whole) : Number(params[k]) === 1 ? one : many
	);

const table: Record<string, string> = en;

const look = (of: Record<string, string>, key: string): string => (Object.hasOwn(of, key) ? of[key] : key);

/** The English of a Chinese text, or the text itself where there is none. */
export const inEnglish = (zh: string): string => look(table, zh);

/** A text of the pages. A key that en.ts lacks does not compile. */
export const t = (zh: keyof typeof en, params: Params = {}): string => fill(english ? en[zh] : zh, params);

/** A text with markup of its own inside: what stands before, between and after its {x} and {y}. */
export const words = (text: string): string[] => text.split(/\{[xy]\}/);

/** A text the server sends in Chinese (a reason, the site's default name): not every one is known. */
export const ts = (zh: string): string => (english ? inEnglish(zh) : zh);

export const list = (names: string[]): string => names.join(english ? ', ' : '、');

/** The English of names, which come in Chinese everywhere else (GET /api/web/names): cards, heroes
 * and tribes, guides by the first 12 digits of their ids, and who signs this project's own guides. */
export interface Names {
	cards: Record<string, string>;
	guides: Record<string, string>;
	authors: Record<string, string>;
}
let names: Names = { cards: {}, guides: {}, authors: {} };
export const setNames = (n: Names): void => {
	names = n;
};

/** A card, hero or tribe. Its Chinese name is its key everywhere, in addresses too. */
export const nm = (zh: string): string => look(names.cards, zh);
export const authorName = (name: string): string => look(names.authors, name);
export const guideName = (id: string, name: string): string => names.guides[id.slice(0, 12)] ?? name;

/** Whether a search finds one of these names. */
export const found = (word: string, ...all: string[]): boolean => {
	const w = word.trim().toLowerCase();
	return all.some((s) => s.toLowerCase().includes(w));
};

if (browser && english) {
	document.documentElement.lang = 'en';
	document.title = t('酒馆罗盘社区'); // the shell's, until a page sets its own
}
