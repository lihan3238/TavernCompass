// A page opened again shows at once, from this browser's own copy: the shell, its script and the last answers.
// Each answer is asked for again behind it, and one that changed replaces it on the page (lib/fresh.ts). The first
// visit, and whatever is no page and no data of the app, go to the network.
import { dev, version } from '$app/env';
import { assets, immutable } from '$app/manifest';
import { self } from '$app/service-worker';

const APP = `app-${version}`; // one build's shell and script, together
const DATA = `data-${version}`;
const KEPT = 200; // answers; the oldest go

const isData = (path: string) => path.startsWith('/api/web/') || path === '/release/latest.json';
const isPage = (path: string) => !path.startsWith('/api/') && !/\.\w+$/.test(path);

async function install() {
	const app = await caches.open(APP);
	await app.addAll([...immutable, ...assets].map((f) => new URL(f.path, self.location.origin).href));
	const text = await (await fetch('/', { cache: 'no-cache' })).text();
	if (!immutable.some((f) => text.includes(f.path))) throw new Error('the shell of another build');
	await app.put('/', new Response(text, { headers: { 'content-type': 'text/html; charset=utf-8' } }));
	await self.skipWaiting();
}

async function activate() {
	for (const name of await caches.keys()) if (name !== APP && name !== DATA) await caches.delete(name);
	await self.clients.claim();
}

async function tell(message: unknown) {
	for (const page of await self.clients.matchAll({ type: 'window' })) page.postMessage(message);
}

/** Asks the node, and keeps the answer; `before` is the one the page got already. */
async function ask(request: Request, before: string | null): Promise<Response> {
	const answer = await fetch(request, { cache: 'no-cache' }); // a 304 when nothing changed
	const serves = answer.headers.get('x-web-version');
	if (serves && serves !== version) {
		// the node has a newer app, whose answers this one may not know: the next load is the network's
		await caches.delete(APP);
		await caches.delete(DATA);
		await tell({ version: serves });
		return answer;
	}
	const data = await caches.open(DATA);
	if (answer.ok) {
		const now = await answer.clone().text();
		await data.delete(request); // so that the oldest are first
		await data.put(request, answer.clone());
		if (before !== null && before !== now) await tell('changed');
		for (const old of (await data.keys()).slice(0, -KEPT)) await data.delete(old);
	} else if (answer.status === 404 && (await data.delete(request))) await tell('changed');
	return answer;
}

async function answer(request: Request, event: FetchEvent): Promise<Response> {
	const kept = await (await caches.open(DATA)).match(request, { ignoreVary: true });
	if (!kept) return ask(request, null);
	const before = await kept.clone().text();
	event.waitUntil(ask(request, before).catch(() => undefined)); // the node is away: the copy stands
	return kept;
}

/** Publishing, liking and taking back show at once: nothing kept from before them. */
async function post(request: Request): Promise<Response> {
	const answer = await fetch(request);
	if (answer.ok) await caches.delete(DATA);
	return answer;
}

if (!dev) {
	self.addEventListener('install', (event) => event.waitUntil(install()));
	self.addEventListener('activate', (event) => event.waitUntil(activate()));
	self.addEventListener('fetch', (event) => {
		const { request } = event;
		const { origin, pathname } = new URL(request.url);
		if (origin !== self.location.origin) return;
		if (request.method !== 'GET') {
			if (isData(pathname) && !pathname.endsWith('/check')) event.respondWith(post(request));
			return;
		}
		if (isData(pathname)) event.respondWith(answer(request, event));
		else if (request.mode === 'navigate' && isPage(pathname))
			event.respondWith(caches.match('/', { cacheName: APP }).then((shell) => shell ?? fetch(request)));
		else if (pathname.startsWith('/_app/immutable/') || pathname === '/favicon.svg')
			event.respondWith(caches.match(request).then((file) => file ?? fetch(request)));
	});
}
