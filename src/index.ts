import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Context } from '@deepseek-ai/cordis'
import { resolveConfig } from './config.js'
import type { Config, ResolvedConfig } from './config.js'
import { PluginRuntime } from './runtime.js'
import { createLogger } from './util/logger.js'
import type { LogLevel } from './util/logger.js'
import { registerNovelSearch } from './tools/novel-search.js'
import { registerNovelDetails } from './tools/novel-details.js'
import { registerNovelVolumes } from './tools/novel-volumes.js'
import { registerNovelDownload } from './tools/novel-download.js'
import { registerNovelTasks } from './tools/novel-tasks.js'
import { registerNovelLibrary } from './tools/novel-library.js'
import { registerBangumiKomga } from './tools/bangumi-komga.js'
import { registerLibraryWorker } from './tools/library-worker.js'
import { registerMangaTools } from './tools/manga.js'
import { studioDelegated } from '../server/studio-jobs.mjs'

/**
 * DeepSeek Harness / Cordis native plugin.
 *
 * The Cordis loader reads the `Config` schema (Standard Schema / Schemastery),
 * validates the patch row's config, then calls `apply(ctx, config)`. Everything
 * the plugin owns is created inside `apply` and released through `ctx.effect`,
 * so unloading / HMR leaves no timers, child processes or tool registrations.
 */
export const name = 'dsh-plugin-lightnovel'
export const inject = ['tools']

// `Config` is a merged declaration in config.ts (interface + Schemastery schema);
// re-exporting it gives Cordis the schema value and consumers the type.
export { Config, resolveConfig } from './config.js'
export type { ResolvedConfig } from './config.js'

const packageRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

/** Derive the fully-resolved config once, shared by tests and apply(). */
export function resolve(config: Config): ResolvedConfig {
  return resolveConfig(config, packageRoot, os.homedir())
}

export function apply(ctx: Context, config: Config): void {
  const resolved = resolve(config)
  const logger = createLogger(
    resolved.logsDir,
    (resolved.logLevel as LogLevel) ?? 'info',
    process.env.LN_LOG_ECHO === 'true',
  )
  const runtime = new PluginRuntime(resolved, logger)

  // Eager, non-blocking initialisation. Tools also await runtime.ready(), so a
  // slow probe never blocks tool registration and a failure is retryable.
  if (!studioDelegated()) {
    void runtime.init().catch((error) => {
      logger.error('plugin', 'init_failed', { error: String(error) })
    })
  }

  // Native tool registrations are auto-tracked by Cordis and removed on unload.
  registerNovelSearch(ctx, runtime)
  registerNovelDetails(ctx, runtime)
  registerNovelVolumes(ctx, runtime)
  registerNovelDownload(ctx, runtime)
  registerNovelTasks(ctx, runtime)
  registerNovelLibrary(ctx, runtime)

  registerMangaTools(ctx, runtime)
  registerBangumiKomga(ctx, runtime)
  const workerTools = registerLibraryWorker(ctx, runtime)

  // Reverse-order disposer; async disposers are awaited by the fiber.
  ctx.effect(() => () => runtime.dispose())

  logger.info('plugin', 'applied', {
    name,
    tools: [
      ...workerTools,
      'novel_search', 'novel_details', 'novel_volumes', 'novel_download', 'novel_tasks', 'novel_library',
      'manga_search', 'manga_details', 'manga_chapters', 'manga_download', 'manga_tasks', 'manga_library', 'manga_sources', 'manga_subscribe',
      'manga_komga_status', 'manga_komga_download', 'manga_volume_catalog', 'studio_read', 'komga_bangumi_metadata',
    ],
    sources: resolved.enabledSources,
    searchMode: resolved.searchMode,
    offlineOnly: resolved.offlineOnly,
    executor: studioDelegated() ? 'studio' : 'local',
  })
}
