import { randomBytes } from 'node:crypto'
import { normalizeKomgaUrl } from './komga-client.mjs'
import { bangumiCoverUrl, decodeBangumiCover, downloadBangumiCover } from './bangumi-cover.mjs'
import { defaultScrapeOptions } from './scrape-options.mjs'
import { bangumiTitleKey as titleKey } from './bangumi-title.mjs'

export class MetadataError extends Error {
  constructor(status, code, message) {
    super(message)
    this.status = status
    this.code = code
  }
}

const text = (value, limit) => typeof value === 'string' ? value.trim().slice(0, limit) : ''
const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
const komgaId = (value) => typeof value === 'string' && /^[A-Za-z0-9_-]{1,200}$/.test(value)
const subjectId = (value) => Number.isSafeInteger(value) && value > 0 && value <= 9999999999
const MAX_PREVIEWS = 32
const PREVIEW_MS = 10 * 60 * 1000
const hasBangumiLink = (metadata) => Array.isArray(metadata.links) && metadata.links.some((link) =>
  /^(bangumi|cbl)$/i.test(link?.label ?? '') || /^https?:\/\/(bgm\.tv|bangumi\.tv|chii\.in)\/subject\//i.test(link?.url ?? ''))

function selection(body) {
  if (!['novel', 'manga'].includes(body.kind) || !['series', 'book'].includes(body.scope)) {
    throw new MetadataError(400, 'INVALID_METADATA_TYPE', '请选择小说或漫画，以及系列或单册。')
  }
  return { kind: body.kind, scope: body.scope }
}

async function readAdapterJson(response) {
  const chunks = []
  let length = 0
  for await (const chunk of response.body ?? []) {
    length += chunk.byteLength
    if (length > 1024 * 1024) throw new MetadataError(502, 'METADATA_RESPONSE_TOO_LARGE', '元数据响应超过大小限制。')
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}

function candidate(value) {
  if (!object(value) || !subjectId(value.id) || !text(value.name, 300)) {
    throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', 'BangumiKomga 返回了无效条目。')
  }
  return {
    id: value.id, name: text(value.name, 300), nameCn: text(value.nameCn, 300),
    summary: text(value.summary, 500), date: text(value.date, 20), url: `https://bgm.tv/subject/${value.id}`,
    ...(Number.isInteger(value.score) ? { score: value.score } : {}),
  }
}

function provenance(data) {
  if (data.source === 'bangumi-live') return { source: 'bangumi-live' }
  if (data.source === 'bangumi-archive') {
    return { source: 'bangumi-archive', archiveVersion: text(data.archiveVersion, 40) || null }
  }
  return {}
}

function appendUnique(current, items, key) {
  const existing = Array.isArray(current) ? current : []
  const seen = new Set(existing.map(key))
  const additions = []
  for (const item of items) {
    const identity = key(item)
    if (seen.has(identity)) continue
    seen.add(identity)
    additions.push(item)
  }
  return additions.length ? [...existing, ...additions] : undefined
}

function rowList(value, pair, validate = () => true) {
  if (!Array.isArray(value)) return []
  const [first, second] = pair
  return value.slice(0, 32).flatMap((row) => {
    if (!object(row)) return []
    const label = text(row[first], 300)
    const content = text(row[second], 300)
    return label && content && validate(content) ? [{ [first]: label, [second]: content }] : []
  })
}

function japaneseText(value) {
  const kana = value.match(/[\p{Script=Hiragana}\p{Script=Katakana}]/gu)?.length ?? 0
  if (!kana) return false
  // Chinese descriptions may quote a Japanese name. Require a substantial
  // proportion of kana to identify Japanese running text.
  const han = value.match(/\p{Script=Han}/gu)?.length ?? 0
  return kana / (kana + han) >= 0.25
}

const chineseText = (value) => /\p{Script=Han}/u.test(value) && !japaneseText(value)

export function chineseMangaSummary(manga) {
  if (!/^zh(?:$|[-_])/i.test(manga?.source?.lang ?? '')) return ''
  const description = text(manga.description, 20000).replace(/\n\s*ID\s*[:：]\s*\d+\s*$/i, '').trim()
  return chineseText(description) ? description : ''
}

export function mangaVolumeSynopsis(data, saved, seriesSummary) {
  const official = [data?.subject?.summary, data?.metadata?.summary].map((value) => text(value, 2000)).find(chineseText)
  if (official) return { summary: official, summarySource: 'bangumi' }
  const localized = text(saved?.text, 2000)
  if (['translation', 'series'].includes(saved?.source) && chineseText(localized)) {
    return { summary: localized, summarySource: saved.source }
  }
  const series = text(seriesSummary, 2000)
  return chineseText(series) ? { summary: series, summarySource: 'series' } : { summary: '', summarySource: null }
}

function changes(current, input, scope, subject, options) {
  const patch = {}
  function field(name, value) {
    if (value !== undefined && current[name + 'Lock'] !== true && JSON.stringify(current[name]) !== JSON.stringify(value)) {
      patch[name] = value
    }
  }
  const scalarFields = scope === 'series'
    ? [['title', 300], ['summary', 20000], ['publisher', 300]]
    : [['summary', 20000], ['releaseDate', 10]]
  for (const [name, maximum] of scalarFields) {
    const supplied = text(input[name], maximum)
    const value = name === 'title' && supplied ? subject.nameCn || supplied : supplied
    if (value && (name !== 'releaseDate' || /^\d{4}-\d{2}-\d{2}$/.test(value))) field(name, value)
  }
  if (scope === 'series') {
    const sortTitle = options.sortTitle && text(input.titleSort, 301)
    if (sortTitle) field('titleSort', sortTitle)
    const localVersion = options.addLocalVersion && text(input.localVersion, 100)
    if (localVersion) field('genres', appendUnique(current.genres, [localVersion], (genre) => genre))
    field('alternateTitles', appendUnique(current.alternateTitles,
      rowList(input.alternateTitles, ['label', 'title']), (row) => row?.title))
    if (input.ageRating === 18 && Number(current.ageRating ?? 0) < 18) field('ageRating', 18)
  } else {
    field('authors', appendUnique(current.authors,
      rowList(input.authors, ['name', 'role']), (row) => JSON.stringify([row?.name, row?.role])))
  }
  if (Array.isArray(input.tags)) {
    field('tags', appendUnique(current.tags, input.tags.slice(0, 32).map((tag) => text(tag, 100)).filter(Boolean), (tag) => tag))
  }
  const links = [{ label: 'Bangumi', url: subject.url }, ...rowList(input.links, ['label', 'url'], (url) => /^https:\/\/bgm\.tv\/subject\/[1-9]\d{0,9}$/.test(url))]
  const existingLinks = Array.isArray(current.links) ? current.links : []
  const manual = existingLinks.find((link) => /^cbl$/i.test(link?.label || ''))
  if (manual && !['bgm.tv', 'bangumi.tv', 'chii.in'].some((host) =>
    [`https://${host}/subject/${subject.id}`, `http://${host}/subject/${subject.id}`].includes(String(manual.url).replace(/\/$/, '')))) {
    throw new MetadataError(409, 'BANGUMI_LINK_CONFLICT', 'Komga 已有指向另一条目的 cbl 链接，请先核对匹配。')
  }
  const otherLinks = existingLinks.filter((link) => link?.label !== 'Bangumi' || link.url === subject.url)
  const mergedLinks = appendUnique(otherLinks, links, (row) => row?.url)
  field('links', mergedLinks ?? otherLinks)
  return patch
}

function fingerprint(metadata, patch, checkTitle) {
  const keys = new Set(['links', ...Object.keys(patch)])
  if (checkTitle) keys.add('title')
  return JSON.stringify([...keys].map((key) => [key, metadata[key], metadata[key + 'Lock']]))
}

function checkLibrary(libraryId, rules, kind) {
  if (rules.length && !rules.some((rule) =>
    rule.id === libraryId && (!kind || rule.kind === 'all' || rule.kind === kind))) {
    throw new MetadataError(403, 'SCRAPE_LIBRARY_EXCLUDED', '刮削设置未允许这个 Komga 书库或作品类型。')
  }
}

async function previewCover(client, scope, id, data) {
  const url = data.source === 'bangumi-live' ? bangumiCoverUrl(data.coverUrl) : null
  if (!url) return { status: 'unavailable', message: '当前 Bangumi 数据未提供可用封面。' }
  try {
    if (await client.hasUploadedCover(scope, id)) return { status: 'skipped', message: 'Komga 已有上传的封面。' }
    return { status: 'pending', url }
  } catch {
    return { status: 'failed', message: '无法确认 Komga 当前封面，已跳过封面变更。' }
  }
}

async function applyCover(client, scope, id, url, fetchCover) {
  try {
    if (!await client.hasUploadedCover(scope, id)) {
      const { image, filename } = await fetchCover(url)
      if (!await client.hasUploadedCover(scope, id)) {
        await client.uploadCover(scope, id, image, filename)
        return { status: 'applied' }
      }
    }
    return { status: 'skipped', message: 'Komga 已有上传的封面。' }
  } catch {
    return { status: 'failed', message: 'Bangumi 封面下载或 Komga 写入未获确认。' }
  }
}

const archiveRecovery = new Set([
  'BANGUMI_TIMEOUT', 'BANGUMI_CONNECTION_FAILED', 'BANGUMI_PROXY_FAILED', 'BANGUMI_TLS_FAILED', 'BANGUMIKOMGA_TIMEOUT',
])

export function withBangumiArchiveRecovery(metadata, getIntegrations) {
  return async (action, body, ensureCurrent, connection) => {
    try {
      return connection
        ? await metadata(action, body, ensureCurrent, connection)
        : await metadata(action, body, ensureCurrent)
    } catch (error) {
      const active = getIntegrations()
      if (connection || !archiveRecovery.has(error?.code) || !active?.bangumiArchiveAvailable ||
          active.bangumi?.sourceMode !== 'live') throw error
      return metadata(action, body, ensureCurrent, { sourceMode: 'archive', accessToken: '', proxyUrl: '' })
    }
  }
}

export function createBangumiKomga({ url, requestMetadata, komga, getOptions, getBangumiProxy, getManga, getVolumeSynopsis,
  scanAfterApply, fetchImpl = fetch }) {
  const preferences = () => getOptions?.() ?? defaultScrapeOptions
  const previews = new Map()
  const writes = new Set()
  let active = 0

  async function adapter(operation, parameters, connection) {
    try {
      let status, data
      if (requestMetadata) {
        const reply = connection ? await requestMetadata(operation, parameters, connection) : await requestMetadata(operation, parameters)
        status = reply.status
        data = reply.payload
      } else {
        let base
        try { base = normalizeKomgaUrl(url) } catch {
          throw new MetadataError(503, 'BANGUMIKOMGA_CONFIGURATION', 'BangumiKomga 服务地址无效。')
        }
        if (!base) throw new MetadataError(503, 'BANGUMIKOMGA_CONFIGURATION', 'BangumiKomga 服务地址无效。')
        const response = await fetchImpl(`${base}/${operation}?${new URLSearchParams(parameters)}`, {
          redirect: 'error', signal: AbortSignal.timeout(16000), headers: { accept: 'application/json' },
        })
        status = response.status
        data = await readAdapterJson(response)
      }
      if (status !== 200) {
        const mappedStatus = [404, 422, 429, 502, 503, 504].includes(status) ? status : 502
        const code = /^BANGUMI_[A-Z_]+$/.test(data?.error?.code) ? data.error.code : 'BANGUMIKOMGA_HTTP_ERROR'
        throw new MetadataError(mappedStatus, code, text(data?.error?.message, 200) || 'BangumiKomga 请求失败。')
      }
      return data
    } catch (error) {
      if (error instanceof MetadataError) throw error
      if (error?.name === 'TimeoutError') throw new MetadataError(504, 'BANGUMIKOMGA_TIMEOUT', 'BangumiKomga 响应超时。')
      throw new MetadataError(502, 'BANGUMIKOMGA_UNAVAILABLE', 'BangumiKomga 不可用或返回了无效数据。')
    }
  }

  async function fetchCover(coverUrl) {
    if (requestMetadata && getBangumiProxy?.()) return decodeBangumiCover(await adapter('cover', { url: coverUrl }))
    return downloadBangumiCover(coverUrl, fetchImpl)
  }

  async function preview(body, expected, connection, archiveMangaId) {
    const type = selection(body)
    if (!komgaId(body.seriesId) || (type.scope === 'book' && !komgaId(body.bookId)) || !subjectId(body.subjectId)) {
      throw new MetadataError(400, 'INVALID_METADATA_IDS', '请填写 Komga 系列 ID、Bangumi 条目 ID，以及单册 ID（单册模式）。')
    }
    const options = preferences()
    const client = komga()
    const id = type.scope === 'series' ? body.seriesId : body.bookId
    const target = await client.metadataTarget(type.scope, id)
    if (target.seriesId !== body.seriesId) throw new MetadataError(409, 'BOOK_SERIES_MISMATCH', '该单册不属于指定系列。')
    if (expected && (target.name !== expected.name || target.libraryId !== expected.libraryId ||
        fingerprint(target.metadata, {}, true) !== fingerprint(expected.metadata, {}, true))) {
      throw new MetadataError(409, 'METADATA_CHANGED', '搜索期间系列信息已改变。')
    }
    checkLibrary(target.libraryId, options.libraries, type.kind)
    const includeCover = type.scope === 'series' ? options.seriesCover : options.bookCover
    const data = await adapter('metadata', {
      ...type, subjectId: body.subjectId,
      ...(options.sortTitle || options.addLocalVersion ? {
        sortTitle: options.sortTitle, addLocalVersion: options.addLocalVersion, localName: text(target.name, 300),
      } : {}),
      ...(includeCover ? { includeCover } : {}),
    }, connection)
    const subject = candidate(data?.subject)
    if (subject.id !== body.subjectId || !object(data.metadata)) {
      throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', 'BangumiKomga 返回的条目与请求不一致。')
    }
    const localized = { ...data.metadata }
    if (japaneseText(text(localized.summary, 20000))) {
      delete localized.summary
      if (target.metadata.summaryLock !== true && !chineseText(text(target.metadata.summary, 20000)) && archiveMangaId && getManga) {
        localized.summary = chineseMangaSummary(await getManga(archiveMangaId).catch(() => null))
      }
    }
    if (!subject.nameCn && japaneseText(text(localized.title, 300)) && chineseText(text(target.metadata.title, 300))) {
      delete localized.title
      if (japaneseText(text(localized.titleSort, 301))) delete localized.titleSort
    }
    const patch = changes(target.metadata, localized, type.scope, subject, options)
    const cover = includeCover ? await previewCover(client, type.scope, id, data) : null
    const fields = Object.keys(patch)
    const result = { ...type, ...provenance(data), id, seriesId: target.seriesId, name: target.name, subject,
      ...(cover ? { cover } : {}),
      changes: Object.fromEntries(fields.map((key) => [key, { before: target.metadata[key] ?? null, after: patch[key] }])),
    }
    if (!fields.length && cover?.status !== 'pending') return { ...result, previewId: null }
    const previewId = randomBytes(24).toString('base64url')
    if (previews.size >= MAX_PREVIEWS) previews.delete(previews.keys().next().value)
    previews.set(previewId, {
      ...type, id, result, client, patch, options: JSON.stringify(options), libraryId: target.libraryId,
      checkTitle: Boolean(expected), fingerprint: fingerprint(target.metadata, patch, expected), expires: Date.now() + PREVIEW_MS,
    })
    return { ...result, previewId, expiresInSeconds: PREVIEW_MS / 1000 }
  }

  async function apply(body, beforeWrite) {
    if (typeof body.previewId !== 'string' || !/^[A-Za-z0-9_-]{32}$/.test(body.previewId)) {
      throw new MetadataError(400, 'INVALID_PREVIEW_ID', '请提供有效的刮削预览 ID。')
    }
    const item = previews.get(body.previewId)
    if (!item || item.expires <= Date.now()) {
      previews.delete(body.previewId)
      throw new MetadataError(409, 'METADATA_PREVIEW_EXPIRED', '预览已过期或已使用，请重新生成。')
    }
    const key = `${item.scope}:${item.id}`
    if (writes.has(key)) throw new MetadataError(409, 'METADATA_UPDATE_BUSY', '已有更新正在写入此条目。')
    writes.add(key)
    try {
      const current = komga()
      if (current !== item.client) throw new MetadataError(409, 'KOMGA_CONFIGURATION_CHANGED', 'Komga 配置已改变，请重新预览。')
      if (JSON.stringify(preferences()) !== item.options) {
        throw new MetadataError(409, 'SCRAPE_OPTIONS_CHANGED', '刮削设置已改变，请重新预览。')
      }
      const target = await current.metadataTarget(item.scope, item.id)
      if (target.seriesId !== item.result.seriesId || target.libraryId !== item.libraryId || target.name !== item.result.name ||
          fingerprint(target.metadata, item.patch, item.checkTitle) !== item.fingerprint) {
        throw new MetadataError(409, 'METADATA_CHANGED', 'Komga 的当前元数据已改变，请重新预览。')
      }
      beforeWrite?.()
      previews.delete(body.previewId)
      const hasPatch = Object.keys(item.patch).length > 0
      if (hasPatch) await current.patchMetadata(item.scope, item.id, item.patch)
      const pendingCover = item.result.cover
      const cover = pendingCover?.status === 'pending'
        ? await applyCover(current, item.scope, item.id, pendingCover.url, fetchCover)
        : pendingCover
      const updated = hasPatch || cover?.status === 'applied'
      const scan = updated && !beforeWrite ? await scanAfterApply?.(current, target.libraryId) : null
      return { ...item.result, updated, ...(cover ? { cover } : {}), ...(scan ? { scan } : {}) }
    } finally {
      writes.delete(key)
    }
  }

  async function search(body, minimumScore = preferences().minimumScore, connection) {
    const query = text(body.query, 201)
    if (!query || query.length > 200) throw new MetadataError(400, 'INVALID_QUERY', '请输入 1 至 200 个字符。')
    const type = selection(body)
    const data = await adapter('search', { ...type, query }, connection)
    if (!Array.isArray(data?.candidates)) throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', 'BangumiKomga 返回了无效的搜索结果。')
    const candidates = data.candidates.slice(0, 10).map(candidate)
      .filter((row) => minimumScore === 0 || (row.score >= minimumScore && row.score <= 100))
    return { ...type, ...provenance(data), candidates }
  }

  async function identity(body, connection) {
    const type = selection({ ...body, scope: 'series' })
    async function subjectDetails(id) {
      if (!subjectId(id)) throw new MetadataError(400, 'INVALID_BANGUMI_ID', '请填写有效的 Bangumi 系列条目 ID。')
      const data = await adapter('metadata', { ...type, subjectId: id, includeCover: true }, connection)
      const subject = candidate(data?.subject)
      if (subject.id !== id || !object(data.metadata)) {
        throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', 'Bangumi 返回的条目与请求不一致。')
      }
      const title = subject.nameCn || subject.name
      const aliases = [...new Set([subject.name, ...(Array.isArray(data.metadata.alternateTitles)
        ? data.metadata.alternateTitles.map((row) => text(row?.title, 200)) : [])])]
        .filter((alias) => alias && alias !== title).slice(0, 12)
      const tags = Array.isArray(data.metadata.tags)
        ? data.metadata.tags.map(tag => text(tag, 80)).filter(Boolean).slice(0, 40) : []
      return { id, title, aliases, url: subject.url, ...provenance(data), originalTitle: subject.name,
        publisher: text(data.metadata.publisher, 150), tags, summary: text(data.metadata.summary, 2000),
        author: text(data.creators?.author, 150), illustrator: text(data.creators?.illustrator, 150),
        cover: typeof data.coverUrl === 'string' && data.coverUrl.startsWith('https://') ? data.coverUrl : '' }
    }
    if (body.subjectId !== undefined) return { subject: await subjectDetails(body.subjectId), candidates: [] }
    const key = titleKey(text(body.query, 201))
    const { candidates } = await search({ ...type, query: body.query }, 0, connection)
    const exact = candidates.filter(({ name, nameCn }) => [name, nameCn].some((name) => name && titleKey(name) === key))
    if (exact.length === 1) return { subject: await subjectDetails(exact[0].id), candidates }
    if (exact.length > 1) return { subject: null, candidates }
    const aliases = []
    for (const row of candidates.filter((row) => row.score >= 90).slice(0, 3)) {
      const subject = await subjectDetails(row.id)
      if (subject.aliases.some((alias) => titleKey(alias) === key)) aliases.push(subject)
    }
    if (aliases.length) return { subject: aliases.length === 1 ? aliases[0] : null, candidates }
    const baseName = (name) => titleKey(name.split(/[~～：:（(]/u, 1)[0])
    const short = candidates.filter(({ name, nameCn }) => [name, nameCn].some((title) => title && baseName(title) === key))
    return { subject: short.length === 1 ? await subjectDetails(short[0].id) : null, candidates }
  }

  async function autoSeries({ libraryId, seriesId, kind, confirmedSubjectId, mangaId }, ensureCurrent, connection) {
    const target = await komga().metadataTarget('series', seriesId)
    ensureCurrent()
    if (target.libraryId !== libraryId) throw new MetadataError(409, 'METADATA_CHANGED', '系列已移出所选书库。')
    const { libraries, minimumScore } = preferences()
    checkLibrary(libraryId, libraries, kind)
    if (hasBangumiLink(target.metadata)) return { updated: false, reason: '已有 Bangumi 关联' }
    if (target.metadata.linksLock === true) return { updated: false, reason: '关联字段已锁定' }
    if (subjectId(confirmedSubjectId)) {
      const planned = await preview({ kind, scope: 'series', seriesId, subjectId: confirmedSubjectId }, target, connection,
        kind === 'manga' ? mangaId : undefined)
      return planned.previewId ? apply({ previewId: planned.previewId }, ensureCurrent)
        : { updated: false, reason: '没有可写入的字段', cover: planned.cover }
    }
    const query = String(target.metadata.title || target.name).trim()
    if (!query || query.length > 200) return { updated: false, reason: '系列标题无法用于匹配' }
    const key = titleKey(query)
    const rule = libraries.find((entry) => entry.id === libraryId)
    const kinds = kind ? [kind] : rule && rule.kind !== 'all' ? [rule.kind] : ['novel', 'manga']
    const matches = new Map()
    for (const kind of kinds) {
      const type = { kind, scope: 'series' }
      const { candidates } = await search({ ...type, query }, 0, connection)
      for (const row of candidates) {
        if ([row.name, row.nameCn].some((name) => name && titleKey(name) === key)) {
          matches.set(row.id, { input: { ...type, seriesId, subjectId: row.id }, score: row.score })
        }
      }
    }
    if (matches.size !== 1) return { updated: false, reason: matches.size ? '有多个同名条目' : '未找到同名条目' }
    const { input, score } = matches.values().next().value
    if (minimumScore > 0 && !(score >= minimumScore && score <= 100)) {
      return { updated: false, reason: '匹配分数低于刮削设置要求' }
    }
    ensureCurrent()
    const planned = await preview(input, target, connection, input.kind === 'manga' ? mangaId : undefined)
    if (!planned.previewId) return { updated: false, reason: '没有可写入的字段', cover: planned.cover }
    return apply({ previewId: planned.previewId }, ensureCurrent)
  }

  async function autoVolume({ libraryId, seriesId, bookId, subjectId: volumeId, mangaId }, ensureCurrent, connection) {
    if (!subjectId(volumeId) || !komgaId(seriesId) || !komgaId(bookId)) {
      throw new MetadataError(400, 'INVALID_VOLUME_SUBJECT', '未确认该卷的 Bangumi 条目或 Komga 章节。')
    }
    const client = komga()
    const target = await client.metadataTarget('book', bookId)
    ensureCurrent()
    if (target.libraryId !== libraryId || target.seriesId !== seriesId) {
      throw new MetadataError(409, 'METADATA_CHANGED', '代表章节已移出所选作品。')
    }
    const options = preferences()
    checkLibrary(libraryId, options.libraries, 'manga')
    const includeCover = options.bookCover || options.seriesCover
    const data = await adapter('volume-detail', { kind: 'manga', scope: 'book', subjectId: volumeId, includeCover }, connection)
    const subject = candidate(data.subject)
    if (subject.id !== volumeId || !object(data.metadata)) {
      throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', 'Bangumi 返回的单行本条目与请求不符。')
    }
    const input = { ...data.metadata }
    delete input.summary
    const existing = text(target.metadata.summary, 20000)
    if (target.metadata.summaryLock !== true && (!chineseText(existing) || existing.startsWith('作品简介\n'))) {
      let synopsis = mangaVolumeSynopsis(data)
      if (!synopsis.summary && mangaId) {
        synopsis = mangaVolumeSynopsis(data, await getVolumeSynopsis?.(String(mangaId), volumeId))
      }
      if (!synopsis.summary && !chineseText(existing) && mangaId && getManga) {
        synopsis = mangaVolumeSynopsis(data, null, chineseMangaSummary(await getManga(mangaId).catch(() => null)))
      }
      if (synopsis.summary) input.summary = synopsis.summarySource === 'series' ? `作品简介\n${synopsis.summary}` : synopsis.summary
    }
    const patch = changes(target.metadata, input, 'book', subject, options)
    const isbn = text(data.isbn, 40).replace(/[\s-]/g, '').toUpperCase()
    if (/^(第\d{2,4}卷)(?: - \1)?$/u.test(target.name) && /^(?:\d{13}|\d{9}[\dX])$/.test(isbn) &&
        target.metadata.isbnLock !== true && !target.metadata.isbn) {
      patch.isbn = isbn
    }
    const cover = includeCover ? await previewCover(client, 'book', bookId, data) : null
    ensureCurrent()
    if (Object.keys(patch).length) {
      const current = await client.metadataTarget('book', bookId)
      if (current.libraryId !== libraryId || current.seriesId !== seriesId ||
          fingerprint(current.metadata, patch, true) !== fingerprint(target.metadata, patch, true)) {
        throw new MetadataError(409, 'METADATA_CHANGED', 'Komga 代表章节元数据已改变。')
      }
      ensureCurrent()
      await client.patchMetadata('book', bookId, patch)
      ensureCurrent()
    }
    const coverResult = cover?.status === 'pending' ? await applyCover(client, 'book', bookId, data.coverUrl, fetchCover) : cover
    return { updated: Object.keys(patch).length > 0 || coverResult?.status === 'applied', cover: coverResult,
      subjectId: volumeId, isbn: typeof data.isbn === 'string' ? data.isbn : null, date: subject.date || null,
      summary: subject.summary || null, ...provenance(data) }
  }

  return async function run(action, body, ensureCurrent, connection) {
    if (!url && !requestMetadata) throw new MetadataError(503, 'BANGUMIKOMGA_UNCONFIGURED', '尚未启用 BangumiKomga 服务。')
    if (active >= 4) throw new MetadataError(429, 'METADATA_BUSY', '元数据服务繁忙，请稍后重试。')
    active += 1
    try {
      if (action === 'identity') {
        try {
          return await identity(body, connection)
        } catch (error) {
          // A confirmed ID performs one read. Do not replay a search, a write or a rate limit.
          if (!subjectId(body.subjectId) || !['BANGUMI_TIMEOUT', 'BANGUMI_CONNECTION_FAILED'].includes(error?.code)) throw error
          await new Promise(resolve => setTimeout(resolve, 750))
          return await identity(body, connection)
        }
      }
      if (action === 'volume-cover') {
        if (!subjectId(body.subjectId)) throw new MetadataError(400, 'INVALID_SUBJECT_ID', '漫画条目 ID 无效。')
        const data = await adapter('volume-detail', { kind: 'manga', scope: 'book', subjectId: body.subjectId, includeCover: true }, connection)
        if (candidate(data.subject).id !== body.subjectId) throw new MetadataError(502, 'INVALID_METADATA_RESPONSE', '封面与请求的单行本不符。')
        const url = bangumiCoverUrl(data.coverUrl)
        if (!url) throw new MetadataError(404, 'VOLUME_COVER_UNAVAILABLE', 'Bangumi 当前未提供此卷封面。')
        try {
          const { image } = await fetchCover(url)
          return { contentType: image.type, body: Buffer.from(await image.arrayBuffer()) }
        } catch (error) {
          if (error instanceof MetadataError) throw error
          throw new MetadataError(502, 'VOLUME_COVER_FAILED', '无法取得此卷的 Bangumi 封面。')
        }
      }
      if (action === 'related-volumes' || action === 'volume-detail') {
        if (!subjectId(body.subjectId)) throw new MetadataError(400, 'INVALID_SUBJECT_ID', '漫画条目 ID 无效。')
        return await adapter(action, { kind: 'manga', scope: action === 'related-volumes' ? 'series' : 'book',
          subjectId: body.subjectId, ...(body.includeCover ? { includeCover: true } : {}) }, connection)
      }
      if (action === 'books') {
        const page = body.page ?? 0
        if (!komgaId(body.seriesId) || !Number.isInteger(page) || page < 0 || page > 10000) {
          throw new MetadataError(400, 'INVALID_METADATA_IDS', '请填写 Komga 系列 ID 和有效页码。')
        }
        const client = komga()
        const { libraries } = preferences()
        if (libraries.length) {
          const target = await client.metadataTarget('series', body.seriesId)
          checkLibrary(target.libraryId, libraries)
        }
        return await client.metadataBooks(body.seriesId, page)
      }
      if (action === 'apply') return await apply(body)
      if (action === 'preview') return await preview(body)
      if (action === 'auto-volume') return await autoVolume(body, ensureCurrent, connection)
      if (action === 'auto-series') return await autoSeries(body, ensureCurrent, connection)
      return await search(body)
    } finally {
      active -= 1
    }
  }
}
