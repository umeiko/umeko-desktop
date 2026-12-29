// Feishu self-built apps. Use the official client for event frames and ACKs.
// Resource URLs are constructed locally, never taken from message content.
import sdk from '../vendor/transport.cjs';
import {randomUUID} from 'node:crypto';
import {download, json, tokens} from './transport.mjs';
import {imageFormat} from './media.mjs';

const api = 'https://open.feishu.cn/open-apis';
function incoming({sender, message}, auth) {
    if (sender?.sender_type !== 'user' || message?.chat_type !== 'p2p') return;
    const {message_id:id, message_type:type} = message;
    let body;
    try { body = JSON.parse(message.content); } catch { return; }
    if (!body || typeof body !== 'object') return;
    const files = [];
    function resource(key, kind, name) {
        if (typeof key !== 'string' || !key || [key, id].some(v => v === '.' || v === '..')) return;
        const url = api + '/im/v1/messages/' + encodeURIComponent(id) + '/resources/' +
            encodeURIComponent(key) + '?type=' + kind;
        files.push({name, download:async options => download(url, options, await auth())});
    }
    let text = '';
    if (type === 'text') text = body.text;
    else if (type === 'image') resource(body.image_key, 'image');
    else if (['file', 'media', 'audio'].includes(type)) resource(body.file_key, 'file', body.file_name);
    else if (type === 'post' && Array.isArray(body.content)) {
        const lines = [body.title || ''];
        for (const line of body.content) {
            if (!Array.isArray(line)) continue;
            lines.push(line.map(item => {
                if (item?.tag === 'img') resource(item.image_key, 'image');
                return item?.text || '';
            }).join(''));
        }
        text = lines.join('\n').trim();
    }
    return {id, sender:sender.sender_id?.open_id, text, files, direct:true};
}

export async function connect({appId, appSecret, signal, receive, connection, failed}, client = sdk) {
    signal.throwIfAborted();
    if (!/^cli_[0-9a-f]{16}$/i.test(appId)) throw new Error('Invalid App ID');
    const token = tokens(async () => {
        const result = await json(api + '/auth/v3/tenant_access_token/internal', signal,
            {app_id:appId, app_secret:appSecret});
        return {token:result.tenant_access_token, seconds:result.expire};
    });
    const auth = async () => 'Bearer ' + await token();
    const eventDispatcher = new client.EventDispatcher({}).register({
        'im.message.receive_v1': event => {
            if (!signal.aborted && event && (!event.app_id || event.app_id === appId)) {
                const message = incoming(event, auth);
                if (message) receive(message);
            }
            // Return immediately. The model turn can take longer than the ACK deadline.
            return {};
        }
    });
    await new Promise((resolve, reject) => {
        let ready = false;
        const ws = new client.WSClient({
            appId, appSecret,
            onReady() { ready = true; resolve(); },
            onError() { if (ready) failed(); else reject(new Error('Connection failed')); },
            onReconnecting() { connection(false); },
            onReconnected() { connection(true); }
        });
        signal.addEventListener('abort', () => {
            ws.close({force:true});
            reject(signal.reason);
        }, {once:true});
        ws.start({eventDispatcher}).catch(reject);
    });
    return {
        async send({recipient, text, file, signal}) {
            const post = async (path, body) => {
                const result = await json(api + '/im/v1/' + path, signal, body, await auth());
                return result.data;
            };
            let msg_type = 'text', content = {text};
            if (file) {
                const form = new FormData();
                const image = imageFormat(file.bytes);
                msg_type = image ? 'image' : 'file';
                if (image) form.set('image_type', 'message');
                else {
                    form.set('file_type', 'stream');
                    form.set('file_name', file.name);
                }
                form.set(msg_type, new Blob([file.bytes], image ? {type:'image/' + (image === 'jpg' ? 'jpeg' : image)} : {}), file.name);
                const key = msg_type + '_key';
                const result = await post(msg_type + 's', form);
                if (!result?.[key]) throw new Error('Upload failed');
                content = {[key]:result[key]};
            }
            const sent = await post('messages?receive_id_type=open_id', {
                receive_id:recipient, msg_type, content:JSON.stringify(content), uuid:randomUUID()
            });
            if (!sent?.message_id) throw new Error('Send failed');
        }
    };
}
