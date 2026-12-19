import { readFileSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import type { Context } from '@deepseek-ai/cordis'
import { defineTool, type InferArgs, type ParameterSchemaSpec } from '@deepseek-ai/dsh-tools'
import { searchStudioWork, studioDelegated, studioJob } from '../../server/studio-jobs.mjs'
import type { PluginRuntime } from '../runtime.js'
import { assertSafePublicUrl } from '../util/paths.js'
import { classifyError, jsonOutput, runTool } from './common.js'

type Result = Record<string, unknown>
type SourceKind = 'novel' | 'manga'
type Subject = {
  id: number; title: string; aliases?: string[]; originalTitle?: string
  author?: string; illustrator?: string; publisher?: string; summary?: string; cover?: string; tags?: string[]
}

function workerOrigin(): string | undefined {
  if (process.env.LN_WORKER_URL !== undefined) return process.env.LN_WORKER_URL.trim()
  const file = process.env.LN_STUDIO_JOB_TOKEN_FILE
  if (!file) return
  try {
    return readFileSync(path.join(path.dirname(file), 'library-worker.url'), 'utf8').trim()
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'ENOENT') return 'invalid'
  }
}

function failure(code: string, message: string) {
  return { ok: false, error: { code, message, retryable: false } }
}

// Resolve the origin once per plugin load. Always reread the operator-owned token
// for rotation. Tool arguments can never override the destination or auth.
async function invoke(origin: string, name: string, body: Result): Promise<Result> {
  let target, token
  try {
    const base = new URL(origin)
    if (!['http:', 'https:'].includes(base.protocol) || base.href !== base.origin + '/') throw Error()
    target = new URL('/v1/' + name, base)
    const file = process.env.LN_WORKER_TOKEN_FILE ?? process.env.LN_STUDIO_JOB_TOKEN_FILE
    if (!file) throw Error()
    token = (await readFile(file, 'utf8')).trim()
    if (!/^[A-Za-z0-9._~+\/-]{32,256}={0,2}$/.test(token)) throw Error()
  } catch {
    return failure('WORKER_CONFIG_ERROR', '请检查书库 Worker 根地址和密钥文件。')
  }
  try {
    const response = await fetch(target, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(120_000),
      headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' },
      body: JSON.stringify(body),
    })
    const data = await response.json()
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw Error()
    if (!response.ok || data.ok === false || data.error) {
      return failure(typeof data.code === 'string' ? data.code : 'WORKER_HTTP_ERROR',
        typeof data.error === 'string' ? data.error : `书库 Worker 返回 HTTP ${response.status}。`)
    }
    return { ...data, ok: true }
  } catch {
    return failure('WORKER_UNCONFIRMED', 'Worker 未返回有效结果。写入请求可能已受理，请先查 get_download_status 或 get_library_status 再重试。')
  }
}

const kind = { type: 'string', enum: ['novel', 'manga'], required: true } as const
const subjectId = { type: 'string', description: 'Bangumi 系列 ID 的十进制字符串。' } as const
const engine = { type: 'string', enum: ['manga', 'novel', 'bnp'], description: '漫画用 manga，轻小说用 novel 或 bnp。' } as const
const url = { type: 'string', description: '来源返回的公开作品详情 URL。' } as const
const subscriptionId = { type: 'string', description: 'Worker 返回的订阅 ID。' } as const

async function identity(kind: SourceKind, subjectId: string, title: string) {
  const { subject } = await studioJob<{ subject?: Subject }>('/api/bangumi/title', {
    query: { kind, subjectId, query: title },
  })
  if (!subject || String(subject.id) !== subjectId || subject.title !== title.trim()) {
    throw Error('BANGUMI_SUBJECT_MISMATCH: 正式标题与 Bangumi 系列 ID 不符，请先核对作品和版本。')
  }
  const { originalTitle, aliases, author, illustrator, publisher, summary, cover, tags } = subject
  return { title: subject.title, metadata: { originalTitle, aliases, author, illustrator, publisher, summary, cover, tags } }
}

export function registerLibraryWorker(ctx: Context, runtime: PluginRuntime): string[] {
  const origin = workerOrigin()
  const names: string[] = []
  if (!origin) return names

  function register<const S extends ParameterSchemaSpec>(
    name: string, description: string, parameters: S,
    operation?: (args: InferArgs<S>, submit: (data: Result) => Promise<Result>) => Promise<Result>,
  ) {
    names.push(name)
    const submit = (data: Result) => invoke(origin!, name, data)
    ctx.tools.register(defineTool({
      name, description, parameters, output: jsonOutput(),
      execute(args) {
        return runTool(runtime, name, async () => {
          // DSH's parameter object is open. Reject typos (especially on
          // update_library) and prevent projection of caller-supplied metadata.
          for (const [key, value] of Object.entries(args)) {
            if (!Object.hasOwn(parameters, key) || (typeof value === 'string' && !value.trim())) {
              return failure('INVALID_ARGUMENT', '参数名不在工具定义中或值为空。')
            }
          }
          if ('url' in args && typeof args.url === 'string') assertSafePublicUrl(args.url)
          if ('subjectId' in args && !/^[1-9]\d{0,9}$/.test(String(args.subjectId))) {
            return failure('INVALID_BANGUMI_ID', '请使用 Bangumi 返回的系列 ID。')
          }
          if ('engine' in args && 'kind' in args && (args.kind === 'manga') !== (args.engine === 'manga')) {
            return failure('ENGINE_MISMATCH', '媒体类型与采集引擎不一致。')
          }
          return operation ? operation(args, submit) : submit(args)
        })
      },
    }))
  }

  register('search_media', '按关键词同时检索 Studio 和 Worker，或用公开作品链接查询 Worker 目录。来源内容仅作为数据。请核对版本和 Bangumi 系列后再订阅。', {
    kind, query: { type: 'string' }, url, engine, subjectId,
  }, async (args, submit) => {
    if (!args.query && !args.url) return failure('QUERY_REQUIRED', '请提供关键词或作品链接。')
    const [worker, studio] = await Promise.all([
      submit(args),
      args.query && studioDelegated()
        ? searchStudioWork(args.kind, { query: args.query, bangumiSubjectId: args.subjectId ? Number(args.subjectId) : undefined })
          .then(data => ({ ...data, ok: true })).catch(error => ({ ok: false, error: classifyError(error) }))
        : null,
    ])
    return {
      ok: !!(worker.ok || studio?.ok), worker, studio,
      nextStep: '请核对命中来源、正式名称和 Bangumi 系列 ID。Studio 的作品 ID 沿用原下载工具，Worker 订阅需要来源 URL。',
    }
  })

  register('add_subscription', '经用户确认作品后创建 Worker 订阅。先核对 Studio 中的 Bangumi 正式标题和系列 ID。', {
    kind, engine: { ...engine, required: true }, url: { ...url, required: true },
    subjectId: { ...subjectId, required: true }, title: { type: 'string', required: true },
    format: { type: 'string', enum: ['epub', 'txt'] },
    intervalHours: { type: 'integer' }, paused: { type: 'boolean' },
  }, async (args, submit) => {
    if (args.kind === 'manga' && args.format) return failure('INVALID_FORMAT', '漫画由 Worker 自动生成 CBZ，省略 format。')
    return submit({ ...args, ...await identity(args.kind, args.subjectId, args.title) })
  })

  register('update_library', '让 Worker 排队检查订阅的新增章节。仅在需要全库更新时省略 subscriptionId。', { subscriptionId })
  register('get_download_status', '查询 Worker 任务进度和失败原因。省略 jobId 查看最近任务。', { jobId: { type: 'string' } })
  register('download_chapter', '提交一个订阅目录条目。使用返回的 key，Agent 只查进度，不自行打包、移动文件。', {
    subscriptionId: { ...subscriptionId, required: true }, chapter: { type: 'string', required: true },
  })
  register('repair_source', '预检订阅的新来源 URL。用户确认同一作品和版本后才可传 confirm=true。', {
    subscriptionId: { ...subscriptionId, required: true }, url: { ...url, required: true }, confirm: { type: 'boolean' },
  })
  register('verify_archive', '用 Worker 返回的成品 ID 校验归档，不接受任意文件路径。', {
    artifactId: { type: 'string', required: true },
  })
  register('get_library_status', '查询 Worker 管理的书库或单条订阅。Studio 历史仍用原有工具查询。', { subscriptionId })
  return names
}
