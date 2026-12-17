// One private, owner-only Weixin binding. Only printable status leaves this
// process; bot credentials, the update cursor and reply tokens stay here.
import {createHash, randomUUID} from 'node:crypto';
import {readFileSync, renameSync, rmSync, writeFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {rm} from 'node:fs/promises';
import {isMedia, readMedia, receiveMedia, uploadMedia} from './media.mjs';
import {setTimeout as delay} from 'node:timers/promises';
import QRCode from '../vendor/qr/index.js';
import levels from '../vendor/qr/QRErrorCorrectLevel.js';
import * as tencent from '../vendor/tencent/api/api.js';
import {MessageItemType, MessageState, MessageType} from '../vendor/tencent/api/types.js';

const BASE = 'https://ilinkai.weixin.qq.com';
const hash = value => createHash('sha256').update(value).digest('hex').slice(0, 32);
const bindingFor = account => hash(JSON.stringify([account.botId, account.userId]));
const agentId = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id);
const valid = value => typeof value === 'string' && value.trim().length > 0;

function origin(value) {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.port || url.username || url.password ||
        !url.hostname.endsWith('.weixin.qq.com')) throw new Error('Invalid Weixin host');
    return url.origin;
}

function qrRows(url) {
    if (!valid(url) || url.length > 1024) throw new Error('Invalid QR');
    const qr = new QRCode(-1, levels.M);
    qr.addData(Buffer.from(url).toString('latin1'));
    qr.make();
    return qr.modules.map(row => row.map(pixel => pixel ? '1' : '0').join(''));
}

function credentials(account) {
    if (!valid(account.token) || !valid(account.userId) || !valid(account.botId) || !agentId(account.agent))
        throw new Error('Incomplete account');
    return {baseUrl: origin(account.baseUrl), token: account.token};
}

export class Weixin {
    constructor(directory, publish, host, api = tencent) {
        this.file = join(directory, 'weixin.json');
        this.publish = publish;
        this.host = host;
        this.api = api;
        this.account = null;
        this.activity = {};
        this.flow = new AbortController();
    }

    state(phase, extra = {}) {
        const account = this.account;
        this.publish({phase, agent: account?.agent || this.pairingAgent || '', linked: !!account,
            account: account ? '••••' + account.userId.split('@')[0].slice(-4) : '',
            ...this.activity, ...extra});
    }

    save(account) {
        // A partial write must not invalidate the previous login or cursor.
        const tmp = this.file + '.' + randomUUID();
        try {
            writeFileSync(tmp, JSON.stringify(account), {mode: 0o600, flag: 'wx'});
            renameSync(tmp, this.file);
        } finally {
            rmSync(tmp, {force: true});
        }
        this.account = account;
    }

    restore() {
        try {
            const saved = JSON.parse(readFileSync(this.file, 'utf8'));
            credentials(saved);
            if (!Array.isArray(saved.seen) || typeof saved.cursor !== 'string') throw new Error('Invalid cursor');
            this.account = saved;
            if (saved.paused) {
                this.linkHistory();
                this.state('paused');
            }
            else this.start();
        } catch (e) {
            this.state(e.code === 'ENOENT' ? 'idle' : 'storage');
        }
    }

    stop() {
        this.flow.abort();
        this.outgoing = null;
        this.flow = new AbortController();
        this.pin = null;
        this.pairingAgent = '';
        if (this.turn) {
            this.host('im.cancel', {id: this.turn}).catch(() => {});
            this.turn = null;
        }
        if (this.listening) {
            this.listening = false;
            this.api.notifyStop(credentials(this.account)).catch(() => {});
        }
    }

    command(method, args = {}) {
        if (method === 'reply') return this.reply(args);
        try {
            if (method === 'login' && !this.account && agentId(args.agent)) {
                this.stop();
                const {signal} = this.flow;
                this.login(args.agent, signal).catch(() => {
                    if (!signal.aborted) this.state('loginError');
                });
            } else if (method === 'pin' && this.pin && /^\d{1,12}$/.test(args.code)) {
                this.pin(args.code);
                this.pin = null;
                this.state('verifying');
            } else if (method === 'cancel' && !this.account) {
                this.stop();
                this.state('idle');
            } else if (method === 'disconnect') {
                this.stop();
                rmSync(this.file, {force: true});
                this.account = null;
                this.activity = {};
                this.state('idle');
            } else if (method === 'pause' && this.account) {
                this.stop();
                this.save({...this.account, paused: true});
                this.state('paused');
            } else if (method === 'resume' && this.account?.paused && agentId(args.agent)) {
                this.save({...this.account, agent: args.agent, paused: false});
                this.start();
            }
        } catch {
            this.stop();
            this.state('storage');
        }
    }

    async login(agent, signal) {
        this.pairingAgent = agent;
        this.state('loading');
        const data = JSON.parse(await this.api.apiPostFetch({
            baseUrl: BASE, endpoint: 'ilink/bot/get_bot_qrcode?bot_type=3',
            body: JSON.stringify({local_token_list: []}), label: 'qr', timeoutMs: 15000, abortSignal: signal
        }));
        signal.throwIfAborted();
        if (data.ret || !valid(data.qrcode)) throw new Error('No QR');
        const qr = qrRows(data.qrcode_img_content);
        this.state('scan', {qr});
        let baseUrl = BASE, code = '', failures = 0;
        const deadline = Date.now() + 300000;
        while (Date.now() < deadline) {
            const query = new URLSearchParams({qrcode: data.qrcode});
            if (code) query.set('verify_code', code);
            let status;
            try {
                status = JSON.parse(await this.api.apiGetFetch({baseUrl, label: 'login',
                    endpoint: 'ilink/bot/get_qrcode_status?' + query, timeoutMs: 35000}));
                failures = 0;
            } catch (e) {
                signal.throwIfAborted();
                if (e.name !== 'AbortError' && ++failures >= 3) throw e;
                await delay(1200, null, {signal});
                continue;
            }
            signal.throwIfAborted();
            switch (status.status) {
            case 'confirmed': {
                const account = {agent, token: status.bot_token, userId: status.ilink_user_id,
                    botId: status.ilink_bot_id, baseUrl: origin(status.baseurl || BASE), cursor: '', seen: []};
                credentials(account);
                try { this.save(account); } catch { return this.state('storage'); }
                this.start();
                return;
            }
            case 'scaned_but_redirect':
                baseUrl = origin('https://' + status.redirect_host);
                break;
            case 'scaned':
                code = '';
                this.state('scanned');
                break;
            case 'need_verifycode':
                this.state('pin', {wrong: !!code});
                code = await new Promise(resolve => {
                    const expire = () => finish('');
                    const timer = setTimeout(expire, Math.max(0, deadline - Date.now()));
                    function finish(value) {
                        clearTimeout(timer);
                        signal.removeEventListener('abort', expire);
                        resolve(value);
                    }
                    this.pin = finish;
                    signal.addEventListener('abort', expire, {once: true});
                });
                signal.throwIfAborted();
                this.pin = null;
                if (!code) return this.state('expired');
                continue;
            case 'expired': return this.state('expired');
            case 'verify_code_blocked': return this.state('blocked');
            case 'binded_redirect': return this.state('bound');
            case 'wait': break;
            default: throw new Error('Unknown login status');
            }
            await delay(800, null, {signal});
        }
        this.state('expired');
    }

    linkHistory() {
        // Restore the existing transcript even before the next inbound message.
        // Only the opaque binding, never Weixin credentials, reaches the host.
        const {agent} = this.account;
        this.host('im.link', {agent, binding:bindingFor(this.account)}).catch(() => {});
    }

    start() {
        this.linkHistory();
        const {signal} = this.flow;
        this.listening = true;
        this.state('online');
        this.api.notifyStart(credentials(this.account)).catch(() => {});
        this.listen(signal).catch(() => {
            if (signal.aborted) return;
            this.stop();
            this.state('storage');
        });
    }

    async listen(signal) {
        const auth = credentials(this.account);
        let failures = 0, timeoutMs = 35000;
        while (!signal.aborted) {
            let result;
            try {
                result = await this.api.getUpdates({...auth, get_updates_buf: this.account.cursor,
                    timeoutMs, abortSignal: signal});
                signal.throwIfAborted();
                if ([result.ret, result.errcode].includes(-14)) {
                    this.command('disconnect');
                    if (!this.account) this.state('signedOut');
                    return;
                }
                if (result.ret || result.errcode || !Array.isArray(result.msgs ?? []))
                    throw new Error('Update failed');
            } catch {
                if (signal.aborted) return;
                this.state('retrying');
                await delay(Math.min(30000, 1000 * 2 ** Math.min(failures++, 5)), null, {signal});
                continue;
            }
            if (failures) this.state('online');
            failures = 0;
            if (Number.isFinite(result.longpolling_timeout_ms))
                timeoutMs = Math.max(5000, Math.min(60000, result.longpolling_timeout_ms));
            // Keep the batch cursor until every message has been handled.
            for (const msg of result.msgs || []) {
                signal.throwIfAborted();
                await this.receive(msg, signal);
            }
            signal.throwIfAborted();
            if (valid(result.get_updates_buf) && result.get_updates_buf !== this.account.cursor)
                this.save({...this.account, cursor: result.get_updates_buf});
            await delay(300, null, {signal});
        }
    }

    async sendItem(out, clientId, key, item, signal) {
        signal.throwIfAborted();
        if (this.outgoing !== out || out.id !== this.turn) throw new Error('Turn ended');
        if (out.sent.has(key)) return;
        const response = await this.api.sendMessage({...credentials(out.account), body: {msg: {
            from_user_id: '', to_user_id: out.account.userId, client_id: 'umeko-' + clientId,
            message_type: MessageType.BOT, message_state: MessageState.FINISH,
            context_token: out.context, item_list: [item]
        }}});
        signal.throwIfAborted();
        if (response.ret || response.errcode) throw new Error('Send failed');
        out.sent.add(key);
        this.activity.sent = Date.now();
    }

    reply({id, deliveryId, text = '', workspace, paths = []}) {
        const out = this.outgoing;
        if (!out || id !== out.id || id !== this.turn || out.signal.aborted || !agentId(deliveryId)) return;
        // Parallel tool calls share this one turn's ordered send queue. Credentials
        // and the reply token are captured at receipt, never supplied by Pi.
        const signal = AbortSignal.any([out.signal, AbortSignal.timeout(60000)]);
        out.tail = out.tail.then(async () => {
            if (out.signal.aborted || this.outgoing !== out) return;
            let ok = false;
            const before = out.sent.size;
            try {
                if (typeof text !== 'string' || [...text].length > 2600 || !Array.isArray(paths) ||
                    paths.length > 8 || (!paths.length && !valid(text))) throw new Error('Invalid reply');
                signal.throwIfAborted();
                const files = paths.length ? await readMedia(workspace, paths) : [];
                if (valid(text)) {
                    const body = text.trim();
                    await this.sendItem(out, deliveryId, hash(body.replace(/\r\n?/g, '\n')),
                        {type:MessageItemType.TEXT, text_item:{text:body}}, signal);
                }
                for (const [index, file] of files.entries()) {
                    signal.throwIfAborted();
                    const key = file.digest + ':' + file.name;
                    if (out.sent.has(key)) continue;
                    const item = await uploadMedia(this.api, credentials(out.account), out.account.userId, file, signal);
                    await this.sendItem(out, hash(deliveryId + ':' + index), key, item, signal);
                }
                ok = true;
            } catch {
                if (!out.signal.aborted) this.activity.issue = 'send';
            }
            if (out.signal.aborted || this.outgoing !== out) return;
            this.state('working');
            const error = ok ? '' : out.sent.size > before ? 'partial' : 'send';
            await this.host('im.sent', {id, deliveryId, ok, error}).catch(() => {});
        });
        return out.tail;
    }

    async receive(msg, signal) {
        signal.throwIfAborted();
        const account = this.account;
        if (!msg || msg.from_user_id !== account.userId || msg.group_id || msg.delete_time_ms ||
            msg.message_type !== MessageType.USER || msg.message_state === MessageState.GENERATING ||
            (msg.to_user_id && msg.to_user_id !== account.botId)) return;
        const items = Array.isArray(msg.item_list) ? msg.item_list : [];
        // Weixin sometimes provides a voice transcript without a CDN reference.
        const media = items.filter(item => isMedia(item) && (item.type !== MessageItemType.VOICE ||
            item.voice_item?.media || !valid(item.voice_item?.text)));
        const text = items.map(item => item?.type === MessageItemType.TEXT ? item.text_item?.text
            : item?.type === MessageItemType.VOICE ? item.voice_item?.text : '').filter(valid).join('\n').trim();
        const key = hash(String(msg.message_id || msg.client_id || msg.seq ||
            JSON.stringify([msg.create_time_ms, msg.context_token, items])));
        if (account.seen.includes(key)) return;
        this.activity = {received: Date.now(), sent: this.activity.sent};
        if ((!text && !media.length) || [...text].length > 1000 || !valid(msg.context_token)) {
            this.activity.issue = [...text].length > 1000 ? 'long' : 'unsupported';
            return this.state('online');
        }

        const id = randomUUID().replaceAll('-', '');
        // Mark before dispatch: never rerun an external command after a restart.
        this.save({...account, seen: [...account.seen.slice(-127), key]});
        this.turn = id;
        const out = {id, account, signal, context: msg.context_token, sent: new Set(), tail: Promise.resolve()};
        this.outgoing = out;
        this.state('working');
        const folder = join(dirname(this.file), 'incoming-' + id);
        try {
            const args = {id, agent: account.agent, group: '微信私聊', sender: '微信用户', text,
                timestamp: new Date().toISOString(), binding: bindingFor(account)};
            if (media.length) {
                try {
                    args.attachments = await receiveMedia(media, folder,
                        AbortSignal.any([signal, AbortSignal.timeout(65000)]));
                    signal.throwIfAborted();
                } catch (e) {
                    if (!signal.aborted) this.activity.issue = 'media';
                    throw e;
                }
            }
            const deadline = Date.now() + 1800000;
            let result = await this.host('im.startDirect', args);
            while (!signal.aborted && ['busy', 'running'].includes(result.state)) {
                if (Date.now() >= deadline) throw new Error('Turn timeout');
                await delay(result.state === 'busy' ? 2000 : 750, null, {signal});
                result = result.state === 'busy' ? await this.host('im.startDirect', args)
                    : await this.host('im.status', {id});
            }
            signal.throwIfAborted();
            if (result.state !== 'completed') throw new Error('Turn failed');
            await out.tail;
            signal.throwIfAborted();
            if (!out.sent.size) throw new Error('No IM_reply delivery');
        } catch {
            if (signal.aborted) return;
            this.activity.issue ||= 'agent';
            this.host('im.cancel', {id}).catch(() => {});
        } finally {
            // On acceptance the host atomically moved this directory into the
            // bound channel. Clean up any unaccepted or partial download.
            if (media.length) await rm(folder, {recursive:true, force:true}).catch(() => {});
        }
        if (signal.aborted) return;
        this.outgoing = null;
        this.turn = null;
        this.state('online');
    }
}
