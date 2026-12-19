import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { ensureChinese, normalizeText, scoreBook } from './util/chinese.js';
export class SearchEngine {
    config;
    registry;
    index;
    ctx;
    logger;
    constructor(config, registry, index, ctx, logger) {
        this.config = config;
        this.registry = registry;
        this.index = index;
        this.ctx = ctx;
        this.logger = logger;
    }
    async search(options) {
        const started = Date.now();
        await ensureChinese(this.config.extraTraditionalMap);
        const query = options.query.trim();
        const limit = Math.min(Math.max(options.limit ?? 10, 1), 50);
        const startedSources = [];
        const degraded = [];
        const candidates = [];
        const wantedSources = options.sources?.length
            ? options.sources
            : this.registry.enabled.map((s) => s.info.id);
        const allowed = new Set(wantedSources);
        if (this.config.searchMode !== 'live') {
            await this.index.load();
            candidates.push(...this.index.all().filter((book) => allowed.has(book.sourceId)));
            startedSources.push('local-index');
        }
        const statusFilter = parseStatus(options.status);
        const shouldGoLive = query.length > 0 && this.config.searchMode !== 'local'
            && (options.refresh === true || this.config.searchMode === 'live' ||
                rank(candidates, query, statusFilter, 1).length === 0);
        // Keep editions selectable even when a local Bili result has the same title.
        const encyclopedia = this.registry.enabled.find(s => s.info.id === 'lnovel');
        const extra = query && encyclopedia && allowed.has('lnovel') && this.config.searchMode !== 'local'
            ? encyclopedia.search(query, this.ctx).catch(() => { degraded.push('lnovel'); return []; }) : null;
        if (shouldGoLive) {
            const live = this.registry.enabled.filter((s) => allowed.has(s.info.id) && s.info.live && s.info.id !== 'lnovel');
            const outcomes = await Promise.allSettled(live.map(async (adapter) => {
                startedSources.push(adapter.info.id);
                const books = await adapter.search(query, this.ctx);
                if (books.length === 0 && adapter.info.live)
                    degraded.push(adapter.info.id);
                return books;
            }));
            for (const outcome of outcomes) {
                if (outcome.status === 'fulfilled')
                    candidates.push(...outcome.value);
                else
                    this.logger.warn('search', 'source_rejected', { error: String(outcome.reason) });
            }
            // Offline sources are still queried so egress-free setups work.
            for (const adapter of this.registry.enabled.filter((s) => allowed.has(s.info.id) && !s.info.live)) {
                startedSources.push(adapter.info.id);
                candidates.push(...await adapter.search(query, this.ctx));
            }
            await this.index.upsertMany(candidates.filter((book) => book.sourceId !== 'local-index'));
        }
        // Keep the shared catalogue out of LocalIndex.upsertMany. Existing records
        // (including hand-edited metadata) retain ownership of their source IDs.
        if (query && !this.config.offlineOnly && allowed.has('bilinovel') &&
            this.registry.enabled.some(adapter => adapter.info.id === 'bilinovel')) {
            const books = await sharedBili(this.config.dataDir, query, this.logger);
            if (books !== null) {
                startedSources.push('bilinovel-index');
                const seen = new Set(candidates.map(book => book.id));
                candidates.push(...books.filter(book => !seen.has(book.id)));
                const failed = degraded.indexOf('bilinovel');
                if (failed >= 0 && !process.env.LN_BILINOVEL_SEARCH_URL)
                    degraded.splice(failed, 1);
            }
        }
        if (extra) {
            startedSources.push('lnovel');
            const existing = new Set(candidates.map(b => b.id));
            candidates.push(...(await extra).filter(b => !existing.has(b.id)));
        }
        const scored = rank(candidates, query, statusFilter, limit);
        return {
            query,
            total: scored.length,
            results: scored,
            sourcesQueried: [...new Set(startedSources)],
            degradedSources: [...new Set(degraded)],
            sources: this.registry.describe(),
            tookMs: Date.now() - started,
        };
    }
}
function parseStatus(raw) {
    if (!raw)
        return undefined;
    if (raw === 'ongoing' || raw === 'completed' || raw === 'unknown')
        return raw;
    if (/连载|連載/.test(raw))
        return 'ongoing';
    if (/完结|完結/.test(raw))
        return 'completed';
    return undefined;
}
/** Score, dedupe across sources and keep an `alsoAvailableOn` union. */
export function rank(books, query, status, limit) {
    const groups = new Map();
    const needle = normalizeText(query);
    for (const book of books) {
        if (status && book.status !== status)
            continue;
        let { score, matchedBy } = scoreBook(query, {
            title: book.title,
            aliases: book.aliases,
            author: book.author,
            tags: book.tags,
            description: book.description,
        });
        // A long subtitle can push even a literal Bili match below the fuzzy cutoff.
        // Boost a matching title segment, without inventing an alias or merging editions.
        if (book.sourceId === 'bilinovel' && needle) {
            const title = normalizeText(book.title);
            if (title.includes(needle)) {
                if (!matchedBy.includes('title'))
                    matchedBy.push('title');
                score = Math.max(score, 20);
                const parts = book.title.match(/^(.+?)(?:\s*[～~〜]\s*|\s+(?=[A-Za-z]))(.+)$/u);
                if (parts && needle.length >= 2 && normalizeText(parts[1]) === needle &&
                    !/^(?:蛇足篇|外传|番外|短篇|剧场版|进击篇|fanbook|artbook|ss\d*$|ex$|if$)/u.test(normalizeText(parts[2]))) {
                    score = Math.max(score, 90);
                }
            }
            else if (normalizeText(book.author).includes(needle)) {
                if (!matchedBy.includes('author'))
                    matchedBy.push('author');
                score = Math.max(score, 20);
            }
        }
        if (query && score < 20)
            continue;
        const key = book.sourceId === 'lnovel' ? book.id : `${normalizeText(book.title)}|${normalizeText(book.author)}`;
        const hit = { ...book, score: query ? score : 100, matchedBy, alsoAvailableOn: [] };
        const existing = groups.get(key);
        if (!existing) {
            groups.set(key, hit);
            continue;
        }
        existing.alsoAvailableOn.push(`${book.sourceId}:${book.bookId}`);
        // Prefer the richer record, then the higher score, then public access.
        const richer = recordQuality(hit) > recordQuality(existing);
        if (richer || (recordQuality(hit) === recordQuality(existing) && hit.score > existing.score)) {
            hit.alsoAvailableOn = [...new Set([...existing.alsoAvailableOn, `${existing.sourceId}:${existing.bookId}`])];
            groups.set(key, hit);
        }
    }
    return [...groups.values()]
        .map((hit) => ({ ...hit, alsoAvailableOn: hit.alsoAvailableOn.filter((id) => id !== `${hit.sourceId}:${hit.bookId}`) }))
        .sort((a, b) => b.score - a.score || a.title.localeCompare(b.title, 'zh-Hans-CN') || Number(a.sourceId === 'lnovel') - Number(b.sourceId === 'lnovel'))
        .slice(0, limit);
}
function recordQuality(book) {
    let score = 0;
    if (book.coverUrl)
        score += 2;
    if (book.description)
        score += 2;
    if (book.aliases.length > 0)
        score += 1;
    if (book.status !== 'unknown')
        score += 1;
    if (book.access === 'public')
        score += 1;
    return score;
}
/** Look up a book by id or detail URL; throws a typed error for tool callers. */
export function resolveBook(index, registry, input) {
    const raw = (input.bookId ?? input.url ?? '').trim();
    if (!raw)
        throw new Error('EMPTY_BOOK_REFERENCE: provide bookId or url');
    const indexed = index.find(raw);
    if (indexed) {
        return { book: indexed, adapter: registry.requireEnabled(indexed.sourceId) };
    }
    if (/^https?:\/\//.test(raw)) {
        const adapter = registry.byDetailUrl(raw);
        if (!adapter)
            throw new Error(`UNSUPPORTED_URL: ${raw}`);
        const bookId = adapter.bookIdFromUrl(raw);
        if (!bookId)
            throw new Error(`UNSUPPORTED_URL: ${raw}`);
        return {
            adapter: registry.requireEnabled(adapter.info.id),
            book: emptyBook(adapter, bookId, adapter.detailUrl(bookId)),
        };
    }
    const [sourceId, ...rest] = raw.split(':');
    const bookId = rest.join(':');
    if (sourceId && bookId) {
        const adapter = registry.requireEnabled(sourceId);
        return { adapter, book: emptyBook(adapter, bookId, adapter.detailUrl(bookId)) };
    }
    throw new Error(`BOOK_NOT_FOUND: ${raw}`);
}
function emptyBook(adapter, bookId, url) {
    return {
        id: `${adapter.info.id}:${bookId}`,
        sourceId: adapter.info.id,
        source: adapter.info.name,
        sourceUrl: url,
        bookId,
        title: `Book ${bookId}`,
        aliases: [],
        author: '未知',
        coverUrl: null,
        description: null,
        tags: [],
        publisher: null,
        statusText: '未知',
        status: 'unknown',
        lastUpdated: null,
        volumeCount: null,
        access: adapter.info.access,
        indexedAt: new Date().toISOString(),
    };
}
async function sharedBili(dataDir, query, logger) {
    const file = path.join(dataDir, 'public-books-v1', 'books-v1.json');
    const needle = normalizeText(query);
    if (!needle)
        return null;
    try {
        if ((await stat(file)).size > 16 * 1024 * 1024)
            throw Error('oversized catalogue');
        const data = JSON.parse(await readFile(file, 'utf8'));
        if (data?.version !== 1 || !data.books || typeof data.books !== 'object')
            return null;
        const result = [];
        let valid = false;
        for (const [id, row] of Object.entries(data.books)) {
            if (!/^[1-9]\d{0,14}$/.test(id) || row?.book_id !== id ||
                typeof row.title !== 'string' || !row.title.trim() || row.title.length > 200 ||
                !Number.isSafeInteger(row.seen) || row.seen > Date.now() / 1000 + 600 ||
                row.seen < Date.now() / 1000 - 90 * 86400)
                continue;
            valid = true;
            const author = typeof row.author === 'string' ? row.author.slice(0, 100) : '';
            if (!normalizeText(row.title).includes(needle) && !normalizeText(author).includes(needle))
                continue;
            const cover = typeof row.cover_url === 'string' && row.cover_url.startsWith('https://www.bilinovel.net/files/article/image/')
                ? row.cover_url : null;
            result.push({
                id: 'bilinovel:' + id, sourceId: 'bilinovel', source: '哔哩轻小说',
                sourceUrl: 'https://www.bilinovel.net/novel/' + id + '.html', bookId: id, title: row.title,
                aliases: [], author, coverUrl: cover, description: null, tags: [], publisher: null,
                statusText: '未知', status: 'unknown', lastUpdated: null, volumeCount: null,
                access: 'public', indexedAt: new Date(row.seen * 1000).toISOString(),
            });
        }
        return valid ? result : null;
    }
    catch (error) {
        if (error.code !== 'ENOENT')
            logger.warn('search', 'bili_index_unavailable', {});
        return null;
    }
}
//# sourceMappingURL=search.js.map