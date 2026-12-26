// Numbers as the pages print them: short, no hedging words (docs/overlay.md, 界面).

export const pct = (x: number | null | undefined, digits = 0): string =>
	x == null ? '—' : `${(x * 100).toFixed(digits)}%`;

export const place = (x: number | null | undefined, digits = 2): string =>
	x == null ? '—' : x.toFixed(digits);

/** A signed place difference: "−0.32", "+0.10" (a real minus sign). */
export const signed = (x: number | null | undefined, digits = 2): string => {
	if (x == null) return '—';
	const s = Math.abs(x).toFixed(digits);
	return Number(s) === 0 ? s : x < 0 ? `−${s}` : `+${s}`;
};

export const count = (n: number): string => n.toLocaleString('zh-CN');

export const sum = (xs: number[]): number => xs.reduce((a, b) => a + b, 0);

/** Below this many games a figure is shown dimmed with its count. */
export const THIN = 5;

/** The tier a rating shows, with "?" while tentative. */
export const tierText = (tier: string | null, firm: boolean): string =>
	tier ? `${tier}${firm ? '' : '?'}` : '';

/** Rows a long table or list shows before it is opened up. */
export const PAGE = 60;
export const PAGE_PHONE = 20;

/** Below this width tables become lists (the pages' CSS has the same number). */
export const PHONE = '(max-width: 860px)';
