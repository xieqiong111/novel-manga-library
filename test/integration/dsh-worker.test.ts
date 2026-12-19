import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Context } from '@deepseek-ai/cordis'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import * as NativeToolExecutor from '@deepseek-ai/dsh-tool-executor-native'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as plugin from '../../src/index.js'

const title = '星海旅途'
const url = 'https://novels.example.org/book/123'
const args = { kind: 'novel', subjectId: '123', engine: 'novel', title, url }
const token = 'studio_jobs_' + 'a'.repeat(43)
const names = ['search_media', 'add_subscription', 'update_library', 'get_download_status',
  'download_chapter', 'repair_source', 'verify_archive', 'get_library_status']
let ctx: Context
let fiber: ReturnType<Context['plugin']>
let dir: string
let seq = 0

async function load() {
  fiber = ctx.plugin(plugin, { dataDir: dir, enabledSources: ['fixture'] })
  await fiber.await?.()
}

async function call(name: string, args: object) {
  const { results } = await ctx.tools.execute({
    calls: [{ type: 'tool-call', id: 'worker_' + ++seq, name, arguments: JSON.stringify(args) }],
    signal: new AbortController().signal,
  })
  const result = results[0]?.result as { isError?: boolean; value?: unknown; content?: unknown }
  if (result.isError) throw Error(JSON.stringify(result.content))
  return result.value
}

const requests: { url: URL; init: RequestInit }[] = []
const workerCalls = () => requests.filter(row => row.url.hostname === 'worker.fixture')
beforeEach(async () => {
  dir = await mkdtemp(path.join(os.tmpdir(), 'dsh-worker-'))
  const file = path.join(dir, 'jobs.token')
  await writeFile(file, token, { mode: 0o600 })
  vi.stubEnv('LN_STUDIO_TASK_MODE', 'managed')
  vi.stubEnv('LN_STUDIO_JOB_TOKEN_FILE', file)
  vi.stubEnv('LN_STUDIO_READ_URL', 'http://studio.fixture:8080')
  vi.stubEnv('LN_WORKER_URL', 'http://worker.fixture:9000')
  vi.stubEnv('LN_WORKER_TOKEN_FILE', undefined)
  requests.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: URL, init: RequestInit) => {
    requests.push({ url, init })
    if (url.pathname === '/api/bangumi/title') {
      return Response.json({ subject: { id: 123, title, aliases: ['星海之旅'] }, candidates: [] })
    }
    if (url.pathname === '/api/novels') return Response.json({ results: [{ title }] })
    return Response.json({ ok: true, endpoint: url.pathname })
  }))
  ctx = new Context()
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  await ctx.plugin(NativeToolExecutor)
})
afterEach(async () => {
  await fiber?.dispose()
  await ctx.dispose?.()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  await rm(dir, { recursive: true, force: true })
})

describe('Native DSH Worker tools', () => {
  it('leaves the original tool set intact without a Worker endpoint', async () => {
    vi.stubEnv('LN_WORKER_URL', undefined)
    await load()
    const registered = ctx.tools.schemas().map(t => t.name)
    expect(registered).toContain('novel_download')
    for (const name of names) expect(registered).not.toContain(name)
  })
  it('loads from the adjacent URL file and executes all eight tools via the native executor', async () => {
    vi.stubEnv('LN_WORKER_URL', undefined)
    await writeFile(path.join(dir, 'library-worker.url'), 'http://worker.fixture:9000\n')
    await load()
    expect(await call('search_media', { query: title, kind: 'novel' })).toMatchObject({
      ok: true, worker: { ok: true }, studio: { bangumi: { id: 123 } },
    })
    expect(await call('add_subscription', args)).toMatchObject({ ok: true })
    const id = { subscriptionId: 'sub-1' }
    await call('update_library', id)
    await call('get_download_status', { jobId: 'job-1' })
    await call('download_chapter', { ...id, chapter: '1' })
    await call('repair_source', { ...id, url, confirm: false })
    await call('verify_archive', { artifactId: 'art-1' })
    await call('get_library_status', {})
    expect(workerCalls().map(r => r.url.pathname)).toEqual(names.map(n => '/v1/' + n))
    expect(JSON.parse(String(workerCalls()[1].init.body))).toEqual({ ...args, metadata: { aliases: ['星海之旅'] } })
    expect(JSON.parse(String(workerCalls()[5].init.body))).toEqual({ ...id, url, confirm: false })
    for (const request of workerCalls()) {
      expect(request.init).toMatchObject({ method: 'POST', redirect: 'error', headers: { authorization: 'Bearer ' + token } })
    }
  })
  it('does not submit a mismatched series, unsupported origin, or an unlisted argument', async () => {
    await load()
    for (const data of [
      { ...args, title: '名称不符' }, { ...args, subjectId: '124' }, { ...args, subjectId: '0' },
      { ...args, engine: 'manga' }, { ...args, url: 'http://127.0.0.1/book' }, { ...args, metadata: { title: 'x' } },
    ]) expect(await call('add_subscription', data)).toMatchObject({ ok: false })
    expect(await call('update_library', { subscriptionId: '  ' })).toMatchObject({ ok: false })
    expect(await call('update_library', { subscription: 'typo' })).toMatchObject({ ok: false })
    expect(workerCalls()).toHaveLength(0)
  })
  it('never sends the token to a misconfigured target', async () => {
    vi.stubEnv('LN_WORKER_URL', 'https://user@worker.fixture/path')
    await load()
    expect(await call('get_library_status', {})).toMatchObject({ ok: false, error: { code: 'WORKER_CONFIG_ERROR' } })
    expect(requests).toHaveLength(0)
  })
  it('supports a distinct credential, partial failures and unconfirmed writes without retrying', async () => {
    const file = path.join(dir, 'worker.token')
    const dedicated = 'b'.repeat(64)
    await writeFile(file, dedicated)
    vi.stubEnv('LN_WORKER_TOKEN_FILE', file)
    await load()
    const request = vi.fn(async (url: URL) => {
      if (url.hostname === 'studio.fixture') throw Error('not connected')
      return Response.json({ ok: true })
    })
    vi.stubGlobal('fetch', request)
    expect(await call('search_media', { kind: 'manga', query: title })).toMatchObject({
      ok: true, worker: { ok: true }, studio: { ok: false },
    })
    expect(request).toHaveBeenCalledWith(new URL('http://worker.fixture:9000/v1/search_media'),
      expect.objectContaining({ headers: expect.objectContaining({ authorization: 'Bearer ' + dedicated }) }))
    request.mockClear().mockRejectedValueOnce(Error(dedicated))
    const res = await call('update_library', {})
    expect(res).toMatchObject({ ok: false, error: { code: 'WORKER_UNCONFIRMED', retryable: false } })
    expect(JSON.stringify(res)).not.toContain(dedicated)
    expect(request).toHaveBeenCalledOnce()
    request.mockResolvedValueOnce(Response.json({ code: 'CONFLICT', error: '请核实版本。' }, { status: 409 }))
    expect(await call('repair_source', { subscriptionId: 'id', url })).toMatchObject({
      ok: false, error: { code: 'CONFLICT', message: '请核实版本。' },
    })
  })
})
