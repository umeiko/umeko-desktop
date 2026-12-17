// QQ Bot Open Platform gateway. Only C2C events are eligible for pairing.
// Never fall back to a proactive message when QQ rejects a passive reply.
import sdk from '../vendor/transport.cjs';
import {download, json, tokens} from './transport.mjs';
import {UploadMediaType} from '../vendor/tencent/api/types.js';

const api = 'https://api.sgroup.qq.com';
const cdns = ['.qpic.cn', '.qq.com', '.weiyun.com', '.qq.com.cn', '.ugcimg.cn',
    '.myqcloud.com', '.tencentcos.cn', '.tencentcos.com'];

function attachment(item) {
    return {name:item?.filename, download(options) {
        const url = new URL(item.url.startsWith('//') ? 'https:' + item.url : item.url);
        if (url.protocol !== 'https:' || url.username || url.password || url.port ||
            !cdns.some(domain => url.hostname.endsWith(domain))) throw new Error('Invalid CDN');
        return download(url, options);
    }};
}

export async function connect({appId, appSecret, signal, receive, connection, failed}, client = sdk) {
    signal.throwIfAborted();
    const token = tokens(async () => {
        const result = await json('https://bots.qq.com/app/getAppAccessToken', signal,
            {appId, clientSecret:appSecret});
        return {token:result.access_token, seconds:result.expires_in};
    });
    let session, seq = null, attempt = 0, socket, retry, ready = false;
    await new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => {
            clearTimeout(retry);
            socket?.terminate();
            reject(signal.reason);
        }, {once:true});

        function reconnect(code) {
            if (signal.aborted) return;
            if (!ready || [4914, 4915].includes(code)) {
                if (ready) failed();
                else reject(new Error('Gateway refused connection'));
                return;
            }
            if ([4006, 4007, 4009].includes(code) || code >= 4900) {
                session = null;
                seq = null;
            }
            connection(false);
            const wait = code === 4008 ? 60000 : Math.min(60000, 1000 * 2 ** attempt++);
            retry = setTimeout(() => open(code === 4004), wait);
        }
        async function open(refresh) {
            try {
                const auth = 'QQBot ' + await token(refresh);
                const gateway = await json(api + '/gateway', signal, undefined, auth);
                const url = new URL(gateway.url);
                if (url.protocol !== 'wss:' || !url.hostname.endsWith('.qq.com') || url.username || url.password)
                    throw new Error('Invalid gateway');
                signal.throwIfAborted();
                const ws = socket = new client.WebSocket(url.href, {handshakeTimeout:15000, maxPayload:4*1024*1024});
                let heartbeat, ack = true;
                const timeout = setTimeout(() => ws.terminate(), 30000);
                ws.on('close', code => {
                    clearInterval(heartbeat);
                    clearTimeout(timeout);
                    socket = null;
                    reconnect(code);
                });
                ws.on('error', () => ws.terminate());
                ws.on('message', data => {
                    if (signal.aborted || socket !== ws) return;
                    try {
                        const {op, d, t, s} = JSON.parse(data.toString());
                        if (op === 10) {
                            const interval = d.heartbeat_interval;
                            if (!Number.isFinite(interval) || interval < 1000) return ws.terminate();
                            const frame = session && seq != null
                                ? {op:6, d:{token:auth, session_id:session, seq}}
                                : {op:2, d:{token:auth, intents:1 << 25, shard:[0,1]}};
                            ws.send(JSON.stringify(frame));
                            clearInterval(heartbeat);
                            heartbeat = setInterval(() => {
                                if (!ack) return ws.terminate();
                                ack = false;
                                ws.send(JSON.stringify({op:1, d:seq}));
                            }, interval);
                        } else if (op === 11) ack = true;
                        else if (op === 7 || op === 9) {
                            if (op === 9 && !d) { session = null; seq = null; }
                            ws.terminate();
                        } else if (op === 0) {
                            if (s != null) seq = s;
                            if (t === 'READY' || t === 'RESUMED') {
                                clearTimeout(timeout);
                                if (t === 'READY') session = d.session_id;
                                attempt = 0;
                                if (ready) connection(true);
                                else { ready = true; resolve(); }
                            } else if (ready && t === 'C2C_MESSAGE_CREATE' && !d.author?.bot &&
                                       !d.group_openid && !d.guild_id && !d.channel_id) {
                                receive({id:d.id, sender:d.author?.user_openid, direct:true, text:d.content ?? '',
                                    files:(d.attachments || []).map(attachment)});
                            }
                        }
                    } catch { /* Ignore malformed frames. */ }
                });
            } catch { reconnect(); }
        }
        open();
    });

    // A transport handles one direct turn at a time. Keep msg_seq increasing
    // across progress updates, text and files for the same incoming msg_id.
    let last, index;
    return {
        async send({recipient, messageId, text, file, signal}) {
            if (!messageId || !/^[a-zA-Z0-9_-]+$/.test(recipient)) throw new Error('Invalid target');
            const auth = 'QQBot ' + await token();
            const base = api + '/v2/users/' + recipient;
            if (last !== messageId) { last = messageId; index = 0; }
            const body = {msg_id:messageId, msg_seq:++index};
            if (file) {
                if (file.bytes.length > 20 * 1024 * 1024) throw new Error('Upload too large');
                const file_type = file.mediaType === UploadMediaType.IMAGE ? 1 : file.mediaType === UploadMediaType.VIDEO ? 2 : 4;
                const upload = {file_type, srv_send_msg:false, file_data:file.bytes.toString('base64')};
                if (file_type === 4) upload.file_name = file.name;
                const result = await json(base + '/files', signal, upload, auth);
                if (!result.file_info) throw new Error('Upload failed');
                body.msg_type = 7;
                body.media = {file_info:result.file_info};
            } else {
                body.msg_type = 0;
                body.content = text;
            }
            const sent = await json(base + '/messages', signal, body, auth);
            if (!sent.id) throw new Error('Send failed');
        }
    };
}
