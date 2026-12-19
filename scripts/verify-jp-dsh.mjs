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
  const search=async args=>{
    const result = await ctx.tools.execute({calls:[{type:'tool-call',id:'lookup_'+Math.random().toString(36).slice(2),name:'search_media',arguments:JSON.stringify({kind:'novel',...args})}], signal:AbortSignal.timeout(125000)})
    const obj=result.results[0]?.result?.value
    assert.ok(obj?.worker?.ok,obj?.worker?.error?.code||'search failed')
    return obj
  }
  const found=await search({query:'安达与岛村'})
  const bili=found.worker.results.find(x=>x.source==='bilinovel'&&x.sourceId==='2059')
  const alt=found.worker.results.find(x=>x.source==='lnovel'&&x.sourceId==='1697')
  console.log('DSH keyword',Boolean(bili),Boolean(alt),'Studio',found.studio?.ok,found.studio?.results?.length,'matched',found.studio?.bangumi?.id)
  assert.ok(bili && bili.engine==='bnp')
  assert.ok(alt && alt.engine==='novel','lnovel:1697 unavailable')
  assert.ok(found.studio?.ok)
  for (const r of [bili,alt].filter(Boolean)){
    const {worker}=await search({engine:r.engine,url:r.url})
    console.log('DSH',worker.source,worker.title,worker.volumeCount,worker.chapterCount,worker.chapters.length,worker.unlinked?.length)
    assert.equal(worker.sourceId,r.sourceId)
    assert.ok(worker.candidateCount>0)
    if (r===bili) {
      assert.ok(worker.chapters.some(v=>v.volume==='17'))
      for (const n of ['3','5','8','10','12','15']) assert.ok(worker.chapters.some(v=>v.volume===n))
      console.log('Bili navigation',worker.navigation?.length,'unresolved volumes',worker.unlinked?.length)
    }
  }
  const merged=await studioJob('/api/novels',{query:{query:'安達與島村'}})
  for(const id of ['bilinovel:2059','lnovel:1697']) assert.ok(merged.results.some(x=>x.id===id))
  const {results}=await studioJob('/api/novels',{query:{query:'刀剑神域',sources:'bilinovel'}})
  assert.equal(results[0]?.id,'bilinovel:1667')
  const catalog=await studioJob('/api/novel-catalog',{query:{bookId:'bilinovel:2059',mode:'volumes'}})
  console.log("Studio volumes",catalog.volumes?.length,catalog.novel?.title)
  assert.ok(catalog.volumes?.length>0)
} finally {
  await fiber?.dispose?.()
  await ctx.dispose?.()
  await rm(tmp,{recursive:true,force:true})
}
