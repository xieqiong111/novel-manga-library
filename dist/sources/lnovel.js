import { createHash, randomUUID } from 'node:crypto';
import { createWriteStream, lstatSync } from 'node:fs';
import { mkdir, rm, statfs } from 'node:fs/promises';
import { request } from 'node:http';
import path from 'node:path';
import { pipeline } from 'node:stream/promises';
import { verifyEpub } from '../core/integrity.js';
const pattern = /^https:\/\/lnovel\.org\/books-([1-9]\d{0,14})$/;
const socketPath = (root) => path.join(root, 'public-books-v1', 'lnovel.sock');
export function hasLnovel(root) {
    try {
        const sock = lstatSync(socketPath(root));
        return sock.isSocket() && sock.uid === process.getuid?.() && !(sock.mode & 0o077);
    }
    catch {
        return false;
    }
}
async function call(root, action, data, signal) {
    if (!hasLnovel(root))
        throw Error('轻小说百科 Worker 未就绪');
    const body = JSON.stringify(data);
    const res = await new Promise((resolve, reject) => {
        const req = request({ socketPath: socketPath(root), path: '/' + action, method: 'POST', signal,
            agent: false, headers: { 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) } }, resolve);
        req.on('error', reject);
        req.end(body);
    });
    const size = Number(res.headers['content-length']);
    const binary = action === 'epub' && res.statusCode === 200;
    if (!Number.isSafeInteger(size) || size < 1 || size > (binary ? 128 : 8) * 1024 * 1024 ||
        res.headers['content-type'] !== (binary ? 'application/epub+zip' : 'application/json')) {
        res.destroy();
        throw Error('百科响应格式或大小异常');
    }
    if (binary)
        return res;
    const chunks = [];
    for await (const chunk of res)
        chunks.push(chunk);
    const value = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    if (res.statusCode !== 200)
        throw Error(String(value.error || '百科请求失败'));
    return value;
}
export const encyclopedia = {
    info: { id: 'lnovel', name: '轻小说百科', baseUrl: 'https://lnovel.org', live: true,
        access: 'public', note: '简中译本，支持书名前缀搜索及公开卷 EPUB。' },
    hosts: ['lnovel.org'],
    supportsDetailUrl: url => pattern.test(url),
    bookIdFromUrl: url => pattern.exec(url)?.[1] ?? null,
    detailUrl(id) {
        if (!/^[1-9]\d{0,14}$/.test(id))
            throw Error('无效百科书号');
        return 'https://lnovel.org/books-' + id;
    },
    async search(query, ctx) {
        if (ctx.config.offlineOnly)
            return [];
        const rows = await call(ctx.config.dataDir, 'search', { query }, AbortSignal.timeout(18000));
        return rows.map((row) => ({
            id: 'lnovel:' + row.id, sourceId: 'lnovel', source: this.info.name,
            bookId: row.id, title: row.title, sourceUrl: this.detailUrl(row.id),
            author: row.author === '-' ? '' : row.author, aliases: [], coverUrl: null, description: null,
            tags: [], publisher: null, statusText: '未知', status: 'unknown', lastUpdated: null,
            volumeCount: null, access: 'public', indexedAt: new Date().toISOString(),
        }));
    },
};
export async function runEncyclopedia(root, req, timeoutMs) {
    const book = encyclopedia.bookIdFromUrl(req.url);
    if (!book || !req.allowedSources.includes('lnovel'))
        throw Error('百科书号无效或书源未启用');
    const timeout = AbortSignal.timeout(timeoutMs);
    const signal = req.signal ? AbortSignal.any([timeout, req.signal]) : timeout;
    const data = await call(root, 'catalog', { book }, signal);
    if (data.novel?.id !== book || !data.volumes?.length)
        throw Error('百科目录缺失或书号不符');
    if (req.command !== 'pack')
        return { data, events: [] };
    const output = req.outputDir;
    if (!output || !path.isAbsolute(output))
        throw Error('缺少临时目录');
    const selector = req.volumes || 'all';
    const all = data.volumes;
    const selected = selector === 'all' ? all : selector.split(',').map(s => {
        const hits = all.filter(v => String(v.index) === s || v.name === s);
        if (hits.length !== 1)
            throw Error('百科分卷不存在或卷名有歧义');
        return hits[0];
    }).sort((a, b) => a.index - b.index);
    if (selected.length > 50 || new Set(selected).size !== selected.length)
        throw Error('分卷重复或超过上限');
    await mkdir(output, { recursive: true });
    const artifacts = [];
    try {
        for (const group of (req.combine ? [selected] : selected.map(v => [v]))) {
            const volumes = group.map(v => String(v.index));
            const name = group[0].name;
            const { bavail, bsize } = await statfs(output);
            if (bavail * bsize < 256 * 1024 * 1024)
                throw Error('Studio 临时空间不足');
            req.onProgress?.({ type: 'progress', phase: 'volume_start', volume: name });
            const res = await call(root, 'epub', { book, volumes, revision: data.revision, addTitle: req.addChapterTitle }, signal);
            const file = path.join(output, randomUUID() + '.epub');
            try {
                await pipeline(res, createWriteStream(file, { flags: 'wx', mode: 0o600 }), { signal });
                const checked = await verifyEpub(file);
                if (!checked.ok || checked.sha256 !== res.headers['x-sha256'])
                    throw Error('百科 EPUB 校验失败');
                const suffix = group.length > 1 ? ' 合卷-' + createHash('sha256').update(volumes.join(',')).digest('hex').slice(0, 10) : '';
                const volumeNames = group.map((v, i) => '百科 ' + book + ' V' + v.index + ' ' + v.name + (i === 0 ? suffix : ''));
                artifacts.push({ path: file, volumeNames, chapters: group.reduce((n, v) => n + v.chapterCount, 0), bytes: checked.bytes });
            }
            catch (e) {
                await rm(file, { force: true });
                throw e;
            }
            req.onProgress?.({ type: 'progress', phase: 'volume_done', volume: name });
        }
        return { data: { artifacts, novel: data.novel }, events: [] };
    }
    catch (e) {
        for (const a of artifacts)
            await rm(a.path, { force: true });
        throw e;
    }
}
//# sourceMappingURL=lnovel.js.map