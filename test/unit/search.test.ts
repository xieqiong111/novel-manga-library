import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { rank, resolveBook, SearchEngine } from '../../src/search.js'
import { ensureChinese } from '../../src/util/chinese.js'
import { LocalIndex } from '../../src/sources/local-index.js'
import { SourceRegistry } from '../../src/sources/registry.js'
import { Config, resolveConfig } from '../../src/config.js'
import { createLogger } from '../../src/util/logger.js'
import type { BookRecord } from '../../src/types.js'
import type { SourceContext } from '../../src/sources/types.js'
import path from 'node:path'

beforeAll(async () => { await ensureChinese() })

const base: Omit<BookRecord, 'id' | 'title' | 'sourceId' | 'bookId' | 'sourceUrl'> = {
  source: '测试源', aliases: [], author: '测试作者', coverUrl: null, description: null,
  tags: [], publisher: null, statusText: '连载中', status: 'ongoing', lastUpdated: null,
  volumeCount: null, access: 'public', indexedAt: '2026-01-01T00:00:00.000Z',
}

function book(partial: Partial<BookRecord> = {}): BookRecord {
  return {
    ...base,
    id: 'fixture:one', sourceId: 'fixture', bookId: 'one',
    sourceUrl: 'fixture://novel/one.html', title: '星海旅途',
    ...partial,
  }
}

function testRegistry(offlineOnly = true) {
  const config = resolveConfig(Config({ offlineOnly }), '/pkg', '/home/test')
  return new SourceRegistry(config, createLogger('/tmp/ln-test-logs'))
}

describe('rank(): multi-source normalisation and dedupe (requirement #4)', () => {
  it('returns uniform structured fields and a relevance score', () => {
    const [hit] = rank([book()], '星海旅途', undefined, 10)
    expect(hit).toMatchObject({
      id: 'fixture:one', title: '星海旅途', author: '测试作者', source: '测试源',
      sourceUrl: 'fixture://novel/one.html', statusText: '连载中', status: 'ongoing',
    })
    expect(hit!.score).toBe(100)
    expect(hit!.matchedBy).toContain('title')
    expect(hit!.alsoAvailableOn).toEqual([])
  })

  it('deduplicates the same book across sources, keeping the richer record', () => {
    const lean = book({ sourceId: 'a', id: 'a:1', bookId: '1', coverUrl: null, description: null })
    const rich = book({ sourceId: 'b', id: 'b:9', bookId: '9', coverUrl: 'https://x/c.jpg', description: '简介' })
    const hits = rank([lean, rich], '星海旅途', undefined, 10)
    expect(hits).toHaveLength(1)
    expect(hits[0]!.coverUrl).toBe('https://x/c.jpg')
    expect(hits[0]!.alsoAvailableOn).toContain('a:1')
  })

  it('filters by update status', () => {
    expect(rank([book({ status: 'ongoing' })], '', 'completed', 10)).toHaveLength(0)
    expect(rank([book({ status: 'ongoing' })], '', 'ongoing', 10)).toHaveLength(1)
  })

  it('drops low-relevance hits and respects limit', () => {
    const many = Array.from({ length: 5 }, (_, i) => book({ id: `fixture:${i}`, bookId: `${i}`, title: `星海旅途 第${i}部` }))
    expect(rank(many, '完全不相关的关键词', undefined, 50)).toHaveLength(0)
    expect(rank(many, '星海旅途', undefined, 2)).toHaveLength(2)
  })
})

describe('resolveBook()', () => {
  it('resolves bookId, sourceUrl and sourceId:bookId pairs', async () => {
    const index = new LocalIndex(path.join('/tmp/ln-test-index', 'books.json'), createLogger('/tmp/ln-test-logs'))
    await index.upsert(book())
    const registry = testRegistry()
    expect(resolveBook(index, registry, { bookId: 'fixture:one' }).book.title).toBe('星海旅途')
    expect(resolveBook(index, registry, { url: 'fixture://novel/one.html' }).book.title).toBe('星海旅途')
    const byPair = resolveBook(index, registry, { bookId: 'fixture:another' })
    expect(byPair.adapter.info.id).toBe('fixture')
    expect(byPair.book.bookId).toBe('another')
  })

  it('rejects empty and unsupported references', async () => {
    const index = new LocalIndex('/tmp/ln-test-index/books2.json', createLogger('/tmp/ln-test-logs'))
    const registry = testRegistry()
    expect(() => resolveBook(index, registry, {})).toThrow(/EMPTY_BOOK_REFERENCE/)
    expect(() => resolveBook(index, registry, { url: 'https://unrelated.example.com/x' })).toThrow(/UNSUPPORTED_URL/)
  })

  it('refuses a disabled source', async () => {
    const index = new LocalIndex('/tmp/ln-test-index/books3.json', createLogger('/tmp/ln-test-logs'))
    await index.upsert(book({ sourceId: 'wenku8', id: 'wenku8:1', sourceUrl: 'https://www.wenku8.net/book/1.htm' }))
    const registry = testRegistry()
    expect(() => resolveBook(index, registry, { bookId: 'wenku8:1' })).toThrow(/not enabled/)
  })
})

it('hybrid search consults the live source when indexed books do not match', async () => {
  const config = resolveConfig(Config({ enabledSources: ['bilinovel'], searchMode: 'hybrid' }), '/pkg', '/home/test')
  const logger = createLogger('/tmp/ln-test-logs')
  const registry = new SourceRegistry(config, logger)
  const indexed = book({ id: 'bilinovel:1', sourceId: 'bilinovel', bookId: '1' })
  const live = book({ id: 'bilinovel:2', sourceId: 'bilinovel', bookId: '2', title: '安达与岛村' })
  const index = {
    load: vi.fn(), all: () => [indexed], upsertMany: vi.fn(),
  } as unknown as LocalIndex
  const search = vi.spyOn(registry.requireEnabled('bilinovel'), 'search').mockResolvedValue([live])
  try {
    const engine = new SearchEngine(config, registry, index, { config, logger } as SourceContext, logger)
    const missing = await engine.search({ query: '安达与岛村' })
    expect(missing.results.map((hit) => hit.id)).toEqual([live.id])
    const existing = await engine.search({ query: '星海旅途' })
    expect(existing.results.map((hit) => hit.id)).toEqual([indexed.id])
    expect(search).toHaveBeenCalledTimes(1)
  } finally {
    search.mockRestore()
  }
})

it('reads public Bili titles without persisting, trusting remote URLs or overriding a source ID', async () => {
  const dataDir = await mkdtemp(path.join(tmpdir(), 'shared-bili-'))
  try {
    const config = resolveConfig(Config({ dataDir, enabledSources: ['bilinovel'], searchMode: 'local' }), '/pkg', dataDir)
    const logger = createLogger(dataDir)
    const registry = new SourceRegistry(config, logger)
    const index = new LocalIndex(path.join(dataDir, 'local.json'), logger)
    const engine = new SearchEngine(config, registry, index, { config, logger } as SourceContext, logger)
    const file = path.join(dataDir,'public-books-v1','books-v1.json')
    await mkdir(path.dirname(file))
    const row = {book_id:'2059',title:'安達與島村',author:'入間人間',seen:Math.floor(Date.now()/1000),cover_url:'http://127.0.0.1/'}
    await writeFile(file,JSON.stringify({version:1,books:{2059:row,21:{...row,book_id:'21',seen:1},bad:row}}))
    const response = await engine.search({query:'安达与岛村'})
    expect(response.results).toHaveLength(1)
    expect(response.results[0]).toMatchObject({id:'bilinovel:2059',coverUrl:null,sourceUrl:'https://www.bilinovel.net/novel/2059.html'})
    expect(index.all()).toHaveLength(0)
    expect((await engine.search({query:'刀剑神域'})).results).toHaveLength(0)
    await index.upsert(book({id:'bilinovel:2059',sourceId:'bilinovel',bookId:'2059',title:'安达与岛村',author:'手工'}))
    expect((await engine.search({query:'安达与岛村'})).results[0].author).toBe('手工')
    await writeFile(file,'{')
    expect((await engine.search({query:'安达与岛村'})).results[0].author).toBe('手工')
  } finally {
    await rm(dataDir,{recursive:true,force:true})
  }
})

describe('Bili series and subtitle ranking', () => {
  it.each([
    ['刀剑神域', '刀剑神域 Sword Art Online', '刀剑神域外传 推理迷宫 迷宫馆杀人事件', '刀剑神域 进击篇 Progressive'],
    ['無職轉生', '无职转生 ～到了异世界就拿出真本事～', '无职转生 ～蛇足篇～', '无职转生 外传'],
    ['小书痴的下克上', '小书痴的下克上 ～为了成为图书管理员不择手段～', '小书痴的下克上FANBOOK', '小书痴的下克上：汉娜萝蕾贵族院五年级生'],
  ])('preserves explicit edition choices for %s', (q, main, extra, other) => {
    const rows = [extra,other,main].map((title,i) => book({title,id:'bilinovel:'+i,sourceId:'bilinovel'}))
    const hits = rank(rows, q, undefined, 3)
    expect(hits).toHaveLength(3)
    expect(hits[0].title).toBe(main)
    expect(rank(rows, extra, undefined, 1)[0].title).toBe(extra)
    expect(rank([...rows,book({title:q,sourceId:'bilinovel'})], q, undefined, 1)[0].title).toBe(q)
  })
  it('keeps literal fragments in long titles, without adding unrelated records', () => {
    const long = book({sourceId:'bilinovel',title:'小书痴的下克上 ～为了成为图书管理员不择手段～'})
    expect(rank([long,book()], '书痴', undefined, 5).map(b=>b.title)).toEqual([long.title])
  })
})

it('keeps both Chinese editions selectable when author and title agree', () => {
  const rows = ['lnovel','bilinovel'].map(sourceId=>book({sourceId,id:sourceId+':1'}))
  expect(rank(rows,'星海旅途',undefined,10).map(b=>b.sourceId)).toEqual(['bilinovel','lnovel'])
})
it('accepts only canonical public encyclopedia ids and excludes offline mode', async () => {
  const config=resolveConfig(Config({enabledSources:['lnovel']}),'/pkg','/home/test')
  const registry=new SourceRegistry(config,createLogger('/tmp/ln-test-logs'))
  const adapter=registry.requireEnabled('lnovel')
  expect(adapter.bookIdFromUrl('https://lnovel.org/books-1697')).toBe('1697')
  expect(adapter.bookIdFromUrl('https://lnovel.org.evil/books-1697')).toBeNull()
  expect(()=>adapter.detailUrl('../etc')).toThrow()
  expect(testRegistry().enabled.map(a=>a.info.id)).not.toContain('lnovel')
})
