// Local offline regression probes. Use only existing ChatInput test setup and stubs.
import {mkdtempSync,readFileSync,writeFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {resolve,join} from 'node:path';
const cwd=resolve('frontend'),dir=mkdtempSync(join(cwd,'.tmp','audit-g2-'));
const setup=readFileSync(join(cwd,'src/components/chat/ChatInput.uiSelection.test.tsx'),'utf8').split('describe("ChatInput interactive-card selections"')[0].replaceAll('"./','"@/components/chat/');
if(!setup.includes("function chips(")||setup.includes('  it("')) throw Error("Review ChatInput test setup");
writeFileSync(join(dir,'review.test.tsx'),setup+readFileSync(new URL('cases.tsx',import.meta.url),'utf8'));
writeFileSync(join(dir,'vitest.config.ts'),"import base from '../../vitest.config'; export default {...base,root:__dirname,test:{...base.test,include:['review.test.tsx']}}");
const out=spawnSync(process.execPath,['node_modules/vitest/vitest.mjs','run','--config',join(dir,'vitest.config.ts'),'--reporter=verbose'],{cwd,stdio:'inherit',env:{...process.env,TEMP:dir,TMP:dir,TMPDIR:dir}});
if(out.error)throw out.error;
process.exitCode=out.status??1;
