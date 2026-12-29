import test from 'node:test';
import assert from 'node:assert/strict';
import {existsSync, mkdtempSync, realpathSync, writeFileSync, readFileSync, rmSync, statSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, dirname} from 'node:path';
import {decryptAesEcb, encryptAesEcb} from '../umeko-plugins/im-bot/vendor/tencent/cdn/aes-ecb.js';
import {Weixin} from '../umeko-plugins/im-bot/scripts/weixin.mjs';
import {buildBaseInfo, parseWeixinApiJson} from '../umeko-plugins/im-bot/vendor/tencent/api/api.js';

import {EventEmitter} from 'node:events';
import {setTimeout as delay} from 'node:timers/promises';
import {DirectBot} from '../umeko-plugins/im-bot/scripts/direct.mjs';
import {connect as feishu} from '../umeko-plugins/im-bot/scripts/feishu.mjs';
import {connect as qqbot} from '../umeko-plugins/im-bot/scripts/qqbot.mjs';
import sdk from '../umeko-plugins/im-bot/vendor/transport.cjs';

async function until(check) {
    for (let i = 0; i < 200; i++) {
        if (check()) return;
        await delay(5);
    }
    assert.fail('Timed out waiting for adapter');
}

const agent = 'a'.repeat(32);
const account = {agent, userId: 'self@im.wechat', botId: 'bot@im.bot', token: 'private-token',
    baseUrl: 'https://ilinkai.weixin.qq.com', cursor: '', seen: []};
const msg = {message_id: '9007199254740993', from_user_id: account.userId, to_user_id: account.botId,
    context_token: 'private-context', message_type: 1, item_list: [{type: 1, text_item: {text:'Hello'}}]};

function fixture(t) {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'im-bot-')));
    const calls = [], states = [], deliveries = [];
    const api = {
        notifyStart: async () => {}, notifyStop: async () => {},
        apiPostFetch: async () => JSON.stringify({qrcode:'ticket',qrcode_img_content:'https://example.org/qr'}),
        getUpdates: async () => new Promise(() => {}),
        sendMessage: async params => { deliveries.push(params.body.msg); return {ret:0}; }
    };
    const bot = new Weixin(dir, state => states.push(state), async (op,args) => {
        calls.push({op,args});
        if (op === 'im.startDirect') {
            await bot.command('reply',{id:args.id, deliveryId:'d'.repeat(32), text:'Final reply'});
        }
        return {state: 'completed', reply: 'Never send this'};
    }, api);
    t.after(() => { bot.stop(); rmSync(dir, {recursive:true, force:true}); });
    return {api, bot, states, calls, deliveries};
}

test('uses Tencent API identity and lossless 64-bit message IDs', () => {
    assert.deepEqual(buildBaseInfo(), {channel_version:'2.4.10', bot_agent:'Umeko/1.0'});
    assert.equal(parseWeixinApiJson('{"message_id":9007199254740993}').message_id, msg.message_id);
});

test('QR + phone verification, pause, persisted binding, switch, disconnect', async t => {
    const {bot, api, states} = fixture(t);
    api.apiGetFetch = async ({endpoint}) => {
        if (!endpoint.includes('verify_code=0021')) return '{"status":"need_verifycode"}';
        return JSON.stringify({status:'confirmed',bot_token:account.token,
            ilink_bot_id:account.botId, ilink_user_id:account.userId});
    };
    const login = bot.login(agent, bot.flow.signal);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(states.at(-1).phase, 'pin');
    assert.ok(states.some(state => state.qr?.length >= 21));
    bot.command('pin', {code:'0021'});
    await login;
    assert.equal(states.at(-1).phase, 'online');
    if (process.platform !== 'win32') assert.equal(statSync(bot.file).mode & 0o077, 0);
    bot.command('pause');
    bot.restore();
    assert.equal(states.at(-1).phase, 'paused');
    bot.command('resume', {agent:'b'.repeat(32)});
    assert.equal(states.at(-1).agent, 'b'.repeat(32));
    bot.command('disconnect');
    assert.equal(existsSync(bot.file),false);
    assert.equal(states.at(-1).linked,false);
    assert.doesNotMatch(JSON.stringify(states), /private-token|0021|self@im.wechat/);
});

test('only owner text is accepted, routed to its original context and deduplicated across restart', async t => {
    const {bot, calls, states, deliveries} = fixture(t);
    bot.save(account);
    for (const patch of [{from_user_id:'other'}, {to_user_id:'other'}, {group_id:'group'},
        {message_type:2}, {message_state:1}, {item_list:[]}, {context_token:''}]) {
        await bot.receive({...msg, ...patch}, bot.flow.signal);
    }
    assert.equal(calls.length, 0);
    await bot.receive(msg, bot.flow.signal);
    bot.restore();
    await bot.receive(msg, bot.flow.signal);
    assert.deepEqual(calls.map(c=>c.op),['im.startDirect','im.sent','im.link']);
    assert.equal(calls[2].args.binding,calls[0].args.binding);
    assert.equal(calls[1].op,'im.sent');
    assert.equal(calls[1].args.ok,true);
    assert.equal(calls[0].op,'im.startDirect');
    assert.equal(calls[0].args.text,'Hello');
    assert.equal(calls[0].args.agent,agent);
    assert.equal(deliveries.length,1);
    assert.equal(deliveries[0].context_token,msg.context_token);
    assert.equal(deliveries[0].to_user_id,account.userId);
    assert.equal(deliveries[0].item_list[0].text_item.text, 'Final reply');
    assert.doesNotMatch(JSON.stringify([states,calls]), /private-token|private-context|self@im.wechat/);
});

test('stopping mid-turn cancels the exact turn and discards its late result', async t => {
    const {bot, deliveries} = fixture(t);
    bot.save(account);
    let finish, started, cancelled;
    bot.host = async (op, args) => {
        if (op === 'im.cancel') { cancelled = args.id; return; }
        started = args.id;
        return new Promise(resolve => { finish = resolve; });
    };
    const work = bot.receive(msg, bot.flow.signal);
    bot.command('pause');
    assert.ok(started && cancelled === started);
    finish({state:'completed', reply:'Too late'});
    await work;
    assert.equal(deliveries.length,0);
    assert.ok(JSON.parse(readFileSync(bot.file)).paused);
});

test('refuses off-domain QR redirects and stale login confirmations', async t => {
    const {bot, api} = fixture(t);
    api.apiGetFetch = async () => '{"status":"scaned_but_redirect","redirect_host":"attacker.example"}';
    await assert.rejects(bot.login(agent, bot.flow.signal), /Invalid Weixin host/);
    api.apiGetFetch = async () => {
        bot.command('cancel');
        return JSON.stringify({status:'confirmed',bot_token:account.token,
            ilink_bot_id:account.botId, ilink_user_id:account.userId});
    };
    await assert.rejects(bot.login(agent, bot.flow.signal), {name:'AbortError'});
    assert.ok(!existsSync(bot.file));
});

test('expired token stops polling and clears the persisted login', async t => {
    const {bot, api, states} = fixture(t);
    bot.save(account);
    api.getUpdates = async () => ({errcode:-14});
    bot.start();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(states.at(-1).phase, 'signedOut');
    assert.ok(!existsSync(bot.file));
});

test('IM_reply only: never auto-forward the final assistant message', async t => {
    const {bot, states, deliveries} = fixture(t);
    bot.save(account);
    bot.host = async () => ({state:'completed', reply:'Private'});
    await bot.receive(msg, bot.flow.signal);
    assert.deepEqual(deliveries, []);
    assert.equal(states.at(-1).issue,'agent');
});

test('parallel calls use the current turn only and do not resend duplicate text', async t => {
    const {bot, deliveries} = fixture(t);
    bot.save(account);
    bot.host = async (op, {id}) => {
        if (op !== 'im.startDirect') return {};
        const reply = (deliveryId, text, turn = id) => bot.command('reply',
            {id:turn, deliveryId:deliveryId.repeat(32), text});
        await Promise.all([reply('a','progress'), reply('b','final'), reply('c','progress'),
            reply('d','other',agent)]);
        return {state:'completed', reply:'PRIVATE'};
    };
    await bot.receive(msg, bot.flow.signal);
    assert.deepEqual(deliveries.map(m => m.item_list[0].text_item.text),['progress','final']);
});

test('encrypted owner media in both directions, two key formats and ordered mixed delivery', async t => {
    const {bot, api, deliveries, states} = fixture(t);
    const root = dirname(bot.file);
    const key = Buffer.from('0123456789abcdef');
    const png = Buffer.from('89504e470d0a1a0a01','hex');
    const doc = Buffer.from('report');
    const file = {type:4, file_item:{file_name:'../../报告.pdf',
        media:{encrypt_query_param:'a + b', aes_key:Buffer.from(key.toString('hex')).toString('base64')}}};
    const image = {type:2, image_item:{aeskey:key.toString('hex'),
        media:{full_url:'https://novac2c.cdn.weixin.qq.com/c2c/photo'}}};
    const requests = [], plain = [], tickets = [], acks = [];
    api.getUploadUrl = async req => {
        tickets.push(req);
        return tickets.length === 1 ? {upload_param:'safe'}
            : {upload_full_url:'https://novac2c.cdn.weixin.qq.com/c2c/signed'};
    };
    t.mock.method(globalThis,'fetch',async (url, options) => {
        requests.push(url);
        assert.equal(options.redirect,'error');
        assert.equal(options.headers?.Authorization, undefined);
        if (options.method === 'POST') {
            const request = tickets.at(-1);
            assert.equal(request.to_user_id,account.userId);
            assert.equal(options.body.length,request.filesize);
            plain.push(decryptAesEcb(options.body,Buffer.from(request.aeskey,'hex')));
            return new Response(null,{headers:{'x-encrypted-param':'new-ref'}});
        }
        return new Response(encryptAesEcb(url.pathname.endsWith('photo') ? png : doc,key));
    });
    bot.save(account);
    let folder, received;
    bot.host = async (op, args) => {
        if (op === 'im.sent') { acks.push(args); return {}; }
        if (op !== 'im.startDirect') return {};
        received = args;
        folder = join(root, 'incoming-' + args.id);
        const paths = args.attachments.map(item=>join(folder,item.name));
        await bot.command('reply',{id:args.id, deliveryId:agent, text:'done', workspace:folder, paths});
        return {state:'completed'};
    };
    const incoming = {...msg, item_list:[image,file]};
    await bot.receive({...incoming,from_user_id:'another'}, bot.flow.signal);
    assert.equal(requests.length,0);
    await bot.receive(incoming, bot.flow.signal);
    assert.equal(requests[1].searchParams.get('encrypted_query_param'),'a + b');
    assert.equal(received.text,'');
    assert.deepEqual(received.attachments.map(a=>a.name),['image.png','报告.pdf']);
    assert.equal(existsSync(folder),false);
    assert.deepEqual(plain,[png,doc]);
    assert.deepEqual(tickets.map(req=>req.media_type),[1,3]);
    assert.deepEqual(deliveries.map(m=>m.item_list[0].type),[1,2,4]);
    assert.equal(new Set(deliveries.map(m=>m.client_id)).size,3);
    assert.ok(deliveries.every(m=>m.context_token === msg.context_token && m.to_user_id === account.userId));
    assert.equal(deliveries[2].item_list[0].file_item.file_name,'报告.pdf');
    assert.equal(deliveries[2].item_list[0].file_item.len,String(doc.length));
    assert.equal(Buffer.from(deliveries[1].item_list[0].image_item.media.aes_key,'base64').toString(),tickets[0].aeskey);
    assert.equal(acks.length,1);
    assert.ok(acks[0].ok);
    assert.doesNotMatch(JSON.stringify([received,states]),/private-context|weixin.qq.com|aes_key|private-token/);
});

test('unexpected CDN hosts, bad keys and excessive payloads never reach the model', async t => {
    const {bot, calls, states, deliveries} = fixture(t);
    bot.save(account);
    const fetch = t.mock.method(globalThis,'fetch',async () =>
        new Response('oversized',{headers:{'content-length':'99999999'}}));
    let count = 0;
    for (const media of [{full_url:'https://malicious.example/photo'},
        {full_url:'http://novac2c.cdn.weixin.qq.com/file'}, {encrypt_query_param:'opaque',aes_key:'invalid'},
        {encrypt_query_param:'oversized'}]) {
        await bot.receive({...msg, message_id:String(++count), item_list:[{type:2,image_item:{media}}]},bot.flow.signal);
        assert.equal(states.at(-1).issue,'media');
    }
    assert.equal(fetch.mock.callCount(),1);
    assert.equal(calls.filter(c=>c.op === 'im.startDirect').length,0);
    assert.equal(deliveries.length,0);
});

test('failed upload reports partial delivery without forwarding assistant text', async t => {
    const {bot, api, deliveries} = fixture(t);
    bot.save(account);
    const workspace = dirname(bot.file), path = join(workspace,'file.txt');
    writeFileSync(path,'fixture');
    api.getUploadUrl = async () => ({ret:1});
    let ack;
    bot.host = async (op, args) => {
        if (op === 'im.sent') { ack = args; return {}; }
        if (op === 'im.startDirect') await bot.command('reply',
            {id:args.id,deliveryId:agent,workspace,paths:[path],text:'caption'});
        return {state:'completed',reply:'Not for Weixin'};
    };
    await bot.receive(msg,bot.flow.signal);
    assert.equal(ack.ok,false);
    assert.equal(ack.error,'partial');
    assert.equal(deliveries.length,1);
});

test('voice transcripts without media are accepted and MP4 uses native video delivery', async t => {
    const {bot, api, deliveries} = fixture(t);
    bot.save(account);
    const workspace = dirname(bot.file), path = join(workspace,'demo.mp4');
    writeFileSync(path,Buffer.from('000000186674797069736F6D','hex'));
    let received, ticket;
    api.getUploadUrl = async request => {
        ticket = request;
        return {upload_param:'video-ticket'};
    };
    t.mock.method(globalThis,'fetch',async () => new Response(null,{headers:{'x-encrypted-param':'video-ref'}}));
    bot.host = async (op, args) => {
        if (op !== 'im.startDirect') return {};
        received = args.text;
        await bot.command('reply',{id:args.id,deliveryId:agent,workspace,paths:[path]});
        return {state:'completed'};
    };
    await bot.receive({...msg,item_list:[{type:3,voice_item:{text:'视频'}}]},bot.flow.signal);
    assert.equal(received,'视频');
    assert.equal(ticket.media_type,2);
    const [item] = deliveries[0].item_list;
    assert.equal(item.type,5);
    assert.equal(item.video_item.video_size,ticket.filesize);
    assert.equal(item.video_item.media.encrypt_query_param,'video-ref');
});

test('direct bot pairing gates downloads, filters replays, queues and routes only tool replies', async t => {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'direct-')));
    const states = [], calls = [], sent = [];
    let adapter, downloads = 0;
    const bot = new DirectBot(dir, 'feishu', state => states.push(state), async (op, args) => {
        calls.push([op, args]);
        if (op === 'im.startDirect') {
            await bot.command('reply', {id:agent, text:'wrong turn', deliveryId:agent});
            for (const text of ['Progress', 'Progress', 'Done']) {
                await bot.command('reply', {id:args.id, text, deliveryId:agent});
            }
        }
        return {state:'completed', reply:'private'};
    }, async () => ({connect:async options => {
        adapter = options;
        return {send:async item => sent.push(item)};
    }}));
    t.after(() => { bot.stop(); rmSync(dir,{recursive:true,force:true}); });
    bot.command('login', {agent, appId:'fixture', appSecret:'fixture-secret'});
    await until(() => bot.phase === 'pairing');
    const old = bot.code;
    bot.command('pair');
    assert.notEqual(old,bot.code);
    const pairing = {sender:'owner-id', direct:true, id:'pair', text:bot.code.toLowerCase()};
    const msg = {...pairing, id:'first-message', text:'hello', files:[{name:'../test.txt',
        download:async () => { downloads++; return Buffer.from('fixture'); }}]};
    adapter.receive({...pairing, direct:false});
    adapter.receive({...pairing, text:old});
    adapter.receive(msg);
    assert.equal(bot.phase,'pairing');
    adapter.receive(pairing);
    assert.equal(bot.phase,'online');
    adapter.receive(pairing);
    adapter.receive({...msg, sender:'other-id'});
    adapter.receive({...msg, direct:false});
    assert.equal(downloads,0);
    assert.equal(calls.length,0);
    await Promise.all([adapter.receive(msg),adapter.receive({...msg,id:'second-message',text:'next',files:[]})]);
    assert.equal(downloads,1);
    assert.deepEqual(sent.map(item => [item.recipient,item.messageId,item.text]), [
        ['owner-id','first-message','Progress'],['owner-id','first-message','Done'],
        ['owner-id','second-message','Progress'],['owner-id','second-message','Done']]);
    const starts = calls.filter(([op])=>op==='im.startDirect').map(([,args])=>args);
    assert.deepEqual(starts.map(item=>item.text), ['hello','next']);
    assert.equal(starts[0].attachments[0].name,'test.txt');
    assert.doesNotMatch(JSON.stringify([states,calls]), /fixture-secret|owner-id|first-message/);
    assert.ok(!JSON.stringify(calls).includes(pairing.text));
    adapter.connection(false);
    assert.equal(bot.phase,'retrying');
    adapter.connection(true);
    assert.equal(bot.phase,'online');
    bot.command('pause');
    assert.ok(adapter.signal.aborted);
    const switched = 'e'.repeat(32);
    bot.command('resume', {agent:switched});
    await until(() => bot.phase === 'online');
    assert.equal(bot.account.agent,switched);
    await adapter.receive(msg);
    assert.equal(downloads,1);
    adapter.failed();
    assert.equal(bot.phase,'loginError');
    bot.command('disconnect');
    assert.ok(!existsSync(bot.file));
});

test('custom adapter must be local API v1, loaded only with the previously trusted entry hash', async t => {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'adapter-')));
    const entry = join(dir,'adapter.mjs');
    const bot = new DirectBot(dir,'custom',()=>{},async()=>({}));
    t.after(() => { bot.stop(); rmSync(dir,{recursive:true,force:true}); });
    bot.command('login',{agent,path:'https://example.org/adaptor.mjs'});
    assert.equal(bot.phase,'adapterError');
    writeFileSync(entry,'export const apiVersion = 2; export function connect() {}');
    bot.command('login',{agent,path:entry});
    await until(() => bot.phase === 'adapterError');
    writeFileSync(entry,'export const apiVersion = 1; export async function connect(){return {async send(){}}}');
    bot.command('login',{agent,path:entry});
    await until(() => bot.phase === 'pairing');
    bot.command('pause');
    writeFileSync(entry, 'throw new Error("changed")');
    bot.command('resume',{agent});
    await until(() => bot.phase === 'adapterError');
    assert.ok(bot.account.paused);
});

test('real Feishu dispatcher accepts only user p2p, handles resources and sends to open_id', async t => {
    const flow = new AbortController(), {signal} = flow;
    t.after(() => flow.abort());
    const requests = [], events = [], status = [];
    let dispatcher, callbacks, closed;
    const appId = 'cli_0123456789abcdef';
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const {pathname:path, search} = new URL(url);
        requests.push({path, search, ...options});
        if (path.endsWith('/internal')) return Response.json({code:0, tenant_access_token:'fixture', expire:7200});
        if (path.includes('/resources/')) return new Response('bytes');
        if (path.endsWith('/images')) return Response.json({code:0,data:{image_key:'image-key'}});
        if (path.endsWith('/files')) return Response.json({code:0,data:{file_key:'file-key'}});
        return Response.json({code:0,data:{message_id:'sent'}});
    });
    const bot = await feishu({appId, appSecret:'private', signal,
        receive:message => events.push(message), connection:online => status.push(online)}, {
        EventDispatcher:sdk.EventDispatcher,
        WSClient:class {
            constructor(options) { callbacks = options; }
            async start({eventDispatcher}) { dispatcher = eventDispatcher; callbacks.onReady(); }
            close() { closed = true; }
        }
    });
    const event = (chat_type, sender_type, content, message_type = 'text') => dispatcher.invoke({
        schema:'2.0', header:{app_id:appId, event_type:'im.message.receive_v1'},
        event:{sender:{sender_type,sender_id:{open_id:'sender'}},
            message:{message_type, message_id:'message', chat_type, content:JSON.stringify(content)}}
    },{needCheck:false});
    await event('group','user',{text:'ignored'});
    await event('p2p','app',{text:'ignored'});
    await event('p2p','user',{text:'hello'});
    await event('p2p','user',{file_key:'opaque',file_name:'report.txt'},'file');
    assert.equal(events.length,2);
    assert.equal(events[0].sender,'sender');
    assert.equal(events[0].text,'hello');
    assert.equal(requests.length,0);
    const file = events[1].files[0];
    assert.equal((await file.download({limit:32, signal})).toString(),'bytes');
    assert.equal(requests[1].path,'/open-apis/im/v1/messages/message/resources/opaque');
    assert.equal(requests[1].search,'?type=file');
    await assert.rejects(file.download({limit:1, signal}));
    const recipient = events[0].sender;
    await bot.send({recipient,text:'hello',signal});
    await bot.send({recipient,file:{name:'report.txt',bytes:Buffer.from('report')},signal});
    await bot.send({recipient,file:{name:'photo.png',bytes:Buffer.from('89504e470d0a1a0a','hex')},signal});
    const sent = requests.filter(r => r.path.endsWith('/messages')).map(r=>JSON.parse(r.body));
    assert.deepEqual(sent.map(m=>m.msg_type), ['text','file','image']);
    assert.deepEqual(sent.map(m=>JSON.parse(m.content)), [{text:'hello'},{file_key:'file-key'},{image_key:'image-key'}]);
    assert.ok(sent.every(m=>m.receive_id === recipient));
    assert.ok(requests.slice(1).every(r=>r.headers.Authorization === 'Bearer fixture'));
    assert.equal(requests.filter(r => r.path.endsWith('/internal')).length,1);
    callbacks.onReconnecting();
    callbacks.onReconnected();
    assert.deepEqual(status,[false,true]);
    flow.abort();
    assert.ok(closed);
});

test('QQ identifies, resumes, filters groups and confines uploads and passive replies to the original C2C message', async t => {
    const flow = new AbortController(), {signal} = flow;
    t.after(() => flow.abort());
    const requests = [], events = [], frames = [], status = [];
    let socket;
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        const path = new URL(url).pathname;
        requests.push({path, ...options});
        if (path.endsWith('/getAppAccessToken')) return Response.json({access_token:'fixture', expires_in:'7200'});
        if (path === '/gateway') return Response.json({url:'wss://gateway.qq.com'});
        if (path === '/sample') return new Response('bytes');
        if (path.endsWith('/files')) return Response.json({file_info:'file-ticket'});
        return Response.json({id:'delivered'});
    });
    class WebSocket extends EventEmitter {
        constructor() {
            super();
            socket = this;
            setImmediate(()=>this.frame({op:10,d:{heartbeat_interval:60000}}));
        }
        frame(frame) { this.emit('message',Buffer.from(JSON.stringify(frame))); }
        send(data) {
            const frame = JSON.parse(data);
            frames.push(frame);
            this.frame({op:0, t:frame.op === 6 ? 'RESUMED' : 'READY', s:1, d:{session_id:'session'}});
        }
        terminate() { this.emit('close',1000); }
    }
    const bot = await qqbot({appId:'123',appSecret:'private',signal,
        receive:message => events.push(message), connection:online => status.push(online)}, {WebSocket});
    assert.deepEqual(frames[0],{op:2,d:{token:'QQBot fixture', intents:1<<25,shard:[0,1]}});
    const message = {op:0,t:'C2C_MESSAGE_CREATE',s:2,d:{id:'incoming',author:{user_openid:'user'},
        content:'hello',attachments:[{url:'//cdn.qpic.cn/sample'}, {url:'https://example.org/evil'}]}};
    socket.frame({...message,t:'GROUP_AT_MESSAGE_CREATE'});
    socket.frame({...message,d:{...message.d,group_openid:'group'}});
    socket.frame(message);
    assert.equal(events.length,1);
    const {id:messageId,sender:recipient,files} = events[0];
    assert.equal((await files[0].download({limit:32,signal})).toString(),'bytes');
    assert.deepEqual(requests.at(-1).headers,{});
    assert.throws(()=>files[1].download({limit:32,signal}));
    socket.frame({op:7});
    await until(()=>frames.length === 2);
    assert.deepEqual(status,[false,true]);
    assert.deepEqual(frames[1],{op:6,d:{token:'QQBot fixture',session_id:'session',seq:2}});
    await bot.send({recipient,messageId,text:'progress',signal});
    await bot.send({recipient,messageId,file:{name:'note.txt',mediaType:3,bytes:Buffer.from('file')},signal});
    const [text,upload,media] = requests.slice(-3);
    assert.equal(upload.path,'/v2/users/user/files');
    assert.deepEqual(JSON.parse(upload.body),{file_type:4, file_name:'note.txt',file_data:'ZmlsZQ==',srv_send_msg:false});
    assert.equal(text.path,'/v2/users/user/messages');
    assert.equal(media.path,text.path);
    assert.deepEqual(JSON.parse(text.body),{msg_type:0,msg_id:messageId,msg_seq:1,content:'progress'});
    assert.deepEqual(JSON.parse(media.body),{msg_type:7,msg_id:messageId,msg_seq:2,media:{file_info:'file-ticket'}});
    await assert.rejects(bot.send({recipient, signal, text:'no reply id'}));
});

test('disconnect during a pending send cancels its turn and suppresses late adapter callbacks', async t => {
    const dir = realpathSync(mkdtempSync(join(tmpdir(), 'disconnect-')));
    const states = [], calls = [];
    let adapter, finish, aborted;
    const bot = new DirectBot(dir, 'qqbot', state => states.push(state), async (op, args) => {
        calls.push(op);
        if (op === 'im.startDirect') {
            await bot.command('reply', {id:args.id, text:'pending', deliveryId:agent});
        }
        return {state:'completed'};
    }, async () => ({connect:async options => {
        adapter = options;
        return {send:({signal}) => new Promise(resolve => {
            signal.addEventListener('abort', () => { aborted = true; });
            finish = resolve;
        })};
    }}));
    t.after(() => { bot.stop(); rmSync(dir,{recursive:true,force:true}); });
    bot.command('login',{agent,appId:'1234',appSecret:'fixture'});
    await until(() => bot.phase === 'pairing');
    const message = {sender:'user', id:'first', direct:true, text:bot.code};
    adapter.receive(message);
    const turn = adapter.receive({...message, id:'second', text:'request'});
    await until(() => !!finish);
    bot.command('disconnect');
    assert.ok(aborted);
    finish();
    await turn;
    adapter.receive({...message,id:'late',text:'late'});
    adapter.connection(true);
    adapter.failed();
    assert.deepEqual(calls,['im.startDirect','im.cancel']);
    assert.equal(states.at(-1).phase,'idle');
    assert.ok(!bot.activity.sent && !existsSync(bot.file));
});
