// Calls to this node's API. Every request goes to the same origin: the page makes no
// third-party requests.
import { error } from '@sveltejs/kit';

type Fetch = typeof fetch;

/** GET /api/v2/web/<path>; a failed request becomes the page's error (404 and its message kept). */
export async function get<T>(f: Fetch, path: string): Promise<T> {
	let r: Response;
	try {
		r = await f(`/api/v2/web/${path}`, { headers: { accept: 'application/json' } });
	} catch {
		error(503, '连不上节点');
	}
	if (!r.ok) error(r.status, await detail(r));
	return (await r.json()) as T;
}

/** POST JSON; returns the status and the parsed body (errors are the caller's to show). */
export async function post<T>(
	path: string,
	body: unknown
): Promise<{ ok: boolean; status: number; data: T & { error?: string; detail?: string } }> {
	const r = await fetch(path, {
		method: 'POST',
		headers: { 'content-type': 'application/json', accept: 'application/json' },
		body: JSON.stringify(body)
	});
	let data: T & { error?: string; detail?: string };
	try {
		data = await r.json();
	} catch {
		data = { error: `出错了（${r.status}）` } as T & { error?: string };
	}
	return { ok: r.ok, status: r.status, data };
}

async function detail(r: Response): Promise<string> {
	try {
		const d = await r.json();
		if (typeof d.detail === 'string') return d.detail;
	} catch {
		/* not JSON */
	}
	return r.status === 404 ? '没有这个页面' : `出错了（${r.status}）`;
}
