// The node's web app: a single-page app built into ../compassnode/static, which the node serves
// for every page path (node/compassnode/app.py). `pnpm dev` proxies the API to a running node.
import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

/** A version that changes only with the sources, so a rebuild of the same sources is byte-identical. */
function sourceHash(): string {
	const hash = createHash('sha256');
	const walk = (dir: string) => {
		for (const name of readdirSync(dir).sort()) {
			const path = join(dir, name);
			if (statSync(path).isDirectory()) walk(path);
			else hash.update(path).update(readFileSync(path));
		}
	};
	walk('src');
	walk('static');
	hash.update(readFileSync('pnpm-lock.yaml'));
	return hash.digest('hex').slice(0, 12);
}

export default defineConfig({
	plugins: [
		sveltekit({
			adapter: adapter({
				pages: '../compassnode/static',
				assets: '../compassnode/static',
				fallback: 'index.html',
				strict: false
			}),
			version: { name: sourceHash() },
			output: { bundleStrategy: 'single' }, // one script and one style sheet: the whole app is small
			compilerOptions: { runes: true }
		})
	],
	server: {
		proxy: {
			'/api': process.env.COMPASSNODE_URL ?? 'http://127.0.0.1:8000',
			'^/guides/[0-9a-f]{12}\\.txt$': process.env.COMPASSNODE_URL ?? 'http://127.0.0.1:8000'
		}
	}
});
