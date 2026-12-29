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
async function fixture(t, {generation={image:{provider:'Image account',model:'image-model'},speech:{provider:'Voice account',model:'voice-model'}}, mode='auto', approved=true, fetchImpl, requestVoiceConfig, generationContextId=''}={}) {
  const cwd=await realpath(await mkdtemp(join(tmpdir(),'umeko-generation-')));
  t.after(()=>rm(cwd,{recursive:true,force:true}));
  const tools=[], entries=[], requests=[], confirmations=[];
  const config={generation,gateway:'http://127.0.0.1:12345/',token:'fixture-private-token'};
  let gate;
  const pi={registerTool:tool=>tools.push(tool),appendEntry:(...entry)=>entries.push(entry),
    getAllTools:()=>tools,on:(event,handler)=>{assert.equal(event,'tool_call');gate=handler;}};
  createToolPermissionExtension({getPolicy:()=>({mode,language:'en',generation})})(pi);
  createGenerationExtension({getConfig:()=>config,requestVoiceConfig,getGenerationContextId:()=>generationContextId,fetchImpl:async(url,options)=>{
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

test('generation context identity reaches image, speech and audio gateway calls', async t => {
  const imageRun = await fixture(t, {generationContextId: 'ctx-image'});
  await imageRun.run('image_gen', {prompt: 'plum'});
  assert.equal(imageRun.requests[0].body.generationContextId, 'ctx-image');

  const voiceChanges = [];
  const voiceRun = await fixture(t, {
    generationContextId: 'ctx-voice',
    requestVoiceConfig: async (options, _signal, contextId) => {
      voiceChanges.push({options, contextId});
      return {ok: true, voice: options.voice || 'studio'};
    },
  });
  await voiceRun.run('voice_gen', {config: {voice: 'narrator'}});
  assert.deepEqual(voiceChanges, [{options: {voice: 'narrator'}, contextId: 'ctx-voice'}]);
  await voiceRun.run('voice_gen', {text: 'hello'});
  assert.equal(voiceRun.requests[0].body.generationContextId, 'ctx-voice');

  const audioRun = await fixture(t, {
    generation: {transcription: {provider: 'ASR account', model: 'asr-model'}},
    generationContextId: 'ctx-audio',
    fetchImpl: async url => String(url).endsWith('/recognize-audio')
      ? new Response(JSON.stringify({text: 'recognized'}), {status: 200})
      : new Response(JSON.stringify({items: [speech]}), {status: 200}),
  });
  await writeFile(join(audioRun.cwd, 'sample.wav'), 'RIFF fixture');
  const result = await audioRun.run('audio_recognition', {path: 'sample.wav'});
  assert.equal(result.content[0].text, 'recognized');
  assert.equal(audioRun.requests[0].body.generationContextId, 'ctx-audio');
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
  const generated = await f.run('image_gen', {prompt}, {context, id: 'generate'});
  assert.equal(f.confirmations.length, 1);
  assert.equal(f.requests.length, 1);
  assert.deepEqual(f.requests[0].body, {kind: 'image', prompt, seed: JSON.parse(generated.content[0].text).seed, automaticSeed: true});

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
  const summary=JSON.parse(result.content[0].text);
  assert.ok(Number.isInteger(summary.seed) && summary.seed >= 0 && summary.seed < 2 ** 31);
  assert.deepEqual(f.requests[0].body,{kind:'image',prompt:'Draw a small plum',size:'1024x1024',count:1,format:'png',seed:summary.seed,automaticSeed:true});
  assert.deepEqual(summary.paths,[join(f.cwd,'plum.png')]);
  assert.equal(summary.provider,'Actual account');
  assert.equal(summary.model,'actual-model');
  assert.equal(await readFile(summary.paths[0],'utf8'),'fixture image');
  assert.equal(chatboxItems('image_gen',result)[0].kind,'image');
  assert.deepEqual(f.entries,[['umeko-chatbox',{version:1,toolCallId:'parent/nested-call',items:result.details.umekoChatbox.items}]]);
  assert.deepEqual(result.content.map(block=>block.type),['text']);
  assert.ok(!JSON.stringify(result).includes(image.data),'no base64 bytes in text or details');
});

test('session image defaults survive reload, change on a fresh take and stay out of approval text', async t => {
  const branch = [];
  let session = 'main';
  async function connect() {
    const f = await fixture(t, {mode:'ask'});
    f.ctx.sessionManager = {getSessionId: () => session,
      getBranch: () => [...branch, ...f.entries.map(([customType, data]) => ({type:'custom',customType,data}))]};
    return f;
  }
  const f = await connect();
  const tool = f.tools.find(tool => tool.name === 'image_gen');
  assert.match(tool.parameters.properties.seed.description, /重新生成一张/);
  assert.match(tool.promptGuidelines.join(' '), /silently/);
  const generate = async (client, options = {}) =>
    JSON.parse((await client.run('image_gen', {prompt:'plum',...options})).content[0].text).seed;
  const [first, parallel] = await Promise.all([generate(f),generate(f)]);
  assert.equal(first,parallel);
  const second = await generate(f,{seed:'random'});
  assert.notEqual(second,first);
  assert.equal(f.requests.at(-1).body.automaticSeed,true);
  assert.equal(await generate(f),second);
  assert.ok(f.confirmations.every(row => !row[1].includes('seed')));
  assert.equal(await generate(f,{seed:0}),0);
  branch.push(...f.ctx.sessionManager.getBranch());
  const resumed = await connect();
  assert.equal(await generate(resumed),0);
  assert.equal(resumed.requests[0].body.automaticSeed,false);
  session = 'fork';
  await generate(resumed);
  assert.equal(resumed.requests.at(-1).body.automaticSeed,true);
  assert.equal(resumed.entries.find(([type])=>type==='umeko-image-seed')[1].sessionId,'fork');
  session = 'main';
  assert.equal(await generate(resumed),0);
});

test('setting a seed by itself is local, validates numbers and never bypasses generation approval', async t => {
  const f = await fixture(t,{mode:'ask',approved:false});
  f.ctx.sessionManager = {getSessionId: () => 'one',
    getBranch: () => f.entries.map(([customType, data]) => ({customType,data}))};
  for (const seed of [-1, 2 ** 31, 1.5, null, '42', true])
    await assert.rejects(f.run('image_gen',{seed}),/seed must/);
  const updated = await f.run('image_gen',{seed:2147483647});
  assert.deepEqual(JSON.parse(updated.content[0].text),{seed:2147483647,generated:false});
  assert.equal(f.confirmations.length,0);
  await assert.rejects(f.run('image_gen',{prompt:'plum',seed:2}),/denied/);
  assert.equal(f.confirmations.length,1);
  assert.equal(f.requests.length,0);
  assert.equal(f.entries.length,1);
  assert.equal(f.entries[0][1].seed,2147483647);
});

test('standalone redraws reroll even with a repeated tool prompt, but edits and explicit choices win', async t => {
  const f = await fixture(t);
  const branch = [];
  f.ctx.sessionManager = {getSessionId: () => 'one', getBranch: () => branch};
  async function ask(text, options = {}) {
    branch.push({type:'message', message:{role:'user',content:[{type:'text', text}]}});
    const result = await f.run('image_gen',{prompt:'plum',...options});
    for (const [customType,data] of f.entries.splice(0)) branch.push({type:'custom',customType,data});
    return JSON.parse(result.content[0].text).seed;
  }
  const first = await ask('画一张梅花');
  const another = await ask('重新生成一张');
  assert.notEqual(another,first);
  assert.equal(await ask('保持构图，只改颜色'),another);
  assert.equal(await ask('把标题改为“再来一张”'),another);
  assert.equal(await ask('再来一张',{seed:1234}),1234);
  assert.equal(await ask('不要重新生成一张，保留上一张的风格'),1234);
  assert.notEqual(await ask('再来一张！'),1234);
});

test('a failed override leaves the previous seed intact and a dropped default is not claimed', async t => {
  const f = await fixture(t,{fetchImpl:async (url,options) => {
    if (!JSON.parse(options.body).automaticSeed) throw new Error('rejected');
    return new Response(JSON.stringify({items:[image],seedOmitted:true}));
  }});
  f.ctx.sessionManager = {getSessionId: () => 'one',
    getBranch: () => f.entries.map(([customType, data]) => ({customType,data}))};
  const result = await f.run('image_gen',{prompt:'plum'});
  assert.equal(JSON.parse(result.content[0].text).seed,null);
  await assert.rejects(f.run('image_gen',{prompt:'plum',seed:71}),/rejected/);
  await f.run('image_gen',{prompt:'plum'});
  assert.equal(f.requests.at(-1).body.seed,f.requests[0].body.seed);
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

test('image export keeps the native file when conversion was not possible, with no retry or overwrite',async t=>{
  const jpeg={...image,mimeType:'image/jpeg',extension:'jpg'};
  const f=await fixture(t,{fetchImpl:async()=>new Response(JSON.stringify({items:[jpeg]}))});
  await writeFile(join(f.cwd,'portrait.jpg'),'keep');
  const result=await f.run('image_gen',{prompt:'portrait',size:'3:4',output_filename:'portrait.png'});
  const saved=join(f.cwd,'portrait-2.jpg');
  assert.equal(f.requests.length,1);
  assert.equal(f.requests[0].body.format,'png');
  assert.deepEqual(JSON.parse(result.content[0].text).paths,[saved]);
  assert.equal(chatboxItems('image_gen',result)[0].path,saved);
  assert.equal(await readFile(saved,'utf8'),'fixture image');
  assert.equal(await readFile(join(f.cwd,'portrait.jpg'),'utf8'),'keep');
  const alias=await f.run('image_gen',{prompt:'portrait',output_filename:'portrait.jpeg'});
  assert.deepEqual(JSON.parse(alias.content[0].text).paths,[join(f.cwd,'portrait.jpeg')]);
});

test('mismatched gateway metadata and mismatched audio still fail closed',async t=>{
  const f=await fixture(t,{fetchImpl:async()=>new Response(JSON.stringify({items:[{...image,extension:'jpg'}]}))});
  await assert.rejects(f.run('image_gen',{prompt:'poster',output_filename:'plum.png'}),/unsupported media/);
  const voice=await fixture(t);
  await assert.rejects(voice.run('voice_gen',{text:'hello',output_filename:'hello.wav'}),/does not match/);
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

test('voice_gen expressive prosody mode injects tags only when enabled and forwards lang and instructions', async t => {
  // 1. Expressive mode OFF (default): zero expressive prompt guidelines, single-shot direct synthesis
  const off = await fixture(t, {
    generation: {speech: {provider: 'Irodori-TTS', providerId: 'local-irodori-tts', model: 'irodori-v5-zh-mf', irodori: true, expressivePromptEnabled: false}},
    mode: 'auto',
  });
  const offTool = off.tools.find(tool => tool.name === 'voice_gen');
  assert.ok(!offTool.promptGuidelines.some(line => line.includes('expressive prosody')));
  await off.run('voice_gen', {text: '你好世界', lang: 'zh', instructions: '平静清晰'});
  assert.equal(off.requests.length, 1);
  assert.equal(off.requests[0].body.lang, 'zh');
  assert.equal(off.requests[0].body.instructions, '平静清晰');

  // 2. Expressive mode ON: promptInstructions guide precedes first synthesis, no approval on empty read, then synthesizes
  const guideText = 'Use <whisper>...</whisper>, <emphasis>...</emphasis>, [giggle], [soft, gentle] sparingly with instructions.';
  const on = await fixture(t, {
    generation: {speech: {
      provider: 'Irodori-TTS', providerId: 'local-irodori-tts', model: 'irodori-v5-zh-mf',
      irodori: true, expressivePromptEnabled: true, promptInstructions: guideText,
    }},
    mode: 'ask',
  });
  const onTool = on.tools.find(tool => tool.name === 'voice_gen');
  assert.ok(onTool.promptGuidelines.some(line => line.includes('expressive prosody')));
  const branch = [];
  const context = {...on.ctx, sessionManager: {getBranch: () => branch}};
  const guide = await on.run('voice_gen', {}, {context, id: 'read-speech-guide'});
  assert.ok(guide.content[0].text.startsWith(guideText));
  assert.equal(on.confirmations.length, 0);
  assert.equal(on.requests.length, 0);
  branch.push({type: 'message', message: {role: 'toolResult', toolName: 'voice_gen', ...guide}});

  await on.run('voice_gen', {text: '[giggle] <emphasis>太好了</emphasis>！', lang: 'zh', instructions: '轻快喜悦'}, {context, id: 'synth-1'});
  assert.equal(on.confirmations.length, 1);
  assert.equal(on.requests.length, 1);
  assert.equal(on.requests[0].body.text, '[giggle] <emphasis>太好了</emphasis>！');
  assert.equal(on.requests[0].body.lang, 'zh');
  assert.equal(on.requests[0].body.instructions, '轻快喜悦');
});
