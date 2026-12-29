import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {createInterface} from 'node:readline';
import {once} from 'node:events';
import {mkdtempSync,mkdirSync,writeFileSync,readFileSync} from 'node:fs';
import {rm} from 'node:fs/promises';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';
const root=fileURLToPath(new URL('../',import.meta.url));
const png='iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAACXBIWXMAAA9hAAAPYQGoP6dpAAAAKElEQVRIie3NMQEAAAjDMMC/ZzDBvlRA01vZJvwHAAAAAAAAAAAAbx2jxAE/0VKtIwAAAABJRU5ErkJggg==';
test('real Pi sends native images and uses auxiliary vision only through model tool calls', {timeout:60000},async t=>{
  const dir=mkdtempSync(join(tmpdir(),'umeko-vision-'));
  const agentDir=join(dir,'agent');mkdirSync(agentDir);
  writeFileSync(join(agentDir,'settings.json'),JSON.stringify({retry:{enabled:false},cacheWarming:'off'}));
  const path=join(dir,'image.png');writeFileSync(path,Buffer.from(png,'base64'));
  mkdirSync(join(agentDir,'extensions'));
  writeFileSync(join(agentDir,'extensions','images.mjs'),`export default pi => {
    pi.on('before_agent_start', event => {
      if(event.prompt === 'custom image') return {message:{customType:'fixture-image',display:false,
        content:[{type:'text',text:'Describe this custom image'},{type:'image',mimeType:'image/png',data:${JSON.stringify(png)}}]}};
    });
    pi.on('before_provider_request', event => {
      const payload=event.payload;
      if(!JSON.stringify(payload.messages).includes('late payload image')) return;
      return {...payload,fixture_marker:'extension preserved',messages:[...payload.messages,
        {role:'user',content:[{type:'text',text:'Late extension image'},
          {type:'image_url',image_url:{url:'data:image/png;base64,${png}'}}]}]};
    });
  };`);
  writeFileSync(join(agentDir,'settings.json'),JSON.stringify({retry:{enabled:false},cacheWarming:'off',
    extensions:[join(agentDir,'extensions','images.mjs')]}));
  const requests=[],errors=[];
  let calls=0;
  let enteredCancel,closedCancel;
  const cancelEntered=new Promise(resolve=>enteredCancel=resolve);
  const cancelClosed=new Promise(resolve=>closedCancel=resolve);
  const server=createServer(async(req,res)=>{
    let raw='';for await(const part of req)raw+=part;
    const body=JSON.parse(raw);requests.push(body);
    let delta={role:'assistant',content:'complete'},reason='stop';
    if(body.model==='eyes') {
      assert.equal(body._umeko_provider,'vision-provider');assert.equal(body.tools,undefined);
      assert.equal(body._umeko_auxiliary,true);
      if(JSON.stringify(body.messages).includes('cancel helper')) {
        res.on('close',closedCancel);res.writeHead(200,{'Content-Type':'text/event-stream'});
        res.write('data: '+JSON.stringify({choices:[{delta:{role:'assistant'}}]})+'\n\n');enteredCancel();return;
      }
      if(JSON.stringify(body.messages).includes('force failure')) {
        res.writeHead(400,{'Content-Type':'application/json'});res.end(JSON.stringify({error:{message:'Fixture vision rejected this image'}}));return;
      }
      delta.content='The image contains a blue square. '+(++calls);
    } else {
      const images=body.messages.flatMap(row=>Array.isArray(row.content)?row.content:[]).filter(block=>block.type==='image_url');
      const text=JSON.stringify(body.messages);
      if(body.model==='text') {
        if(images.length) {
          errors.push('Raw image reached the text-only model');
          res.writeHead(406,{'Content-Type':'application/json'});
          res.end(JSON.stringify({error:{message:'The multimodal content of text is incorrect'}}));return;
        }
        if(text.includes('late payload image'))assert.equal(body.fixture_marker,'extension preserved');
        const question=['manual followup','cancel helper','force failure','pet asks'].find(trigger=>text.includes(trigger));
        if(body.messages.at(-1).role==='user' && question) {
          delta={role:'assistant',tool_calls:[{index:0,id:'analyze-1',type:'function',function:{name:'analyze_image',arguments:JSON.stringify({paths:[path],question})}}]};
          reason='tool_calls';
        } else if(body.messages.at(-1).role==='user' && text.includes('read image through native tool')) {
          delta={role:'assistant',tool_calls:[{index:0,id:'read-image',type:'function',function:{name:'read',arguments:JSON.stringify({path})}}]};
          reason='tool_calls';
        }
      } else assert.equal(images.length,1,'Native model receives its original image');
    }
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.end(`data: ${JSON.stringify({choices:[{index:0,delta,finish_reason:null}]})}\n\ndata: ${JSON.stringify({choices:[{index:0,delta:{},finish_reason:reason}]})}\n\ndata: [DONE]\n\n`);
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  let child,lines,stderr='';
  function start() {
    child=spawn(process.execPath,[join(root,'runtime/releases/coding-1.5.2/bridge.mjs')],{cwd:dir,stdio:['pipe','pipe','pipe'],windowsHide:true});
    child.stderr.on('data',chunk=>stderr+=chunk);
    lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  }
  async function stop() {if(child.exitCode===null){child.stdin.write(JSON.stringify({type:'shutdown'})+'\n');await once(child,'exit');}}
  start();
  t.after(async()=>{
    await stop();
    server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await rm(dir,{recursive:true,force:true,maxRetries:5,retryDelay:100});
  });
  async function command(payload,allowError=false) {
    child.stdin.write(JSON.stringify(payload)+'\n');const events=[];
    for(;;){const row=await lines.next();assert.ok(!row.done,stderr);const event=JSON.parse(row.value);events.push(event);if(event.type==='done')break;}
    if(!allowError)assert.deepEqual(events.filter(event=>event.type==='error'),[],stderr);
    return events;
  }
  const initial={type:'inspect',gateway:`http://127.0.0.1:${server.address().port}/`,token:'fixture',workspace:dir,defaultCwd:dir,agentDir,sessionDir:join(dir,'sessions'),
    models:[{id:'text',input:['text'],contextWindow:128000},{id:'native',input:['text','image'],contextWindow:128000}],model:'text',agent:{safeMode:false,autoCompaction:false},
    auxiliaryVision:{providerId:'vision-provider',model:'eyes',modelName:'vision-upstream-model',providerName:'Fixture',label:'Fixture / eyes',autoAnalyze:true,toolEnabled:true}};
  const inspected=await command(initial);
  const loaded=inspected.findLast(event=>event.type==='state').resources.extensions.find(row=>row.path?.endsWith('images.mjs'));
  assert.ok(loaded,JSON.stringify(inspected.filter(event=>['notice','error'].includes(event.type))));
  const events=await command({type:'prompt',text:'Describe the square',images:[{type:'image',data:png,mimeType:'image/png'}]});
  assert.equal(calls,0);assert.deepEqual(errors,[]);
  assert.ok(!requests.at(-1).tools.some(tool=>tool.function.name==='ocr_image'));
  assert.doesNotMatch(JSON.stringify(requests.at(-1).messages),/ocr_image|Quick OCR|local-image-ocr/);
  assert.equal(events.some(event=>event.type==='tool' && event.args?.automatic),false);
  const state=events.findLast(event=>event.type==='state');
  const catalog=state.resources.toolCatalog.find(row=>row.name==='analyze_image');
  assert.equal(catalog.owner,'builtin:umeko-control');
  const file=state.session.file;
  const native=readFileSync(file,'utf8').trim().split('\n').map(line=>JSON.parse(line));
  const original=native.find(entry=>entry.type==='message' && entry.message.role==='user').message;
  assert.ok(original.content.some(block=>block.type==='image' && block.data===png),'Original image is saved in native history');
  assert.ok(!JSON.stringify(original).includes('blue square'),'Observations never replace the original user attachment');
  assert.equal(native.filter(entry=>entry.customType==='umeko-auto-vision').length,0);
  await command({type:'prompt',text:'follow up without images'});
  await stop();start();
  await command({...initial,sessionFile:file});
  await command({type:'prompt',text:'After restarting the application'});
  assert.equal(calls,0);
  const manual=await command({type:'prompt',text:'manual followup'});
  assert.equal(calls,1,'Only the explicit detailed query contacts the helper');
  const manualTool=manual.findLast(event=>event.type==='state').messages.flatMap(row=>row.tools || []).find(tool=>tool.id==='analyze-1');
  assert.equal(manualTool.arguments.model,'vision-upstream-model','Native tool history retains the actual model name');
  assert.equal(manualTool.arguments.provider,'Fixture');
  await command({type:'new',model:'text'});
  const late=await command({type:'prompt',text:'late payload image'});
  assert.ok(!late.some(event=>event.type==='message' && event.error),'Late extension images must not cause a primary-model 406');
  assert.deepEqual(errors,[]);
  await command({type:'new',model:'text'});
  const custom=await command({type:'prompt',text:'custom image'});
  assert.deepEqual(errors,[]);
  assert.equal(calls,1,'Custom messages cannot trigger automatic image sharing');
  assert.ok(!custom.some(event=>event.type==='message' && event.error),'Custom images must not cause a primary-model 406');
  await command({type:'new',model:'text'});
  await command({type:'prompt',text:'read image through native tool'});
  assert.equal(calls,1,'Tool results cannot trigger automatic sharing');
  assert.ok(requests.findLast(body=>body.model==='text').messages.some(row=>row.role==='tool' && row.content.includes('analyze_image')));
  const before=calls;
  await command({type:'new',model:'native'});
  await command({type:'prompt',text:'Use native vision',images:[{type:'image',data:png,mimeType:'image/png'}]});
  assert.equal(calls,before);assert.deepEqual(errors,[]);
  await command({type:'new',model:'text'});
  const primaryBefore=requests.filter(body=>body.model==='text').length;
  const cancelled=command({type:'prompt',text:'cancel helper',images:[{type:'image',data:png,mimeType:'image/png'}]});
  await cancelEntered;child.stdin.write(JSON.stringify({type:'abort'})+'\n');
  await cancelled;await cancelClosed;
  assert.equal(requests.filter(body=>body.model==='text').length,primaryBefore+1,'Cancellation must not send a partial observation to the main model');
  await command({type:'new',model:'text'});
  const failed=await command({type:'prompt',text:'force failure',images:[{type:'image',data:png,mimeType:'image/png'}]},true);
  assert.ok(failed.some(event=>event.type==='tool' && event.name==='analyze_image' && event.state==='error'));
  assert.match(JSON.stringify(requests.at(-1).messages),/Fixture vision rejected/);

  // The desktop chat receives native image blocks even when no helper is configured.
  const pet={...initial,globalCoordinator:true,petAssistantBinding:'local-pet',agent:{safeMode:true}};
  const petImage={type:'prompt',fromPet:true,images:[{type:'image',data:png,mimeType:'image/png'}]};
  const attached='\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- image: '+path;
  await stop();start();
  await command({...pet,model:'native',auxiliaryVision:{}});
  await command({...petImage,text:'native pet'+attached});
  assert.match(JSON.stringify(requests.at(-1).messages),/图片已随消息提供/);
  assert.equal(requests.at(-1).tools.some(tool=>tool.function.name==='analyze_image'),false);
  await stop();start();
  await command(pet);
  const petStart=requests.length;
  const answer=await command({...petImage,text:'pet asks'+attached});
  const petRequests=requests.slice(petStart);
  assert.deepEqual(petRequests.map(body=>body.model),['text','eyes','text']);
  assert.ok(petRequests[0].tools.some(tool=>tool.function.name==='analyze_image'));
  assert.ok(!petRequests[0].tools.some(tool=>tool.function.name==='read'));
  assert.match(JSON.stringify(petRequests[0].messages),/请按附件中的图片路径调用 analyze_image/);
  assert.ok(petRequests[1].messages[1].content.some(block=>block.image_url?.url.endsWith(png)));
  assert.ok(answer.some(event=>event.type==='tool' && event.name==='analyze_image' && event.state==='done'));
  assert.match(JSON.stringify(petRequests[2].messages),/blue square/);

  // A Coworker uses the same vision settings and model switch as ordinary chat.
  await stop();start();
  const cowork={allowedTools:['read','analyze_image'],skillPaths:[],subagents:[]};
  const requestHasVisionTool=()=>requests.at(-1).tools?.some(tool=>tool.function.name==='analyze_image') ?? false;
  await command({...initial,cowork});
  const beforeCowork=calls;
  await command({type:'prompt',text:'Describe the Cowork image',images:[{type:'image',data:png,mimeType:'image/png'}]});
  assert.equal(calls,beforeCowork);
  assert.equal(requestHasVisionTool(),true,'A text model receives the configured auxiliary tool');
  await command({type:'new',model:'native'});
  await command({type:'prompt',text:'Use native vision in Cowork',images:[{type:'image',data:png,mimeType:'image/png'}]});
  assert.equal(calls,beforeCowork,'A native vision model does not use the helper');
  assert.equal(requestHasVisionTool(),true,'An explicitly selected helper remains available alongside native input');
  await command({type:'new',model:'text'});
  await command({type:'prompt',text:'Cowork text probe after switching back'});
  assert.equal(requestHasVisionTool(),true,'The tool returns when switching to a text-only model');

  for(const settings of [{...initial.auxiliaryVision,toolEnabled:false},{model:'',providerId:''}]) {
    await stop();start();
    await command({...initial,cowork,auxiliaryVision:settings});
    await command({type:'prompt',text:'Cowork text probe with auxiliary tool unavailable'});
    assert.equal(requestHasVisionTool(),true,'Text models can invoke setup on demand');
    await command({type:'new',model:'native'});
    await command({type:'prompt',text:'No setup needed for native vision',images:[{type:'image',data:png,mimeType:'image/png'}]});
    assert.equal(requestHasVisionTool(),false);
  }
  assert.deepEqual(errors,[]);
});
