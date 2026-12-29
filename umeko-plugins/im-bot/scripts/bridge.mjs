// Private JSONL pipe to the application Widget, never a network listener.
import {createInterface} from 'node:readline';
import {DirectBot} from './direct.mjs';
import {Weixin} from './weixin.mjs';

// The upstream timers stop at response headers. Bound the body read as
// well. Only the explicit QR-region switch may select another origin.
const fetch = globalThis.fetch;
globalThis.fetch = (url, options = {}) => {
    const deadline = AbortSignal.timeout(65000);
    const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline;
    return fetch(url, {...options, signal, redirect: 'error'});
};

const write = data => process.stdout.write(JSON.stringify(data) + '\n');
const pending = new Map();
let serial = 0;
function host(operation, args) {
    return new Promise((resolve, reject) => {
        const key = ++serial;
        const timer = setTimeout(() => { pending.delete(key); reject(new Error('Host timeout')); }, 15000);
        pending.set(key, result => {
            clearTimeout(timer);
            pending.delete(key);
            if (result) resolve(result);
            else reject(new Error('Host unavailable'));
        });
        write({key, operation, args});
    });
}

const channel = process.argv[2] || 'weixin';
const publish = state => write({state});
const bot = channel === 'weixin' ? new Weixin(process.cwd(), publish, host)
    : new DirectBot(process.cwd(), channel, publish, host);
// stdout belongs to the private JSONL pipe. Discard third-party console
// output rather than forwarding logs (including credentials) to the host.
if (channel !== 'weixin') {
    for (const method of ['log', 'info', 'warn', 'error', 'debug']) console[method] = () => {};
}
const input = createInterface({input: process.stdin});
input.on('line', line => {
    const frame = JSON.parse(line);
    if (frame.key) pending.get(frame.key)?.(frame.result);
    else bot.command(frame.method, frame.args);
});
input.on('close', () => process.exit(0));
bot.restore();
