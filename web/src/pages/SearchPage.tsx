import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { BookMarked, Info, Link2, Search, SlidersHorizontal, X } from 'lucide-react'
import { Badge, Button, Card, EmptyState, Spinner } from '@/components/common/ui'
import { MediaFilterTabs, useMediaFilter } from '@/components/common/MediaFilter'
import { MangaSearchResults } from '@/components/manga/MangaSearchResults'
import { PageHeader } from '@/components/common/PageHeader'
import { NovelCard } from '@/components/novel/NovelCard'
import { NovelDetailDialog } from '@/components/novel/NovelDetailDialog'
import { useToast } from '@/components/common/Toast'
import { novelApi, type SearchResult } from '@/services/novelApi'
import { DEMO, IS_LIVE } from '@/services/runtime'
import type { Novel, NovelStatus, SourceId } from '@/types'
import { cn } from '@/services/utils'

type SourceFilter = { id: SourceId | 'all'; label: string }

/** Mock 原型保留固定书源；live 模式用运行时 registry 的真实书源替换。 */
const MOCK_SOURCE_FILTERS: SourceFilter[] = [
  { id: 'all', label: '全部书源' },
  { id: 'bilinovel', label: 'Bilinovel' },
  { id: 'fixture', label: '示例源' },
  { id: 'local', label: '本地索引' },
]

const statusFilters: { id: 'all' | NovelStatus; label: string }[] = [
  { id: 'all', label: '全部状态' },
  { id: 'ongoing', label: '连载中' },
  { id: 'completed', label: '已完结' },
  { id: 'unknown', label: '状态未知' },
]

const hotKeywords = IS_LIVE
  ? ['星海旅途', '拂晓之剑', '茶馆', '科幻', '奇幻']
  : ['月下的茶馆', '无职转生', '86', '史莱姆', '治愈', '异世界']

export function SearchPage() {
  const [params, setParams] = useSearchParams()
  const type = useMediaFilter()
  const showNovel = type !== 'manga'
  const keyword = params.get('q') ?? ''
  const directLookup = IS_LIVE && /^https?:\/\//i.test(keyword.trim())
  const [input, setInput] = useState(keyword)
  const [attempt, setAttempt] = useState(0)
  const [source, setSource] = useState<'all' | SourceId>('all')
  const [status, setStatus] = useState<'all' | NovelStatus>('all')
  const [result, setResult] = useState<SearchResult | null>(null)
  const [loading, setLoading] = useState(true)
  const [activeNovel, setActiveNovel] = useState<Novel | null>(null)
  const [sourceFilters, setSourceFilters] = useState<SourceFilter[]>(IS_LIVE ? MOCK_SOURCE_FILTERS.slice(0, 1) : MOCK_SOURCE_FILTERS)
  const [searchError, setSearchError] = useState<string | null>(null)
  const requestId = useRef(0)
  const searchInput = useRef<HTMLInputElement>(null)
  const { toast } = useToast()

  useEffect(() => {
    setInput(keyword)
  }, [keyword])

  // Live mode exposes the operator's configured registry, not a hard-coded list.
  useEffect(() => {
    if (!IS_LIVE || !showNovel) return
    let alive = true
    novelApi
      .getSources()
      .then((sources) => {
        if (!alive) return
        setSourceFilters([
          { id: 'all', label: '全部书源' },
          ...sources.map((item) => ({ id: item.id, label: item.name })),
        ])
      })
      .catch(() => {
        /* keep the neutral "all" filter; the search request will surface errors */
      })
    return () => {
      alive = false
    }
  }, [showNovel])

  useEffect(() => {
    if (!showNovel) return
    const id = ++requestId.current
    setSearchError(null)
    // Live mode must not dump the local index on an empty search form;
    // discovery results are only shown after an explicit keyword query.
    if (IS_LIVE && !keyword.trim()) {
      setResult({ results: [], total: 0, degradedSources: [], mocked: false })
      setLoading(false)
      return
    }
    setLoading(true)
    novelApi
      .searchNovels({
        keyword,
        status,
        sources: source === 'all' ? [] : [source],
      })
      .then((data) => {
        if (requestId.current !== id) return
        setResult(data)
        if (directLookup) setActiveNovel(data.results[0] ?? null)
        setLoading(false)
      })
      .catch((error: unknown) => {
        if (requestId.current !== id) return
        setResult(null)
        setSearchError(error instanceof Error ? error.message : '检索失败')
        setLoading(false)
      })
    return () => {
      requestId.current += 1
    }
  }, [keyword, source, status, showNovel, attempt, directLookup])

  const idle = IS_LIVE && !keyword.trim()

  const results = result?.results ?? []
  const selectedSourceLabel = useMemo(
    () => sourceFilters.find((item) => item.id === source)?.label ?? '全部书源',
    [source, sourceFilters],
  )

  const submit = (value?: string) => {
    const query = (value ?? input).trim()
    setInput(query)
    const next = new URLSearchParams(params)
    if (query) next.set('q', query)
    else next.delete('q')
    if (query === keyword) setAttempt((value) => value + 1)
    setParams(next, { replace: query === keyword })
  }

  const reset = () => {
    setSource('all')
    setStatus('all')
    submit('')
  }

  return (
    <div>
      <PageHeader
        eyebrow="Find your next story"
        title={
          <span>
            搜索发现 <span className="text-[14px] font-medium text-ink-muted">/ 多书源检索</span>
          </span>
        }
        description={
          IS_LIVE
            ? '搜索已配置的轻小说书源和 Suwayomi 漫画源。可按类型筛选，并在详情页选择要下载的卷或章节。'
            : '搜索轻小说和漫画样例，体验书源筛选与下载流程。'
        }
        actions={
          <>
            <Badge tone={IS_LIVE ? 'green' : 'amber'} className="h-7 px-3">
              {DEMO.label}
            </Badge>
            {IS_LIVE && showNovel && <Button variant="secondary" size="sm" icon={<Link2 className="h-3.5 w-3.5" />} onClick={() => {
              searchInput.current?.focus()
              searchInput.current?.select()
            }}>
              URL 直达
            </Button>}
          </>
        }
      />

      <MediaFilterTabs />

      <Card className="relative overflow-hidden rounded-[22px] border-accent-line studio-banner px-5 py-5 sm:px-7 sm:py-6">
        <div className="pointer-events-none absolute right-0 top-0 h-full w-[280px] grid-dots opacity-30 [mask-image:linear-gradient(to_left,black,transparent)]" />
        <div className="relative">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="flex h-[52px] flex-1 items-center gap-3 rounded-full bg-surface px-5 shadow-[0_14px_34px_-24px_rgba(72,52,150,0.55)] ring-1 ring-accent-line">
              <Search className="h-[17px] w-[17px] shrink-0 text-ink-muted" strokeWidth={1.8} />
              <input
                ref={searchInput}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => event.key === 'Enter' && !event.nativeEvent.isComposing && submit()}
                placeholder={type === 'manga' ? '输入漫画标题…' : IS_LIVE ? '输入标题、作者或粘贴轻小说详情链接…' : '输入标题、作者或关键词…'}
                aria-label="搜索作品"
                className="h-full min-w-0 flex-1 bg-transparent text-[13px] text-ink placeholder:text-ink-muted focus:outline-none"
              />
              {input && (
                <button type="button" aria-label="清空" onClick={() => setInput('')} className="text-ink-muted hover:text-accent">
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <button
              type="button"
              onClick={() => submit()}
              className="h-[48px] shrink-0 rounded-full bg-[linear-gradient(95deg,#8B6BF0,#7E5EE9_55%,#6C4AD9)] px-8 text-[12.5px] font-semibold text-white shadow-[0_12px_26px_-14px_rgba(108,74,217,0.95)] transition hover:brightness-105 active:scale-[0.99]"
            >
              搜索书籍
            </button>
          </div>

          {showNovel && <div className="mt-3.5 flex flex-wrap items-center gap-2">
            <span className="text-[10px] font-medium uppercase tracking-[0.18em] text-ink-muted">{IS_LIVE ? '示例关键词' : '热门'}</span>
            {hotKeywords.map((tag) => (
              <button
                key={tag}
                type="button"
                onClick={() => submit(tag)}
                className="rounded-full border border-white/70 bg-surface/55 px-2.5 py-1 text-[10.5px] text-ink-soft backdrop-blur-sm transition hover:border-accent-line hover:bg-surface hover:text-accent"
              >
                {tag}
              </button>
            ))}
          </div>}
        </div>
      </Card>

      {showNovel && (
        <section className="mt-5" aria-label="轻小说搜索结果">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-1 inline-flex items-center gap-1.5 text-[10.5px] text-ink-muted">
                <SlidersHorizontal className="h-3 w-3" />
                轻小说书源
              </span>
              {sourceFilters.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSource(item.id)}
                  className={cn(
                    'h-8 rounded-full border px-3.5 text-[11px] transition',
                    source === item.id
                      ? 'border-accent-line bg-accent-soft font-semibold text-accent'
                      : 'border-line bg-surface text-ink-soft hover:border-accent-line hover:text-accent',
                  )}
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[10.5px] text-ink-muted">状态</span>
              <div className="inline-flex rounded-full border border-line bg-surface p-1">
                {statusFilters.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setStatus(item.id)}
                    className={cn(
                      'h-7 rounded-full px-3 text-[11px] transition',
                      status === item.id ? 'bg-accent-soft font-semibold text-accent' : 'text-ink-soft hover:text-accent',
                    )}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
              {(keyword || source !== 'all' || status !== 'all') && (
                <button
                  type="button"
                  onClick={reset}
                  className="h-7 rounded-full px-2.5 text-[10.5px] text-ink-muted transition hover:bg-accent-soft hover:text-accent"
                >
                  重置筛选
                </button>
              )}
            </div>
          </div>

          <div className="mt-5 flex items-center justify-between gap-3 border-t border-line pt-4">
            <div className="flex items-center gap-2 text-[11px] text-ink-soft">
              {loading ? (
                <>
                  <Spinner className="h-3 w-3" />
                  {directLookup ? '正在打开作品…' : `正在检索 ${selectedSourceLabel}…`}
                </>
              ) : idle ? (
                <span>输入关键词开始检索</span>
              ) : directLookup ? (
                <span>{searchError ? '无法打开作品链接' : '已打开作品链接'}</span>
              ) : (
                <>
                  找到 <span className="font-semibold text-accent">{result?.total ?? 0}</span> 本相关作品
                  {keyword && <span className="text-ink-muted">· 关键词「{keyword}」</span>}
                  <span className="text-ink-muted">· {selectedSourceLabel}</span>
                </>
              )}
            </div>
            {!directLookup && <span className="hidden items-center gap-1 text-[10px] text-ink-muted sm:flex">
              <Info className="h-3 w-3" />
              {IS_LIVE ? '结果按相关度排序 · 来自插件书源与本地索引' : '结果按相关度排序 · Mock 数据'}
            </span>}
          </div>

          {searchError ? (
            <Card className="mt-4">
              <EmptyState
                icon={<Info className="h-6 w-6" />}
                title="检索失败"
                description={searchError}
                action={<Button variant="soft" size="sm" onClick={() => submit(keyword)}>重试</Button>}
              />
            </Card>
          ) : loading ? (
            <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {Array.from({ length: 8 }).map((_, index) => (
                <div key={index} className="rounded-[14px] border border-line bg-surface p-1.5">
                  <div className="skeleton aspect-[3/4] w-full rounded-[10px]" />
                  <div className="space-y-2 px-1.5 py-3">
                    <div className="skeleton h-3 w-3/4 rounded-full" />
                    <div className="skeleton h-2 w-1/2 rounded-full" />
                    <div className="skeleton h-2 w-full rounded-full" />
                  </div>
                </div>
              ))}
            </div>
          ) : results.length > 0 ? (
            <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {results.map((novel) => (
                <NovelCard key={novel.id} novel={novel} onOpen={setActiveNovel} />
              ))}
            </div>
          ) : (
            <Card className="mt-4">
              <EmptyState
                icon={<BookMarked className="h-6 w-6" />}
                title={idle ? '输入关键词开始检索' : '没有找到匹配的作品'}
                description={
                  idle
                    ? '首页与书库只展示已正式入库的 EPUB；搜索可发现候选书目，下载完成后才会入库。'
                    : IS_LIVE
                      ? '当前书源没有命中。知道该作品的详情链接时，可粘贴链接直接打开。'
                      : '试试更短的关键词，或切换书源与状态筛选。演示库仅包含 8 本样例小说。'
                }
                action={
                  idle ? undefined : (
                    <Button variant="soft" size="sm" onClick={reset}>
                      清空筛选条件
                    </Button>
                  )
                }
              />
            </Card>
          )}

          {result?.degradedSources?.length ? (
            <div className="mt-4 flex items-start gap-2 rounded-[12px] border border-caution-line bg-caution-soft px-4 py-3 text-[10.5px] leading-relaxed text-caution">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{result.degradedSources.join('；')}。降级书源的结果可能不完整。</span>
            </div>
          ) : null}

          <NovelDetailDialog
            novel={activeNovel}
            onClose={() => setActiveNovel(null)}
            onDownloaded={(title) =>
              toast({ tone: 'success', title: `已加入下载队列：${title}`, description: '前往「下载任务」查看实时进度。' })
            }
          />
        </section>
      )}

      {type !== 'novel' && (!showNovel || !directLookup) &&
        <MangaSearchResults keyword={keyword} attempt={attempt} />}
    </div>
  )
}
