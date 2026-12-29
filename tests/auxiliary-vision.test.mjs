import test from 'node:test';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import {mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {createAuxiliaryVision,textOnlyPayload} from '../runtime/auxiliary-vision.mjs';
import {createQuickOcr} from '../runtime/quick-ocr.mjs';

const image={type:'image',data:Buffer.from('fixture image').toString('base64'),mimeType:'image/png'};
const config=()=>({gateway:'http://127.0.0.1:8787/',token:'private-token',models:[{id:'text',input:['text']},{id:'native',input:['text','image']}],
  auxiliaryVision:{providerId:'vision-provider',model:'eyes',modelName:'vision-upstream-model',providerName:'Vision',label:'Vision / eyes',toolEnabled:true}});
const reply=text=>new Response('data: '+JSON.stringify({choices:[{delta:{content:text}}]})+'\n\ndata: [DONE]\n\n');
function fixture(entries = [], quickOcr, requestSetup) {
  const value=config(),events=[],requests=[];
  const host=createAuxiliaryVision({getConfig:()=>value,quickOcr,requestSetup,emit:event=>events.push(event),fetchImpl:async(url,options)=>{
    requests.push({url:String(url),...options,body:JSON.parse(options.body)});return reply('The screenshot says ERROR 123.');
  }});
  let context;
  const manager = {getBranch:()=>entries,getSessionId:()=> 'fixture'};
  host.contextExtension({on:(name,handler)=>{if(name==='context')context=handler;},appendEntry:(customType,data)=>entries.push({type:'custom',id:'receipt-'+entries.length,customType,data:structuredClone(data)})});
  return {value,events,requests,host,entries,context:(event,ctx={})=>context(event,{sessionManager:manager,...ctx})};
}
test('context never initiates analysis, even with stale automatic settings',async()=>{
  for (const autoAnalyze of [undefined,true,false]) {
    const f=fixture();
    if(autoAnalyze!==undefined) f.value.auxiliaryVision.autoAnalyze=autoAnalyze;
    const messages=['user','toolResult','custom'].map(role=>({role,content:[{type:'text',text:'Describe'},image]}));
    const original=structuredClone(messages);
    const projected=await f.context({messages},{model:{id:'text'}});
    assert.deepEqual(original,messages);
    assert.ok(!JSON.stringify(projected).includes(image.data));
    assert.match(JSON.stringify(projected),/analyze_image/);
    assert.equal(await f.context({messages},{model:{id:'native'}}),undefined);
    f.value.auxiliaryVision.toolEnabled=false;
    assert.equal(await f.context({messages},{model:{id:'text'}}),undefined);
    f.value.auxiliaryVision={};
    assert.equal(await f.context({messages},{model:{id:'text'}}),undefined);
    assert.deepEqual([f.requests,f.entries,f.events],[[],[],[]]);
  }
});

test('disabled vision prompts only on invocation and refuses subsequent calls without reading files',async()=>{
  let prompts=0;
  const f=fixture([],undefined,async()=>{prompts++;return false;});
  f.value.auxiliaryVision={};
  let tool;
  f.host.toolExtension({registerTool:item=>{tool=item;}});
  assert.equal(tool.name,'analyze_image');
  assert.equal(f.host.toolAvailable('native'),false);
  assert.equal(prompts,0);
  const run=()=>tool.execute('id',{paths:['missing.png'],question:'read'},undefined,null,{cwd:tmpdir(),model:'text'});
  await assert.rejects(run(),/not enabled/);
  await assert.rejects(run(),/not enabled/);
  assert.equal(prompts,1);
  assert.equal(f.requests.length,0);
  for (const key of ['pluginSessionPolicy','terminalOwned','imChannel']) {
    f.value[key]=true;
    assert.equal(f.host.toolAvailable('text'),false);
    delete f.value[key];
  }
});

test('pre-migration observations survive pruning and reopening without resending images',async()=>{
  const source=['user',123], target=config().auxiliaryVision;
  const key=createHash('sha256').update(JSON.stringify([target.providerId,target.model,source,1,image.mimeType,image.data])).digest('hex');
  const f=fixture([{type:'custom',customType:'umeko-auto-vision',data:{version:1,target,imageKeys:[key],
    references:[{source,index:1,key}],tool:{id:'auto-vision-legacy',name:'analyze_image',state:'done',result:'ERROR 123'}}}]);
  for (const block of [image,{type:'text',text:'[Image removed from context to save space.]'}]) {
    const messages=[{role:'user',timestamp:123,content:[{type:'text',text:'Describe'},block]}];
    assert.match(JSON.stringify(await f.context({messages},{model:{id:'text'}})),/ERROR 123/);
  }
  assert.equal(f.requests.length,0);
});

test('desktop assistant reads only actual submitted pixels, never a local file or a path pasted in text',async t=>{
  const f=fixture();
  f.value.globalCoordinator=true;
  assert.equal(f.host.toolAvailable('text'),false);
  f.value.petAssistantBinding='bound';
  assert.equal(f.host.toolAvailable('text'),true);
  assert.equal(f.host.toolAvailable('native'),true);
  let tool;
  f.host.toolExtension({registerTool:item=>{tool=item;}});
  const cwd=mkdtempSync(join(tmpdir(),'umeko-pet-vision-'));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const path=join(cwd,'文件 名.jpg');
  writeFileSync(path,'changed');
  const ctx={cwd,model:{id:'text'},sessionManager:{getBranch:()=>f.entries}};
  const run=()=>tool.execute('read',{paths:[path],question:'What is shown?'},undefined,null,ctx);
  const content=[{type:'text',text:'Look\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- image: '+path}];
  f.entries.push({type:'message',message:{role:'user',fromPet:true,content}});
  await assert.rejects(run(),/Only images attached/);
  f.entries.push({type:'message',message:{role:'user',fromPet:false,content:[...content,image]}});
  await assert.rejects(run(),/Only images attached/);
  assert.equal(f.requests.length,0);
  f.entries.push({type:'message',message:{role:'user',fromPet:true,content:[...content,image]}});
  assert.match((await run()).content[0].text,/ERROR 123/);
  assert.equal(f.requests[0].body.messages[1].content.at(-1).image_url.url,'data:image/png;base64,'+image.data);
  assert.equal(f.requests[0].body._umeko_provider,'vision-provider');
  assert.equal(f.requests[0].body.tools,undefined);
  f.value.imChannel=true;
  assert.equal(f.host.toolAvailable('text'),false);
  f.value.imChannel=false;
  f.value.auxiliaryVision.toolEnabled=false;
  assert.equal(f.host.toolAvailable('native'),false);
  assert.equal(f.host.toolAvailable('text'),true);
  f.host.toolExtension({registerTool:item=>{tool=item;}});
  await assert.rejects(run(),/not enabled/);
});
test('Quick OCR reloads only for approved images without changing global vision settings', async t => {
  const cwd = mkdtempSync(join(tmpdir(), 'umeko-ocr-vision-'));
  t.after(() => rmSync(cwd, {recursive:true, force:true}));
  const path = join(cwd, 'attachment.png');
  writeFileSync(path, Buffer.from(image.data, 'base64'));
  const branch = [{type:'message', message:{role:'user', content:`Read this.\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- image: ${path}\n- terminal: {"widget":"terminal","terminalId":"terminal-ID-9e044c7f3f58","name":"zsh","initialFolder":"app"}`}},
    {type:'message', message:{role:'user', content:'Please continue.'}}];
  const prompts = [];
  const order = [];
  const quickOcr = createQuickOcr({getConfig:()=>f.value, emit:()=>{}, prepareCommand:async cmd=>cmd,
    request:async()=>({ok:true,assets:[{state:'installed',paths:{engine:'native',models:'models'}}]}),
    run:async()=>{order.push('local');return {stdout:'{"ok":true,"text":""}'};}});
  const f = fixture(branch, quickOcr);
  f.value.auxiliaryVision = {autoAnalyze:true, toolEnabled:false, ocrFallback:{allowed:true, engines:['quick-ocr'], targets:[
    {providerId:'a', model:'other', modelName:'other-upstream', providerName:'Other'},
    {providerId:'b', model:'native', modelName:'native-upstream', providerName:'Chosen'},
  ]}};
  const before = structuredClone(f.value.auxiliaryVision);
  Object.freeze(f.value.auxiliaryVision);
  const ctx = {cwd, model:{id:'native'}, sessionManager:{getBranch:()=>branch,getCwd:()=>cwd,getSessionId:()=>'fixture'}, ui:{confirm:async (title, detail) => {
    order.push('confirm');
    prompts.push({title, detail});
    return prompts.length > 1;
  }}};
  let tool;
  const register = () => f.host.toolExtension({registerTool:item=>{tool=item;}}, {ocrFallback:true});
  register();
  assert.equal(tool, undefined);
  assert.equal(f.host.toolAvailable(ctx.model, {ocrFallback:true}), false);
  const prepare = () => quickOcr.prepare({text:'Read this.',ocrFiles:[path]},ctx,new AbortController().signal,
    paths=>f.host.confirmOcrTarget(paths,ctx),async()=>{order.push('reload');register();});
  const run = paths => tool.execute('ocr', {paths, question:'Transcribe the exact text.'}, undefined, null, ctx);
  await prepare();
  assert.deepEqual(order,['local','confirm']);
  assert.equal(tool,undefined);
  assert.equal(f.requests.length, 0);
  assert.deepEqual(f.value.auxiliaryVision,before);
  await prepare();
  assert.deepEqual(order,['local','confirm','local','confirm','reload']);
  assert.equal(f.host.toolAvailable(ctx.model, {ocrFallback:true}),true);
  await assert.rejects(run([join(cwd, 'unrelated.png')]), /approved image/);
  const result = await run([path]);
  assert.match(prompts[1].detail, /Chosen \/ native-upstream/);
  assert.match(result.content[0].text, /ERROR 123/);
  assert.match(prompts[1].detail,/Global settings stay unchanged/);
  assert.equal(f.host.label(),'native-upstream');
  assert.equal(f.host.provider(),'Chosen');
  assert.equal(f.host.toolAvailable(ctx.model),false);
  assert.deepEqual(f.value.auxiliaryVision,before);
  assert.equal(f.requests[0].body._umeko_provider, 'b');
  assert.equal(f.requests[0].body.messages[1].content.at(-1).image_url.url, 'data:image/png;base64,' + image.data);
  writeFileSync(path, 'different image');
  await assert.rejects(run([path]), /No OCR approval/);
  await prepare();
  assert.equal(prompts.length, 3, 'Each request needs fresh approval');
  quickOcr.clear();
  assert.equal(f.host.toolAvailable(ctx.model,{ocrFallback:true}),false);
  await assert.rejects(run([path]), /not enabled/);
  assert.deepEqual(f.value.auxiliaryVision,before);
  assert.equal(order.filter(step=>step==='reload').length,2);
  assert.equal(f.requests.length,1);
});

test('Quick OCR reads an existing model preference without inheriting its global switches',async()=>{
  for (const enabled of [true,false]) {
    const f=fixture();
    const preferred={providerId:'vision-provider',model:'eyes',providerName:'Vision',modelName:'Preferred'};
    f.value.auxiliaryVision=Object.freeze({...f.value.auxiliaryVision,toolEnabled:enabled,autoAnalyze:!enabled,
      ocrFallback:{allowed:true,targets:[{providerId:'p',model:'native'},preferred]}});
    const ctx={model:{id:'native'},ui:{confirm:async (_,detail)=>{
      assert.match(detail,/Vision \/ Preferred/);
      return true;
    }}};
    assert.equal(f.host.toolAvailable(ctx.model,{ocrFallback:true}),false);
    assert.equal(await f.host.confirmOcrTarget(['receipt.png'],ctx),preferred);
    assert.equal(f.value.auxiliaryVision.toolEnabled,enabled);
    assert.equal(f.value.auxiliaryVision.autoAnalyze,!enabled);
  }
});

test('Quick OCR leaves vision off without a candidate and keeps attachments out of normal model requests', async () => {
  const branch = [{type:'message', message:{role:'user', content:'Read this.\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- image: example.png'}}];
  const f = fixture(branch);
  f.value.auxiliaryVision = {autoAnalyze:true, ocrFallback:{targets:[]}};
  let tool;
  f.host.toolExtension({registerTool:item=>{tool=item;}}, {ocrFallback:true});
  assert.equal(tool,undefined);
  await assert.rejects(f.host.confirmOcrTarget(['example.png'], {
    cwd:tmpdir(), model:{id:'text'}, sessionManager:{getBranch:()=>branch},
    ui:{confirm:()=>assert.fail('No candidate to approve')},
  }), /No vision model/);
  const messages = [{role:'user',content:[image]}];
  assert.equal(await f.context({messages},{model:{id:'text'}}), undefined);
  const session = {model:{id:'native'}, agent:{}};
  f.host.guardSession(session);
  const payload = await session.agent.onPayload({messages});
  assert.match(payload.messages[0].content, /Quick OCR uses local image paths/);
  assert.equal(f.requests.length, 0);
});
test('incomplete explicit analysis reports an error instead of returning partial observations',async()=>{
  const host=createAuxiliaryVision({getConfig:config,fetchImpl:async()=>new Response('data: '+JSON.stringify({choices:[{delta:{content:'partial'}}]})+'\n\n')});
  await assert.rejects(host.analyze([image],'Describe'),/without a complete/);
});
test('already cancelled requests never contact a model',async()=>{
  const f=fixture(),cancel=new AbortController();cancel.abort();
  await assert.rejects(f.host.analyze([image],'describe',cancel.signal));
  assert.equal(f.requests.length,0);
});
test('changing the upstream model behind an alias cannot reuse another model result',async()=>{
  const f=fixture();
  await f.host.analyze([image],'Describe');
  f.value.auxiliaryVision.modelName='another-upstream-model';
  const result=await f.host.analyze([image],'Describe');
  assert.equal(f.requests.length,2);
  assert.equal(result.label,'another-upstream-model');
});

test('final request guard runs after extension hooks, preserves text and follows model switches',async()=>{
  const f=fixture();let hooks=0;
  // This guard must work independently of helper/tool enablement.
  f.value.auxiliaryVision={};
  const injected={messages:[{role:'user',content:[{type:'text',text:'Keep this recognition result'},
    {type:'image_url',image_url:{url:'data:image/png;base64,'+image.data}}]}],tools:[{type:'function',function:{name:'read'}}]};
  const original=structuredClone(injected);
  const session={model:{id:'text'},agent:{onPayload:async payload=>{hooks++;return {...payload,...injected,extension:'preserved'};}}};
  f.host.guardSession(session);f.host.guardSession(session);
  const clean=await session.agent.onPayload({reasoning_effort:'high'},session.model);
  assert.equal(hooks,1,'Installing the guard twice must not duplicate extension hooks');
  assert.equal(clean.reasoning_effort,'high');assert.equal(clean.extension,'preserved');assert.deepEqual(clean.tools,injected.tools);
  assert.match(clean.messages[0].content,/Keep this recognition result/);
  assert.match(clean.messages[0].content,/model does not support images/);
  assert.ok(!JSON.stringify(clean).includes(image.data),'Image bytes cannot leak into the primary request');
  assert.deepEqual(injected,original,'Request projection must not mutate extension-owned content or history');
  session.model={id:'native'};
  assert.deepEqual((await session.agent.onPayload({})).messages,injected.messages,'Switching to native vision retains original images');
  session.model={id:'text'};
  assert.equal(typeof (await session.agent.onPayload({})).messages[0].content,'string');
});

test('request projection handles image-only messages and preserves unaffected payloads',()=>{
  const payload={messages:[{role:'user',content:'ordinary text'},{role:'tool',tool_call_id:'call',content:'recognition result'}]};
  assert.equal(textOnlyPayload(payload),payload);
  for(const type of ['image','image_url','input_image']) {
    const content={messages:[{role:'user',content:[{type,data:image.data,image_url:{url:'data:image/png;base64,'+image.data}}]}]};
    const projected=textOnlyPayload(content);
    assert.equal(typeof projected.messages[0].content,'string');
    assert.ok(!JSON.stringify(projected).includes(image.data));
  }
});
