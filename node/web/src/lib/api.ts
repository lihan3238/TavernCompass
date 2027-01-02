// Calls to this node's API. Every request goes to the same origin: the page makes no
// third-party requests.
import { error } from '@sveltejs/kit';
import { lang, t } from '#lib/i18n.ts';
import type { Release } from '#lib/types.ts';

type Fetch = typeof fetch;

// The language of the errors and hints that come back.
const ACCEPT = { accept: 'application/json', 'accept-language': lang };

/** GET /api/web/<path>; a failed request becomes the page's error (404 and its message kept). */
export async function get<T>(f: Fetch, path: string): Promise<T> {
	let r: Response;
	try {
		r = await f(`/api/web/${path}`, { headers: ACCEPT });
	} catch {
		error(503, t('连不上本站，请稍后再试'));
	}
	if (!r.ok) error(r.status, await detail(r));
	return (await r.json()) as T;
}

/** POST JSON, or ask with another method; returns the status and the parsed body (errors are the caller's to show). No answer
 * at all is an error like any other, of status 0. */
export async function post<T>(
	path: string,
	body: unknown,
	method = 'POST'
): Promise<{ ok: boolean; status: number; data: T & { error?: string; detail?: string } }> {
	let r: Response;
	try {
		r = await fetch(path, {
			method,
			headers: { 'content-type': 'application/json', ...ACCEPT },
			body: JSON.stringify(body)
		});
	} catch {
		const data = { error: t('连不上本站，请稍后再试') } as T & { error?: string };
		return { ok: false, status: 0, data };
	}
	let data: T & { error?: string; detail?: string };
	try {
		data = await r.json();
	} catch {
		data = { error: t('出错了（{status}）', { status: r.status }) } as T & { error?: string };
	}
	return { ok: r.ok, status: r.status, data };
}

/** The overlay's newest release as this site mirrors it (GET /release/latest.json), or
 * null when it mirrors none: the full downloads for new players (with the Python they run on). The
 * node serves only a manifest that passes update.manifest_body, and the overlay checks the
 * signature itself; the page only needs the file name to link to. */
export async function release(f: Fetch): Promise<Release | null> {
	try {
		const r = await f('/release/latest.json', { headers: { accept: 'application/json' } });
		if (!r.ok) return null;
		const body = JSON.parse((await r.json()).body);
		return { version: body.version, windows: body.full, mac: body.mac.full };
	} catch {
		return null;
	}
}

async function detail(r: Response): Promise<string> {
	try {
		const d = await r.json();
		if (typeof d.detail === 'string') return d.detail;
	} catch {
		/* not JSON */
	}
	return r.status === 404 ? t('没有这个页面') : t('出错了（{status}）', { status: r.status });
}
