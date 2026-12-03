import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const heap = process.env.NODE_BUILD_HEAP_MB || '12288';
if (!/^[1-9]\d*$/.test(heap)) {
	console.error('NODE_BUILD_HEAP_MB must be a positive integer.');
	process.exit(1);
}

const vite = fileURLToPath(new URL('../node_modules/vite/bin/vite.js', import.meta.url));
const result = spawnSync(
	process.execPath,
	[`--max-old-space-size=${heap}`, vite, 'build', ...process.argv.slice(2)],
	{ stdio: 'inherit' }
);

if (result.error) console.error(result.error.message);
process.exit(result.status ?? 1);
