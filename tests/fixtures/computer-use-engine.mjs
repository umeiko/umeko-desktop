// Protocol double only. Never controls an application or evaluates a cell.
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
assert.equal(process.argv[2], 'serve');
assert.equal(process.env.UMEKO_TEST_PRIVATE, undefined);
const png = 'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAACXBIWXMAAA9hAAAPYQGoP6dpAAAAKElEQVRIie3NMQEAAAjDMMC/ZzDBvlRA01vZJvwHAAAAAAAAAAAAbx2jxAE/0VKtIwAAAABJRU5ErkJggg==';
const output = message => console.log(JSON.stringify(message));
const ok = (id, text, image = false) => output({id, result:{content:[
  {type:'text', text}, ...(image ? [{type:'image', mimeType:'image/png', data:png}] : []),
]}});
const grants = new Set();
let pending, ended = 0;
for await (const line of createInterface({input:process.stdin})) {
  const {id, method, params, continuousActivity, screenControl} = JSON.parse(line);
  if (method === 'endActivity') {
    assert.equal(id, undefined);
    ended++;
  } else if (params.code === 'display-grant') {
    assert.equal('screenControl' in params, false);
    ok(id, screenControl === true ? 'display' : 'window');
  } else if (params.code === 'continuous') {
    assert.equal(continuousActivity, true);
    output({id, supportsEndActivity:true, result:{content:[{type:'text',text:'active'}]}});
  } else if (params.code === 'ended') {
    ok(id, String(ended));
  } else if (method === 'reset') {
    assert.deepEqual(params, {});
    grants.clear();
    ok(id, 'reset complete');
  } else if (method === 'approvalResult') {
    assert.equal(params.requestId, String(pending.id));
    if (pending.appId === 'session-control') assert.equal(params.sessionControl, true);
    else assert.equal('sessionControl' in params, false);
    if (params.allowed === true) {
      grants.add(pending.appId);
      ok(pending.id, 'approved ' + pending.appId, true);
    } else output({id:pending.id, error:{code:'DENIED', message:'Access denied'}});
    pending = undefined;
  } else if (params.code === 'native-stop') {
    output({id, error:{code:'denied', message:'Stopped by user'}});
  } else if (params.code === 'hang') {
    continue;
  } else if (params.code === 'bad-id') {
    ok(id + 1, 'unexpected');
  } else if (params.code === 'oversized') {
    ok(id, '图'.repeat(4 * 1024 * 1024));
  } else if (params.code === 'desktop-env') {
    assert.equal(process.env.XDG_SESSION_TYPE, 'wayland');
    assert.equal(process.env.AT_SPI_BUS_ADDRESS, 'unix:path=/fixture/atspi');
    ok(id, 'desktop env preserved');
  } else if (params.code === 'pid') {
    ok(id, String(process.pid));
  } else if (grants.has(params.code)) {
    ok(id, 'retained ' + params.code);
  } else {
    assert.equal(method, 'run');
    pending = {id, appId:params.code};
    output({method:'approval', params:{requestId:String(id), appId:params.code, name:'示例编辑器',
      ...(params.code === 'session-control' ? {supportsSessionControl:true} : {})}});
  }
}
