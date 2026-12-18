// Run from the repository root. Source files and production configuration are untouched.
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { join, basename } from 'node:path';
import { fileURLToPath } from 'node:url';

const cwd = join(process.cwd(), 'frontend');
const vitest = join(cwd, 'node_modules/vitest/vitest.mjs');
if (!existsSync(vitest) || !existsSync(join(cwd, 'src/components/chat/MessageList.tsx'))) {
  throw new Error('Run at repo root with frontend dependencies already installed.');
}
const tmp = join(cwd, '.tmp');
mkdirSync(tmp, { recursive: true });
const dir = mkdtempSync(join(tmp, 'genui-profile-'));
const rel = '.tmp/' + basename(dir);
const spec = 'message-list.test.tsx';
copyFileSync(fileURLToPath(new URL(spec, import.meta.url)), join(dir, spec));
writeFileSync(join(dir, 'vitest.config.ts'), `
import base from '../../vitest.config'
export default { ...base, test: { ...base.test, include: ['${rel}/${spec}'] } }
`);
console.log('Node', process.version, 'cwd', cwd, 'scratch', rel);
const res = spawnSync(process.execPath, [vitest, 'run', '--config', rel + '/vitest.config.ts',
  '--reporter', 'verbose', '--silent=false'], {
  cwd, stdio: 'inherit', env: { ...process.env, TEMP: tmp, TMP: tmp, TMPDIR: tmp }
});
if (res.error) throw res.error;
process.exitCode = res.status ?? 1;
