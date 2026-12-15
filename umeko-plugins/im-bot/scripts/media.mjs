// Only the transport handles CDN credentials and bytes. The host receives
// metadata for a private, per-turn directory, never a network URL or AES key.
import {createHash, randomBytes} from 'node:crypto';
import {constants} from 'node:fs';
import {mkdir, open, realpath, writeFile} from 'node:fs/promises';
import {basename, isAbsolute, join, relative, sep} from 'node:path';
import {MessageItemType as Type, UploadMediaType} from '../vendor/tencent/api/types.js';
import {aesEcbPaddedSize, encryptAesEcb, decryptAesEcb} from '../vendor/tencent/cdn/aes-ecb.js';
import {buildCdnDownloadUrl, buildCdnUploadUrl} from '../vendor/tencent/cdn/cdn-url.js';

const CDN = 'https://novac2c.cdn.weixin.qq.com/c2c';
const MAX_BYTES = 32 * 1024 * 1024;
const mediaFields = new Map([[Type.IMAGE, 'image_item'], [Type.FILE, 'file_item'],
    [Type.VIDEO, 'video_item'], [Type.VOICE, 'voice_item']]);
export const isMedia = item => mediaFields.has(item?.type);

function cdnUrl(value) {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || url.port ||
        !url.hostname.endsWith('.weixin.qq.com')) throw new Error('Invalid CDN host');
    return url;
}

export function imageFormat(buf) {
    if (buf.subarray(0, 8).toString('hex') === '89504e470d0a1a0a') return 'png';
    if (buf.subarray(0, 3).toString('hex') === 'ffd8ff') return 'jpg';
    if (/^GIF8[79]a$/.test(buf.toString('ascii', 0, 6))) return 'gif';
    if (buf.toString('ascii', 0, 4) === 'RIFF' && buf.toString('ascii', 8, 12) === 'WEBP') return 'webp';
    return '';
}

function keyFor(item) {
    if (item.aeskey && /^[a-f0-9]{32}$/i.test(item.aeskey)) return Buffer.from(item.aeskey, 'hex');
    const raw = Buffer.from(item.media.aes_key, 'base64');
    if (raw.length === 16) return raw;
    if (raw.length === 32 && /^[a-f0-9]{32}$/i.test(raw.toString())) return Buffer.from(raw.toString(), 'hex');
    throw new Error('Invalid media key');
}

async function download(item, allowPlain, remaining, signal) {
    const {full_url, encrypt_query_param, aes_key} = item.media;
    if (!full_url && !encrypt_query_param) throw new Error('Missing CDN reference');
    const key = allowPlain && !item.aeskey && !aes_key && !item.media.encrypt_type ? null : keyFor(item);
    const url = cdnUrl(full_url || buildCdnDownloadUrl(encrypt_query_param, CDN));
    const res = await fetch(url, {signal, redirect:'error'});
    const limit = key ? aesEcbPaddedSize(remaining) : remaining;
    if (!res.ok || !res.body || Number(res.headers.get('content-length')) > limit) {
        await res.body?.cancel();
        throw new Error('Download failed');
    }
    const chunks = [];
    let size = 0;
    for await (const chunk of res.body) {
        size += chunk.length;
        if (size > limit) throw new Error('Media too large');
        chunks.push(chunk);
    }
    const data = Buffer.concat(chunks);
    const bytes = key ? decryptAesEcb(data, key) : data;
    if (!bytes.length || bytes.length > remaining) throw new Error('Invalid media size');
    return bytes;
}

export function fileName(value) {
    const name = String(value || '').split(/[\\/]/).pop()
        .replace(/[<>:"|?*\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]/g, '_')
        .replace(/^[. ]+|[. ]+$/g, '');
    if (!name || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name)) return 'attachment.bin';
    return Buffer.byteLength(name) <= 200 ? name : Array.from(name).slice(-50).join('');
}

export async function receiveMedia(items, folder, signal) {
    if (items.length > 8) throw new Error('Too many attachments');
    await mkdir(folder, {mode:0o700});
    const attachments = [], names = new Set();
    let remaining = MAX_BYTES;
    for (const part of items) {
        const item = part[mediaFields.get(part.type)];
        const bytes = await download(item, part.type === Type.IMAGE, remaining, signal);
        remaining -= bytes.length;
        const img = imageFormat(bytes);
        const voice = ({1:'pcm', 5:'amr', 6:'silk', 7:'mp3', 8:'ogg'})[item.encode_type] || 'bin';
        let name = part.type === Type.FILE ? fileName(item.file_name)
            : part.type === Type.VIDEO ? 'video.mp4'
            : part.type === Type.VOICE ? 'voice.' + voice : 'image.' + (img || 'bin');
        while (names.has(name.toLowerCase())) name = 'copy-' + name;
        names.add(name.toLowerCase());
        await writeFile(join(folder, name), bytes, {mode:0o600, flag:'wx', signal});
        attachments.push({name, kind:img ? 'image' : 'file', format:img});
    }
    return attachments;
}

// Recheck scope and size when opening the file. A path validated by the host
// may have been replaced while earlier messages were being sent.
export async function readMedia(workspace, paths) {
    const root = await realpath(workspace);
    const files = [];
    let remaining = MAX_BYTES;
    for (const path of paths) {
        const resolved = await realpath(path);
        const local = relative(root, resolved);
        if (resolved.normalize('NFC') !== path.normalize('NFC') || isAbsolute(local) || local.split(sep)[0] === '..')
            throw new Error('Invalid attachment path');
        const handle = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
        try {
            const info = await handle.stat();
            if (!info.isFile() || info.nlink !== 1 || info.size < 1 || info.size > remaining)
                throw new Error('Invalid attachment');
            const bytes = Buffer.alloc(info.size);
            let offset = 0;
            while (offset < bytes.length) {
                const {bytesRead} = await handle.read(bytes, offset, bytes.length - offset, offset);
                if (!bytesRead) throw new Error('Attachment changed');
                offset += bytesRead;
            }
            remaining -= bytes.length;
            const name = basename(path);
            const mediaType = imageFormat(bytes) ? UploadMediaType.IMAGE
                : /\.mp4$/i.test(name) && bytes.toString('ascii', 4, 8) === 'ftyp'
                    ? UploadMediaType.VIDEO : UploadMediaType.FILE;
            files.push({name, bytes, mediaType, digest:createHash('sha256').update(bytes).digest('hex')});
        } finally {
            await handle.close();
        }
    }
    return files;
}

export async function uploadMedia(api, auth, to, {name, bytes, mediaType}, signal) {
    const key = randomBytes(16), filekey = randomBytes(16).toString('hex');
    const aeskey = key.toString('hex'), filesize = aesEcbPaddedSize(bytes.length);
    const ticket = await api.getUploadUrl({...auth, filekey, media_type:mediaType, to_user_id:to,
        rawsize:bytes.length, rawfilemd5:createHash('md5').update(bytes).digest('hex'),
        filesize, no_need_thumb:true, aeskey});
    signal.throwIfAborted();
    if (ticket.ret || ticket.errcode || (!ticket.upload_full_url && !ticket.upload_param))
        throw new Error('Upload not authorized');
    const url = cdnUrl(ticket.upload_full_url || buildCdnUploadUrl({
        cdnBaseUrl:CDN, uploadParam:ticket.upload_param, filekey}));
    const res = await fetch(url, {method:'POST', headers:{'Content-Type':'application/octet-stream'},
        body:encryptAesEcb(bytes, key), signal, redirect:'error'});
    const param = res.headers.get('x-encrypted-param');
    await res.body?.cancel();
    if (res.status !== 200 || !param) throw new Error('Upload failed');
    const media = {encrypt_query_param:param, aes_key:Buffer.from(aeskey).toString('base64'), encrypt_type:1};
    if (mediaType === UploadMediaType.IMAGE) return {type:Type.IMAGE, image_item:{media, mid_size:filesize}};
    if (mediaType === UploadMediaType.VIDEO) return {type:Type.VIDEO, video_item:{media, video_size:filesize}};
    return {type:Type.FILE, file_item:{media, file_name:name, len:String(bytes.length)}};
}
