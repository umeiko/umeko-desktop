// Exercise the actual packaged tool and JS engine without inspecting the desktop.
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';

const [modulePath, entry] = process.argv.slice(2);
const {registerComputerUse, resolveComputerUseEntry} = await import(pathToFileURL(modulePath));
assert.ok(resolveComputerUseEntry(entry));
let tool, prompts = 0;
const revoke = registerComputerUse({
  registerTool(value) { tool = value; },
  on() {},
}, {entry, canRun:() => true, language:() => 'en'});
const run = args => tool.execute('smoke', args, undefined, null, {
  hasUI:true, ui:{confirm:async () => ++prompts === 1},
});
try {
  assert.equal((await run({code:'const probe = 21; inspect(probe*2)'})).content[0].text, '42');
  assert.equal((await run({code:'inspect(probe)'})).content[0].text, '21');
  await run({reset:true});
  await assert.rejects(run({code:'inspect(1)'}), /DENIED/);
  assert.equal(prompts, 2);
} finally {
  revoke();
}
