// HTTP helpers for the two built-in WebSocket transports. Never copy remote
// response bodies into errors, Widget state or the conversation.
export async function json(url, signal, data, authorization) {
    const headers = {};
    if (authorization) headers.Authorization = authorization;
    const init = {headers, signal, redirect:'error'};
    if (data !== undefined) {
        init.method = 'POST';
        if (data instanceof FormData) init.body = data;
        else {
            headers['Content-Type'] = 'application/json';
            init.body = JSON.stringify(data);
        }
    }
    const res = await fetch(url, init);
    if (!res.ok) {
        await res.body?.cancel();
        throw new Error('Request failed');
    }
    const result = await res.json();
    if (!result || (result.code != null && Number(result.code) !== 0)) throw new Error('API error');
    return result;
}

export async function download(url, {limit, signal}, authorization) {
    const headers = authorization ? {Authorization:authorization} : {};
    const res = await fetch(url, {headers, signal, redirect:'error'});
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
    return Buffer.concat(chunks);
}

// One cache per bot, shared by gateway reconnects and media operations.
export function tokens(load) {
    let value, expiry = 0, pending;
    return async (refresh = false) => {
        if (!refresh && Date.now() < expiry) return value;
        pending ??= load().then(({token, seconds}) => {
            if (!token) throw new Error('Missing token');
            expiry = Date.now() + Math.max(0, Number(seconds) - 120) * 1000;
            return value = token;
        }).finally(() => { pending = null; });
        return pending;
    };
}
