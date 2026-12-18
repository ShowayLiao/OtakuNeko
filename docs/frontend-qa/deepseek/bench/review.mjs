// Record working-tree source, including uncommitted edits. Never touch Git index or app files.
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, lstatSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

const [action, id] = process.argv.slice(2);
if (!['start', 'finish'].includes(action) || !/^[a-zA-Z0-9_-]{1,48}$/.test(id ?? '')) {
  throw new Error('Usage from repository root: node docs/frontend-qa/deepseek/bench/review.mjs start|finish <new-id>');
}
if (!existsSync('frontend/src/components/chat/MessageList.tsx') ||
    execFileSync('git', ['rev-parse', '--show-prefix'], {encoding:'utf8'}).trim()) throw new Error('Run at repo root');
const root = join('frontend', '.artifacts', 'review-' + id);
const start = action === 'start';
if (start) {
  mkdirSync('frontend/.artifacts', { recursive: true });
  mkdirSync(root);
} else if (!existsSync(join(root, 'before.json'))) throw new Error('No baseline for this id');
const tag = start ? 'before' : 'after-' + Date.now();
const folder = join(root, tag);
mkdirSync(folder);
const files = execFileSync('git', ['ls-files','-z','--cached','--others','--exclude-standard','--','frontend/src','frontend/e2e','frontend/lab'], {encoding:'utf8'}).split('\0');
const hashes = Object.create(null);
for (const path of new Set(files)) {
  if (!/\.(?:css|tsx?|jsx?|mjs|html)$/.test(path) || !existsSync(path) || !lstatSync(path).isFile()) continue;
  const bytes = readFileSync(path);
  hashes[path] = createHash('sha256').update(bytes).digest('hex');
  const target = join(folder, path);
  mkdirSync(join(target, '..'), {recursive:true});
  writeFileSync(target, bytes, {flag:'wx'});
}
writeFileSync(join(root, tag+'.json'), JSON.stringify(hashes, null, 2), {flag:'wx'});
console.log(folder, Object.keys(hashes).length, 'files');
if (!start) {
  const before = JSON.parse(readFileSync(join(root,'before.json'), 'utf8'));
  const paths = [...new Set([...Object.keys(before), ...Object.keys(hashes)])].filter(p => before[p] !== hashes[p]);
  const result = spawnSync('git', ['-c','core.safecrlf=false','diff','--no-index','--no-ext-diff','--no-textconv','--','before',tag],
    {cwd:root, maxBuffer:16*1024*1024});
  if (result.error || ![0,1].includes(result.status)) throw result.error ?? new Error(result.stderr.toString());
  const diff = join(root,tag+'.diff');
  writeFileSync(diff,result.stdout,{flag:'wx'});
  console.log(paths.length,'changed paths (may include concurrent edits)',paths.join('\n'));
  console.log('Local review diff:',diff);
}
