// Run with node --input-type=module on stdin inside DSH's own installation.
import { Context } from '@deepseek-ai/cordis'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import * as Executor from '@deepseek-ai/dsh-tool-executor-native'
import { mkdtemp, rm } from 'node:fs/promises'
import assert from 'node:assert/strict'

const root = '/data/dsh/profiles/web/node_modules/dsh-plugin-lightnovel'
const tmp = await mkdtemp('/tmp/worker-check-')
const ctx = new Context()
let fiber
try {
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  await ctx.plugin(Executor)
  const plugin = await import(root + '/dist/index.js')
  fiber = ctx.plugin(plugin, {
    dataDir: tmp, libraryDir: tmp + '/library', fixturesDir: root + '/test/fixtures',
    offlineOnly: true, enabledSources: ['fixture'], maxConcurrentDownloads: 1, logLevel: 'error',
  })
  await fiber.await?.()
  const names = ctx.tools.schemas().map(t => t.name)
  const expected = ['search_media','add_subscription','update_library','download_chapter',
    'repair_source','verify_archive','get_library_status','get_download_status',
    'novel_search','novel_tasks','manga_search','manga_tasks']
  for (const name of expected) assert.ok(names.includes(name), name)
  console.log('registered', expected.join(' '))
  for (const name of ['get_library_status','get_download_status']) {
    const batch = await ctx.tools.execute({
      calls:[{type:'tool-call',id:'check_'+name,name,arguments:'{}'}],
      signal:new AbortController().signal,
    })
    const out = batch.results[0]?.result?.value
    assert.ok(out?.ok, out?.error?.code || 'worker call failed')
    console.log(name, out.counts || out.jobs.length)
  }
  const {studioJob} = await import(root + '/server/studio-jobs.mjs')
  const jobs = await studioJob('/api/tasks')
  const manga = await studioJob('/api/manga/downloads')
  console.log('Studio history',jobs.length, manga.history.length,'queue',manga.queue.length)
  const {subject}=await studioJob('/api/bangumi/title',{query:{kind:'manga',subjectId:'143597'}})
  assert.equal(subject.id,143597)
  console.log('Bangumi', subject.title, subject.originalTitle, subject.aliases?.length)
} finally {
  await fiber?.dispose?.()
  await ctx.dispose?.()
  await rm(tmp,{recursive:true,force:true})
}
