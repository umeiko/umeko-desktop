// IMBot adapter API v1. Copy this file to a private, writable directory.
// Local demo only. Treat access to this directory as access to your agent.
// Write the pairing code to mailbox/in.txt, then replace it with a message.
// Each save represents one DM. Read text replies in mailbox/out.jsonl.
import {mkdir, open, appendFile, writeFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {basename, join} from 'node:path';
import {fileURLToPath} from 'node:url';

export const apiVersion = 1;

export async function connect({signal, receive, failed}) {
    const dir = fileURLToPath(new URL('./mailbox/', import.meta.url));
    await mkdir(dir, {recursive:true, mode:0o700});
    signal.throwIfAborted();
    let last;
    async function poll() {
        try {
            const input = await open(join(dir, 'in.txt'), 'r');
            try {
                const stat = await input.stat({bigint:true});
                const id = stat.ino + '-' + stat.mtimeNs;
                if (id !== last && stat.isFile() && stat.size <= 4096) {
                    const text = await input.readFile({encoding:'utf8', signal});
                    receive({direct:true, sender:'local', id, text});
                    last = id;
                }
            } finally { await input.close(); }
        } catch (error) {
            if (error.code !== 'ENOENT' && !signal.aborted) return failed();
        }
        if (!signal.aborted) timer = setTimeout(poll, 500);
    }
    let timer = setTimeout(poll, 500);
    signal.addEventListener('abort', () => clearTimeout(timer), {once:true});
    return {
        async send({recipient, messageId, text, file, signal}) {
            if (recipient !== 'local') throw new Error('Unknown recipient');
            const row = {messageId, text};
            if (file) {
                row.name = randomUUID() + '-' + basename(file.name);
                await writeFile(join(dir, row.name), file.bytes, {signal, mode:0o600, flag:'wx'});
            }
            await appendFile(join(dir, 'out.jsonl'), JSON.stringify(row) + '\n', {signal, mode:0o600});
        }
    };
}
