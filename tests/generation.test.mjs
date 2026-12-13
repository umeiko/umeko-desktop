import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, readdir, readFile, realpath, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createGenerationExtension} from '../runtime/generation.mjs';
import {createToolPermissionExtension} from '../runtime/tool-permissions.mjs';
import {chatboxItems} from '../runtime/chatbox.mjs';
import {toolSelection, excludedSessionTools} from '../runtime/session-capabilities.mjs';

const image = {data: Buffer.from('fixture image').toString('base64'), mimeType:'image/png', extension:'png'};
const speech = {data: Buffer.from('fixture speech').toString('base64'), mimeType:'audio/mpeg', extension:'mp3'};
async function fixture(t, {generation={image:{provider:'Image account',model:'image-model'},speech:{provider:'Voice account',model:'voice-model'}}, mode='auto', approved=true, fetchImpl, requestVoiceConfig}={}) {
  const cwd=await realpath(await mkdtemp(join(tmpdir(),'umeko-generation-')));
  t.after(()=>rm(cwd,{recursive:true,force:true}));
  const tools=[], entries=[], requests=[], confirmations=[];
  const config={generation,gateway:'http://127.0.0.1:12345/',token:'fixture-private-token'};
  let gate;
  const pi={registerTool:tool=>tools.push(tool),appendEntry:(...entry)=>entries.push(entry),
    getAllTools:()=>tools,on:(event,handler)=>{assert.equal(event,'tool_call');gate=handler;}};
  createToolPermissionExtension({getPolicy:()=>({mode,language:'en',generation})})(pi);
  createGenerationExtension({getConfig:()=>config,requestVoiceConfig,fetchImpl:async(url,options)=>{
    requests.push({url:String(url),options,body:JSON.parse(options.body)});
    if(fetchImpl)return fetchImpl(url,options);
    return new Response(JSON.stringify({provider:'Actual account',model:'actual-model',items:[JSON.parse(options.body).kind==='image'?image:speech]}),{status:200});
  }})(pi);
  const ctx={cwd,hasUI:true,model:{input:['text']},ui:{confirm:async(...args)=>{confirmations.push(args);return approved;}}};
  const run=async(name,params,{signal=new AbortController().signal,context=ctx,id='call-1'}={})=>{
    const tool=tools.find(tool=>tool.name===name);assert.ok(tool,'registered '+name);
    const verdict=await gate({toolName:name,input:params},context);
    if(verdict?.block)throw new Error(verdict.reason);
    return tool.execute(id,params,signal,()=>{},context);
  };
  return {cwd,tools,entries,requests,confirmations,config,ctx,run};
}

test('only configured generation modalities register, and loadout controls apply',async t=>{
  const none=await fixture(t,{generation:{image:null,speech:null}});
  assert.deepEqual(none.tools,[]);
  const imageOnly=await fixture(t,{generation:{image:{provider:'Image',model:'selected'},speech:{provider:'Speech',model:''}}});
  assert.deepEqual(imageOnly.tools.map(tool=>tool.name),['image_gen']);
  const tool={...imageOnly.tools[0],source:'builtin:generation'};
  assert.equal(toolSelection({preset:'full'},tool),true);
  assert.equal(toolSelection({preset:'minimal'},tool),false);
  const disabled={preset:'custom',custom:{base:'full',tools:{image_gen:false}}};
  assert.ok(excludedSessionTools(disabled).includes('image_gen'));
});

test('image provider capabilities reach the model tool schema without credentials',async t=>{
  for (const [maxCount, formats] of [[1, ['png', 'jpeg']], [6, ['png']], [10, ['jpeg']], [10, ['png', 'jpeg', 'webp']]]) {
    const f=await fixture(t,{generation:{image:{provider:'Configured image service',model:'configured-image',maxCount,formats}}});
    const tool=f.tools.find(tool=>tool.name==='image_gen');
    assert.equal(tool.parameters.properties.count.maximum,maxCount);
    const schema=JSON.stringify(tool.parameters.properties.format);
    assert.equal(schema.includes('png'),formats.includes('png'));
    assert.equal(schema.includes('jpeg'),formats.includes('jpeg'));
    assert.equal(schema.includes('webp'),formats.includes('webp'));
    const result=await f.run('image_gen',{prompt:'A small plum',output_filename:'plum.png'});
    assert.equal(chatboxItems('image_gen',result)[0].kind,'image');
    assert.ok(!JSON.stringify(result).includes('fixture-private-token'));
  }
});

test('image prompt instructions precede generation and are scoped to the provider and conversation', async t => {
  const note = 'Use this format:\nSubject, composition, light';
  const selection = {provider: 'Image account', providerId: 'first', model: 'image-model', promptInstructions: note};
  const f = await fixture(t, {generation: {image: selection}, mode: 'ask'});
  const branch = [];
  const context = {...f.ctx, sessionManager: {getBranch: () => branch}};
  const recordGuide = guide => branch.push({type: 'message', message: {role: 'toolResult', toolName: 'image_gen', ...guide}});
  const guide = await f.run('image_gen', {}, {context, id: 'read-guide'});
  assert.ok(guide.content[0].text.startsWith(note));
  assert.equal(f.confirmations.length, 0);
  assert.equal(f.requests.length, 0);
  recordGuide(guide);

  const prompt = 'Subject: plum, composition: close-up, light: daylight';
  await f.run('image_gen', {prompt}, {context, id: 'generate'});
  assert.equal(f.confirmations.length, 1);
  assert.equal(f.requests.length, 1);
  assert.deepEqual(f.requests[0].body, {kind: 'image', prompt});

  const fresh = {...f.ctx, sessionManager: {getBranch: () => []}};
  assert.ok((await f.run('image_gen', {prompt}, {context: fresh})).content[0].text.startsWith(note));
  f.config.generation.image = {...selection, providerId: 'second'};
  const other = await f.run('image_gen', {prompt}, {context});
  assert.notEqual(other.details.imagePromptInstructionsKey, guide.details.imagePromptInstructionsKey);
  recordGuide(other);
  f.config.generation.image = {...f.config.generation.image, promptInstructions: 'Use a portrait composition'};
  const edited = await f.run('image_gen', {prompt}, {context});
  assert.match(edited.content[0].text, /^Use a portrait composition/);
  assert.equal(f.requests.length, 1);
});

test('parallel image calls wait until the model has seen the guide', async t => {
  const f = await fixture(t, {generation: {image: {
    provider: 'Image account', providerId: 'first', model: 'image-model', promptInstructions: 'Describe the light',
  }}});
  const branch = [{type: 'message', message: {role: 'assistant', content: [
    {type: 'toolCall', id: 'first'}, {type: 'toolCall', id: 'second'},
  ]}}];
  const context = {...f.ctx, sessionManager: {getBranch: () => branch}};
  const guide = await f.run('image_gen', {prompt: 'plum'}, {context, id: 'first'});
  branch.push({type: 'message', message: {role: 'toolResult', toolName: 'image_gen', ...guide}});
  await f.run('image_gen', {prompt: 'pear'}, {context, id: 'second'});
  assert.equal(f.requests.length, 0);
});

test('audio recognition reads a workspace file and obeys the current tool setting', async t => {
  const f = await fixture(t, {
    generation: {transcription: {provider: 'Haidass ASR', model: 'X-ASR'}},
    mode: 'ask',
    fetchImpl: async () => new Response(JSON.stringify({text: '你好, hello.'})),
  });
  await writeFile(join(f.cwd, 'voice.wav'), 'audio fixture');
  const result = await f.run('audio_recognition', {path: 'voice.wav'});
  assert.deepEqual(result.content, [{type: 'text', text: '你好, hello.'}]);
  assert.match(f.confirmations[0][1], /Haidass ASR \/ X-ASR/);
  assert.equal(f.requests[0].url, 'http://127.0.0.1:12345/umeko/recognize-audio');
  assert.equal(Buffer.from(f.requests[0].body.audio, 'base64').toString(), 'audio fixture');
  await assert.rejects(f.run('audio_recognition', {path: '..'}), /inside the current workspace/);
  f.config.generation.transcription = null;
  await assert.rejects(f.run('audio_recognition', {path: 'voice.wav'}), /unavailable/);
  assert.equal(f.requests.length, 1);
});

for(const mode of ['auto','ask'])test(`${mode}: image generation follows the selected permission mode`,async t=>{
  const f=await fixture(t,{mode});
  const result=await f.run('image_gen',{prompt:'Draw a small plum',size:'1024x1024',count:1,output_filename:'plum.png'},{id:'parent/nested-call'});
  assert.equal(f.confirmations.length,mode==='ask'?1:0);
  if(mode==='ask'){
    assert.match(f.confirmations[0][1],/Image account \/ image-model/);
    assert.match(f.confirmations[0][1],/Draw a small plum/);
  }
  assert.equal(f.requests.length,1);
  assert.equal(f.requests[0].url,'http://127.0.0.1:12345/umeko/generate');
  assert.equal(f.requests[0].options.headers.Authorization,'Bearer fixture-private-token');
  assert.deepEqual(f.requests[0].body,{kind:'image',prompt:'Draw a small plum',size:'1024x1024',count:1,format:'png'});
  const summary=JSON.parse(result.content[0].text);
  assert.deepEqual(summary.paths,[join(f.cwd,'plum.png')]);
  assert.equal(summary.provider,'Actual account');
  assert.equal(summary.model,'actual-model');
  assert.equal(await readFile(summary.paths[0],'utf8'),'fixture image');
  assert.equal(chatboxItems('image_gen',result)[0].kind,'image');
  assert.deepEqual(f.entries,[['umeko-chatbox',{version:1,toolCallId:'parent/nested-call',items:result.details.umekoChatbox.items}]]);
  assert.deepEqual(result.content.map(block=>block.type),['text']);
  assert.ok(!JSON.stringify(result).includes(image.data),'no base64 bytes in text or details');
});

test('denial prevents both the provider call and filesystem output',async t=>{
  const f=await fixture(t,{mode:'ask',approved:false});
  await assert.rejects(f.run('voice_gen',{text:'Hello'}),/denied/);
  assert.equal(f.confirmations.length,1);
  assert.equal(f.requests.length,0);
  assert.deepEqual(await readdir(f.cwd),[]);
});

test('speech config lists voices without approval and requests approval only to switch', async t => {
  const changes = [];
  const send = async config => {
    changes.push(config);
    return {ok: true, voice: config.voice ?? 'studio', voices: [{id: 'studio'}, {id: 'narrator'}]};
  };
  const denied = await fixture(t, {mode: 'ask', approved: false, requestVoiceConfig: send});
  const listing = await denied.run('voice_gen', {config: {}});
  assert.equal(JSON.parse(listing.content[0].text).voice, 'studio');
  assert.equal(denied.confirmations.length, 0);
  await assert.rejects(denied.run('voice_gen', {config: {voice: 'narrator'}}), /denied/);
  assert.match(denied.confirmations[0][1], /Change the default speech generation voice/);
  await assert.rejects(denied.run('voice_gen', {config: {}, text: 'Hello'}), /without synthesis arguments/);
  assert.deepEqual(changes, [{}]);
  const approved = await fixture(t, {mode: 'ask', requestVoiceConfig: send});
  const updated = await approved.run('voice_gen', {config: {voice: 'narrator'}});
  assert.equal(JSON.parse(updated.content[0].text).voice, 'narrator');
  assert.deepEqual(denied.requests, []);
  assert.deepEqual(approved.requests, []);
  assert.deepEqual(await readdir(approved.cwd), []);
});

for(const mode of ['auto','ask'])test(`${mode}: speech produces an inline audio reference and never overwrites`,async t=>{
  const f=await fixture(t,{mode});
  await writeFile(join(f.cwd,'hello.mp3'),'user file');
  const result=await f.run('voice_gen',{text:'Hello there',voice:'test-voice',format:'mp3',speed:1.2,output_filename:'hello.mp3'});
  const path=JSON.parse(result.content[0].text).paths[0];
  assert.equal(path,join(f.cwd,'hello-2.mp3'));
  assert.equal(await readFile(join(f.cwd,'hello.mp3'),'utf8'),'user file');
  assert.equal(await readFile(path,'utf8'),'fixture speech');
  assert.equal(chatboxItems('voice_gen',result)[0].kind,'audio');
  assert.deepEqual(f.requests[0].body,{kind:'speech',text:'Hello there',voice:'test-voice',format:'mp3',speed:1.2});
  assert.equal(f.confirmations.length,mode==='ask'?1:0);
  if(mode==='ask')assert.match(f.confirmations[0][1],/Voice account \/ voice-model/);
});

test('Cowork generation saves and delivers the same instance-local artifact',async t=>{
  const f = await fixture(t);
  const folder = '海报设计-1234567890';
  const output = join(f.cwd, folder, 'output');
  await mkdir(output, {recursive:true});
  f.config.cowork = {artifactFolder:folder};
  const reply = await f.run('image_gen', {prompt:'poster', output_filename:'plum.png'});
  const path = join(output, 'plum.png');
  assert.deepEqual(JSON.parse(reply.content[0].text).paths, [path]);
  assert.equal(await readFile(path, 'utf8'), 'fixture image');
  assert.deepEqual(await readdir(f.cwd), [folder]);
  f.config.cowork.artifactFolder = '../outside';
  await assert.rejects(f.run('image_gen', {prompt:'poster'}), /plain filename/);
  assert.equal(f.requests.length, 1);
});

test('unsafe filenames and conflicting extensions fail before the gateway request',async t=>{
  const f=await fixture(t);
  for(const output_filename of ['../escape.png','C:\\outside.png','folder/file.png','NUL.png','.hidden','bad:stream.png','trailing.','image.exe'])
    await assert.rejects(f.run('image_gen',{prompt:'test',output_filename}),/filename/);
  await assert.rejects(f.run('image_gen',{prompt:'test',format:'webp',output_filename:'image.png'}),/match/);
  assert.equal(f.requests.length,0);
  assert.deepEqual(await readdir(f.cwd),[]);
});

test('batch output uses exclusive suffixes and vision models still receive paths only',async t=>{
  const f=await fixture(t,{fetchImpl:async()=>new Response(JSON.stringify({items:[image,image],provider:'Image',model:'batch'}))});
  const result=await f.run('image_gen',{prompt:'pair',count:2,output_filename:'pair.png'},{context:{...f.ctx,model:{input:['text','image']}}});
  assert.deepEqual(JSON.parse(result.content[0].text).paths,[join(f.cwd,'pair.png'),join(f.cwd,'pair-2.png')]);
  assert.equal(chatboxItems('image_gen',result).length,2);
  assert.deepEqual(result.content.map(block=>block.type),['text']);
});

test('AbortSignal cancels the gateway request and creates no output',async t=>{
  let started;
  const ready=new Promise(resolve=>started=resolve);
  const f=await fixture(t,{fetchImpl:async(_url,{signal})=>new Promise((_resolve,reject)=>{
    started();signal.addEventListener('abort',()=>reject(signal.reason),{once:true});
  })});
  const controller=new AbortController();
  const running=f.run('image_gen',{prompt:'cancel me'},{signal:controller.signal});
  await ready;controller.abort(new Error('fixture cancelled'));
  await assert.rejects(running,/fixture cancelled/);
  assert.equal(f.requests[0].options.signal,controller.signal);
  assert.deepEqual(await readdir(f.cwd),[]);
  assert.deepEqual(f.entries,[]);
});

test('gateway errors remain tool errors and malformed media never creates files',async t=>{
  const failed=await fixture(t,{fetchImpl:async()=>new Response(JSON.stringify({error:{message:'Provider refused fixture'}}),{status:400})});
  await assert.rejects(failed.run('image_gen',{prompt:'test'}),/Provider refused fixture/);
  const malformed=await fixture(t,{fetchImpl:async()=>new Response(JSON.stringify({items:[{...image,extension:'exe'}]}))});
  await assert.rejects(malformed.run('image_gen',{prompt:'test'}),/unsupported/);
  assert.deepEqual(await readdir(malformed.cwd),[]);
});
