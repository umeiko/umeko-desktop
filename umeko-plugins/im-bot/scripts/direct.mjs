// Host side of the direct-message adapter API. One ordered inbox per channel.
// Credentials and network addresses never enter the model's message envelope.
import {createHash, randomBytes, randomUUID} from 'node:crypto';
import {existsSync, readFileSync, renameSync, rmSync, statSync, writeFileSync} from 'node:fs';
import {mkdir, rm, writeFile} from 'node:fs/promises';
import {isAbsolute, join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';
import {fileName, imageFormat, readMedia} from './media.mjs';

const titles = {feishu:'飞书', qqbot:'QQ', custom:'第三方 IM'};
const hash = value => createHash('sha256').update(value).digest('hex');
const uuid = () => randomUUID().replaceAll('-', '');
const valid = (s, n) => typeof s === 'string' && s.trim().length && s.length <= n;
const maxBytes = 32 * 1024 * 1024;

function entryDigest(path) {
    if (!isAbsolute(path) || /^[\\/]{2}/.test(path) || !path.endsWith('.mjs') || !statSync(path).isFile())
        throw new Error('Invalid local adapter');
    return hash(readFileSync(path));
}

async function load(channel, account) {
    if (channel === 'feishu') return import('./feishu.mjs');
    if (channel === 'qqbot') return import('./qqbot.mjs');
    // User-supplied adapters are local, trusted code. Require confirmation
    // again if the selected entry file changed since it was enabled.
    if (channel !== 'custom' || entryDigest(account.path) !== account.digest) throw new Error('Invalid adapter');
    const url = pathToFileURL(account.path);
    url.searchParams.set('revision', account.digest);
    const adapter = await import(url.href);
    if (adapter.apiVersion !== 1 || typeof adapter.connect !== 'function') throw new Error('Invalid adapter');
    return adapter;
}

async function stage(files, folder, signal) {
    if (!Array.isArray(files) || files.length > 8) throw new Error('Too many attachments');
    await mkdir(folder, {mode:0o700});
    const items = [], used = new Set();
    let remaining = maxBytes;
    for (const file of files) {
        const bytes = await file.download({signal, limit:remaining});
        signal.throwIfAborted();
        if (!Buffer.isBuffer(bytes) || !bytes.length || bytes.length > remaining) throw new Error('Invalid attachment');
        remaining -= bytes.length;
        const format = imageFormat(bytes);
        let name = fileName(file.name || (format ? 'image.' + format : 'attachment.bin'));
        while (used.has(name.toLowerCase())) name = 'copy-' + name;
        used.add(name.toLowerCase());
        await writeFile(join(folder, name), bytes, {mode:0o600, flag:'wx', signal});
        items.push({name, kind:format ? 'image' : 'file', format});
    }
    return items;
}

export class DirectBot {
    constructor(directory, channel, publish, host, loader = load) {
        if (!Object.hasOwn(titles, channel)) throw new Error('Unknown channel');
        this.channel = channel;
        this.directory = directory;
        this.file = join(directory, channel + '.json');
        this.publish = publish;
        this.host = host;
        this.loader = loader;
        this.activity = {};
        this.inbox = Promise.resolve();
        this.queued = 0;
    }
    state(phase) {
        const a = this.account;
        this.phase = phase;
        this.publish({phase, linked:!!a, agent:a?.agent || '', account:a ? '••••' + a.appId.slice(-4) : '',
            ...(phase === 'pairing' ? {code:this.code} : {}), ...this.activity});
    }
    save(account) {
        if (account === this.account) return;
        const tmp = this.file + '.' + uuid();
        try {
            writeFileSync(tmp, JSON.stringify(account), {mode:0o600, flag:'wx'});
            renameSync(tmp, this.file);
            this.account = account;
        } finally { rmSync(tmp, {force:true}); }
    }
    restore() {
        if (!existsSync(this.file)) return this.state('idle');
        try {
            const account = JSON.parse(readFileSync(this.file, 'utf8'));
            if (!/^[a-f0-9]{32}$/.test(account.agent) || !Array.isArray(account.seen) ||
                !valid(account.appId, 256) || typeof account.owner !== 'string') throw new Error('Invalid account');
            this.account = account;
            if (account.paused) this.state('paused');
            else this.start(account);
        } catch { this.state('storage'); }
    }
    stop() {
        this.flow?.abort();
        clearTimeout(this.expiry);
        if (this.turn) this.host('im.cancel', {id:this.turn.id}).catch(() => {});
        this.turn = null;
        this.connection = null;
        this.code = '';
    }
    command(method, args = {}) {
        if (method === 'reply') return this.reply(args);
        try {
            if (method === 'disconnect') {
                this.stop();
                rmSync(this.file, {force:true});
                this.account = null;
                this.activity = {};
                this.state('idle');
            } else if (method === 'pause' || method === 'cancel') {
                this.stop();
                if (this.account) this.save({...this.account, paused:true});
                this.state(this.account ? 'paused' : 'idle');
            } else if (method === 'pair' && this.connection && !this.account.owner) {
                this.pair();
            } else if (/^[a-f0-9]{32}$/.test(args.agent)) {
                if (method === 'resume' && this.account) {
                    this.start({...this.account, agent:args.agent, paused:false});
                } else if (method === 'login' && !this.account) {
                    const appId = (args.appId || '').trim(), appSecret = (args.appSecret || '').trim();
                    const custom = this.channel === 'custom';
                    if (!custom && (!valid(appId, 256) || !valid(appSecret, 1024))) return this.state('loginError');
                    const account = {appId:appId || 'local', appSecret, agent:args.agent, owner:'', seen:[], paused:false};
                    if (custom) {
                        try {
                            account.path = args.path.startsWith('file:') ? fileURLToPath(args.path) : args.path.trim();
                            account.digest = entryDigest(account.path);
                        } catch { return this.state('adapterError'); }
                    }
                    this.start(account);
                }
            }
        } catch { this.state('storage'); }
    }
    start(account) {
        this.stop();
        this.flow = new AbortController();
        const {signal} = this.flow;
        this.state('loading');
        const timeout = setTimeout(() => this.failed(signal), 45000);
        signal.addEventListener('abort', () => clearTimeout(timeout), {once:true});
        this.loader(this.channel, account).then(adapter => {
            signal.throwIfAborted();
            return adapter.connect({
                appId:account.appId, appSecret:account.appSecret, signal,
                receive:message => this.accept(message, signal),
                failed:() => this.failed(signal),
                connection:online => {
                    if (signal.aborted || !this.connection) return;
                    this.reconnecting = !online;
                    if (!online) this.state('retrying');
                    else if (!this.account.owner) this.pair();
                    else this.state(this.turn ? 'working' : 'online');
                }
            });
        }).then(connection => {
            clearTimeout(timeout);
            if (signal.aborted) return;
            if (typeof connection?.send !== 'function') throw new Error('Invalid transport');
            try { this.save(account); } catch { this.stop(); return this.state('storage'); }
            this.reconnecting = false;
            this.connection = connection;
            if (!account.owner) this.pair();
            else this.state('online');
        }).catch(() => this.failed(signal));
    }
    failed(signal) {
        if (signal.aborted) return;
        this.stop();
        this.state(this.channel === 'custom' ? 'adapterError' : 'loginError');
    }
    pair() {
        clearTimeout(this.expiry);
        this.code = randomBytes(5).toString('hex').toUpperCase();
        this.expiry = setTimeout(() => {
            this.code = '';
            if (this.phase === 'pairing') this.state('pairExpired');
        }, 300000);
        this.state('pairing');
    }
    accept(message, signal) {
        if (signal.aborted || !this.connection || !message || !valid(message.sender, 256) ||
            !valid(message.id, 512) || message.direct !== true) return;
        const {sender, id, text = '', files = []} = message;
        if (typeof text !== 'string' || !Array.isArray(files)) return;
        const key = hash(JSON.stringify([sender, id]));
        if (!this.account.owner) {
            if (!this.code || files.length || text.trim().toUpperCase() !== this.code) return;
            try { this.save({...this.account, owner:sender, seen:[key]}); }
            catch { this.stop(); return this.state('storage'); }
            clearTimeout(this.expiry);
            this.code = '';
            this.state('online');
            return;
        }
        if (this.account.owner !== sender) return;
        if (this.account.seen.includes(key)) return;
        const long = text.length > 2000 || [...text].length > 1000;
        if (this.queued >= 32 || long || files.length > 8 || (!text.trim() && !files.length)) {
            this.activity.issue = this.queued >= 32 ? 'queue' : long ? 'long' : files.length > 8 ? 'media' : 'unsupported';
            return this.state(this.phase);
        }
        try { this.save({...this.account, seen:[...this.account.seen.slice(-255), key]}); }
        catch { this.stop(); return this.state('storage'); }
        this.queued++;
        this.inbox = this.inbox.then(() => this.run({sender, id, text, files}, signal))
            .finally(() => { this.queued--; });
        return this.inbox;
    }
    async run(message, signal) {
        if (signal.aborted) return;
        const {sender, text, files} = message;
        const id = uuid(), folder = join(this.directory, 'incoming-' + id);
        const turn = this.turn = {id, sender, messageId:message.id, signal, sent:new Set(), tail:Promise.resolve()};
        this.activity = {received:Date.now(), sent:this.activity.sent};
        this.state('working');
        const title = titles[this.channel];
        let issue = 'agent';
        try {
            const args = {id, agent:this.account.agent, group:title + '私聊', text, sender:title + '用户',
                timestamp:new Date().toISOString(), binding:hash(JSON.stringify([this.channel, this.account.appId, sender])).slice(0,32)};
            if (files.length) {
                issue = 'media';
                args.attachments = await stage(files, folder, AbortSignal.any([signal, AbortSignal.timeout(65000)]));
                issue = 'agent';
            }
            signal.throwIfAborted();
            const deadline = Date.now() + 1800000;
            let result = await this.host('im.startDirect', args);
            while (['busy', 'running'].includes(result.state)) {
                if (Date.now() >= deadline) throw new Error('Timeout');
                await delay(result.state === 'busy' ? 2000 : 750, null, {signal});
                result = result.state === 'busy' ? await this.host('im.startDirect', args) : await this.host('im.status', {id});
            }
            if (result.state !== 'completed' || !turn.sent.size) throw new Error('No reply');
        } catch {
            if (!signal.aborted) {
                this.activity.issue ||= issue;
                this.host('im.cancel', {id}).catch(() => {});
            }
        } finally {
            if (files.length) await rm(folder, {recursive:true, force:true}).catch(() => {});
            if (this.turn === turn) {
                this.turn = null;
                this.state(this.reconnecting ? 'retrying' : 'online');
            }
        }
    }
    reply({id, deliveryId, text = '', workspace, paths = []}) {
        const turn = this.turn;
        if (!turn || turn.id !== id || !/^[a-f0-9]{32}$/.test(deliveryId)) return;
        const signal = AbortSignal.any([turn.signal, AbortSignal.timeout(60000)]);
        turn.tail = turn.tail.then(async () => {
            const before = turn.sent.size;
            let ok = false;
            try {
                const files = paths.length ? await readMedia(workspace, paths) : [];
                const parts = [...(text.trim() ? [{text:text.trim()}] : []), ...files.map(file => ({file}))];
                for (const part of parts) {
                    signal.throwIfAborted();
                    if (turn !== this.turn) return;
                    const key = part.file ? part.file.digest + ':' + part.file.name : hash(part.text);
                    if (turn.sent.has(key)) continue;
                    await this.connection.send({recipient:turn.sender, messageId:turn.messageId, ...part, signal});
                    if (turn !== this.turn) return;
                    turn.sent.add(key);
                    this.activity.sent = Date.now();
                }
                ok = !!parts.length;
            } catch { if (!turn.signal.aborted) this.activity.issue = 'send'; }
            if (turn !== this.turn) return;
            this.state('working');
            const error = ok ? '' : turn.sent.size > before ? 'partial' : 'send';
            await this.host('im.sent', {id, deliveryId, ok, error}).catch(() => {});
        });
        return turn.tail;
    }
}
