// Only launched by verify-worker-flow.py against its disposable local Worker.
import { Context } from '@deepseek-ai/cordis'
import SystemPrompt from '@deepseek-ai/dsh-system-prompt'
import ToolRuntime from '@deepseek-ai/dsh-tools'
import * as Executor from '@deepseek-ai/dsh-tool-executor-native'
import { createServer } from 'node:http'
import { setTimeout as wait } from 'node:timers/promises'
import { readFile } from 'node:fs/promises'
import assert from 'node:assert/strict'
import * as plugin from '../dist/index.js'

assert.match(process.env.LN_WORKER_URL, /^http:\/\/127\.0\.0\.1:\d+$/)
const token = await readFile(process.env.LN_STUDIO_JOB_TOKEN_FILE, 'utf8')
const studio = createServer((req, res) => {
  const path = new URL(req.url, 'http://localhost')
  if (path.pathname !== '/api/bangumi/title' || path.searchParams.get('subjectId') !== '23'
      || req.headers.authorization !== 'Bearer ' + token) return res.writeHead(403).end()
  res.setHeader('content-type', 'application/json')
  res.end(JSON.stringify({ subject: { id: 23, title: '星星', originalTitle: '星々', aliases: [] } }))
})
await new Promise(resolve => studio.listen(0,'127.0.0.1',resolve))
process.env.LN_STUDIO_READ_URL = 'http://127.0.0.1:' + studio.address().port
const ctx = new Context()
const tools = new Set()
let i = 0, fiber
async function call(name, args) {
  const batch = await ctx.tools.execute({
    calls:[{type:'tool-call',id:'test_'+ ++i,name,arguments:JSON.stringify(args)}],
    signal:AbortSignal.timeout(8000),
  })
  const out = batch.results[0]?.result?.value
  assert.equal(out?.ok,true,JSON.stringify(out))
  tools.add(name)
  return out
}
async function complete(jobId) {
  assert.ok(jobId)
  for (let attempt=0; attempt<60; attempt++) {
    const {jobs:[job]} = await call('get_download_status', {jobId})
    if (job.state === 'completed') return job.progress
    assert.ok(['queued','running'].includes(job.state), JSON.stringify(job))
    await wait(100)
  }
  assert.fail('Worker timed out')
}
try {
  await ctx.plugin(SystemPrompt)
  await ctx.plugin(ToolRuntime)
  await ctx.plugin(Executor)
  fiber = ctx.plugin(plugin, {dataDir:process.env.HOME, enabledSources:['fixture'],offlineOnly:true})
  await fiber.await?.()
  const src = {kind:'novel',url:'https://www.linovel.net/book/23.html',engine:'novel'}
  const {worker} = await call('search_media',src)
  const args = {...src,title:worker.title,subjectId:'23'}
  const {subscriptionId} = await call('add_subscription',{...args,paused:true})
  assert.ok(subscriptionId)
  const id = {subscriptionId}
  const result = await call('download_chapter',{...id,chapter:worker.chapters[0].key})
  assert.equal(await complete(result.jobId),1)
  const {artifacts,subscriptions} = await call('get_library_status',id)
  assert.equal(subscriptions[0].metadata.originalTitle,'星々')
  const verified = await call('verify_archive',{artifactId:artifacts[0].artifactId})
  assert.equal(verified.verified,true)
  assert.equal(verified.images,2)
  const preview = await call('repair_source',{...id,url:src.url.replace('23.html','24.html')})
  assert.equal(preview.confirmRequired,true)
  await call('add_subscription',{...args,paused:false})
  assert.equal(await complete((await call('update_library',id)).jobIds[0]),0)
  assert.equal(tools.size,8)
  console.log('PASS', [...tools].join(' '))
} finally {
  studio.close()
  await fiber?.dispose?.()
  await ctx.dispose?.()
}
