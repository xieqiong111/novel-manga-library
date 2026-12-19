import { expect, it, vi } from 'vitest'
import { createApi } from '../../server/api.mjs'
import { Config, resolveConfig } from '../../src/config.js'
import { SourceRegistry } from '../../src/sources/registry.js'
import { createLogger } from '../../src/util/logger.js'

const logger = createLogger('/tmp/ln-test-logs')
const registry = new SourceRegistry(resolveConfig(Config({}), '/pkg', '/tmp'), logger)

async function lookup(url: string, details: ReturnType<typeof vi.fn>, dartAvailable = true) {
  const api = createApi({ registry, dartAvailable, index: { find: () => undefined }, novels: { details } }, {}, logger)
  let result: { status: number; body?: unknown } = { status: 0 }
  await api({ method: 'GET', headers: {} }, {
    writeHead(status: number) { result.status = status },
    end(body: string) { result.body = JSON.parse(body) },
  }, new URL('/api/novels?' + new URLSearchParams({ url }), 'http://localhost'))
  return result
}

it('opens a supported detail URL using the canonical book id, without keyword search', async () => {
  const details = vi.fn().mockResolvedValue({
    novel: { id: 'bilinovel:2059', sourceId: 'bilinovel', title: '安达与岛村' },
  })
  const response = await lookup('https://www.bilinovel.com/novel/2059.html?from=search#summary', details)
  expect(details).toHaveBeenCalledExactlyOnceWith({ bookId: 'bilinovel:2059' })
  expect(response).toMatchObject({ status: 200, body: {
    total: 1, results: [{ id: 'bilinovel:2059', title: '安达与岛村' }],
  } })
})

it('rejects an unrelated host and does not run Dart', async () => {
  const details = vi.fn()
  await expect(lookup('https://example.com/novel/2059.html', details)).resolves.toMatchObject({
    status: 400, body: { error: { code: 'UNSUPPORTED_NOVEL_URL' } },
  })
  expect(details).not.toHaveBeenCalled()
})

it('reports upstream rejection without making up a book result', async () => {
  const details = vi.fn().mockRejectedValue(Object.assign(new Error('response has a status code of 403'), { code: 'PACK_FAILED' }))
  await expect(lookup('https://www.bilinovel.net/novel/2059.html', details)).resolves.toMatchObject({
    status: 502, body: { error: { code: 'NOVEL_SOURCE_UNAVAILABLE', message: expect.stringContaining('HTTP 403') } },
  })
  await expect(lookup('https://www.bilinovel.net/novel/2059.html', details, false)).resolves.toMatchObject({
    status: 503, body: { error: { code: 'DART_UNAVAILABLE' } },
  })
})
