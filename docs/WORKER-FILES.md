# 本次升级文件清单

[回到部署和回滚说明](WORKER.md)

以下清单记录各阶段交付包相对本地隔离版的变化。GitHub 同步以 `d02b3e2` 为基准，另包含 Studio 详情链接直达和搜索回退修复。仓库保留插件构建产物，Web 前端按项目约定从源码构建。文档和配置使用示例路径。

## 2026-12-19 缺章修复与百科 WebUI

对比上一份 442 文件的日系书源包，新增 10 个，修改 26 个。生产使用范围见[部署和回退](WORKER-FILL.md)。

- 新增 worker/novel_repair.py、worker/studio_source.py、worker/test_fill.py、src/sources/lnovel.ts 以及 dist/sources/lnovel 的 .js、.js.map、.d.ts，另增 scripts/verify-chapter-repair.py、docs/WORKER-FILL.md、docs/compat-studio-20261122.patch。
- 修改 worker 下的 novel.py、service.py、ledger.py、check_jp_sources.py，另有 docker-compose.worker.yml 与 worker.env.example。
- 修改 src 下 search.ts、core/bridge.ts、core/library.ts、sources/registry.ts，以及 dist 下对应的 4 个 JS 和 4 份 source map。另改 server/mapping.mjs、test/unit/search.test.ts、scripts/verify-jp-dsh.mjs。
- 更新 README.md、docs/WORKER.md、docs/WORKER-JP.md、docs/WORKER-NOVEL.md、docs/WORKER-FILES.md。未删除原文件。

## 日系简中译本与 Studio 搜索增量

以下相对上一份 437 文件的轻小说源包统计。新增 5 个文件，修改 17 个，未删除。运行版本、验证和回退见[日系书源记录](WORKER-JP.md)。

- 新增 `worker/bili_index.py`、`worker/check_jp_sources.py`、`worker/test_jp_sources.py`、`scripts/verify-jp-dsh.mjs`、`docs/WORKER-JP.md`。
- 修改 `worker/novel.py`、`worker/ledger.py`、`worker/service.py`、`worker/test_novel_sources.py`、`worker/requirements.in`、`worker/requirements.lock`、`docker-compose.worker.yml`、`worker.env.example`。
- 修改 `src/search.ts`、`dist/search.js`、`dist/search.js.map`、`test/unit/search.test.ts`。Studio 部署目录仅替换 `dist/search.js`。新增单独的公共索引目录，DSH 安装目录与数据库未改动。
- 修改 `README.md`、`THIRD_PARTY_NOTICES.md`、`docs/WORKER.md`、`docs/WORKER-FILES.md`、`docs/WORKER-NOVEL.md`。
- 后续列表保留各阶段历史范围。交付包不含运行时书目、构建下载缓存、实测书籍、机器专用发布与回滚目录。

## 2026-12-15 轻小说书源增量

- 当时镜像 `novel-manga-library-worker:sources-20261215`，ID 为 `sha256:9f957050d74c8d8cc6cb700762dbb5f84e0a3aebcdda9eddb7afe84b4d237699`。NAS 的 15 个 Python 文件已比对容器内摘要。Studio、DSH 和 Compose 服务定义保持不变。
- 修改 `worker/novel.py`、`worker/ledger.py`、`worker/novel_policy.py`、`worker.env.example`。新增 `worker/novel_sources.py`、`worker/test_novel_sources.py`、`worker/check_public_sources.py`。
- 文档更新 `docs/WORKER.md`、`docs/WORKER-NOVEL.md`、`docs/WORKER-FILES.md`。无需数据库迁移。没有引入新依赖。
- 飞牛项目下 `sources-20261215/` 保留候选版本、激活脚本和验证日志，`rollback-sources-20261215/` 保存改动前源码、环境配置、摘要和回退脚本。两者均为机器专用，未打进交付包。保留目录供脚本核对版本。

## 初版飞牛上线范围

- Studio 部署目录 /srv/library/studio。仅更新 server/bangumi-komga.mjs 和 docker/bangumikomga/studio.py。
- DSH 容器的 /data/dsh/profiles/web/node_modules/dsh-plugin-lightnovel。替换 dist/index.js，新增 dist/tools/library-worker.js。另在 /data/dsh 增加 library-worker.url。任务密钥仍由现有文件提供。
- 新建 /srv/library/library-worker 独立项目，包含 Compose、路径配置、Worker 代码、测试、依赖、部署脚本及文档。state、cache、config 与 rollback-20261214 在 NAS 单独保存。原书库、旧数据库与原归档脚本均未执行覆盖或迁移。
- 初版镜像 ID 为 sha256:6311985b0df0de35112ef6a4d04a2da95b119a986844e08750930c0737008c08。下列四个文件已经与线上执行版本核对。

| 路径 | SHA-256 |
| --- | --- |
| `server/bangumi-komga.mjs` | `4fcc7bb5f81c746700acf49fe474cecaae6d71ba7202105cc8f9595bb9d57b38` |
| `docker/bangumikomga/studio.py` | `b481b41807d4f96e13d9b05874be44e8371efd78c5c59995243d7dc5d6fd7e55` |
| `dist/index.js` | `e9b9957bdd5131da46101b72c03f9b5ba4a5e9b23f8caea378f4bdc9f7e2b98b` |
| `dist/tools/library-worker.js` | `cd8d1190d414cbcd5dffe9949a12290e1eea004f667951bfe8284f8424e58493` |

## 修改文件（9）

- `.dockerignore`
- `.gitignore`
- `README.md`
- `dist/index.js`
- `dist/index.js.map`
- `docker/bangumikomga/studio.py`
- `server/bangumi-komga.mjs`
- `src/index.ts`
- `test/unit/bangumi-komga.test.ts`

## 新增文件（37，含构建产物）

- `dist/tools/library-worker.d.ts`
- `dist/tools/library-worker.js`
- `dist/tools/library-worker.js.map`
- `docker-compose.worker.yml`
- `docs/WORKER-DSH.md`
- `docs/WORKER-FILES.md`
- `docs/WORKER-MANGA.md`
- `docs/WORKER-NOVEL.md`
- `docs/WORKER.md`
- `scripts/activate-nas.sh`
- `scripts/prepare-worker.sh`
- `scripts/verify-worker-dsh.mjs`
- `scripts/verify-worker-flow.mjs`
- `scripts/verify-worker-flow.py`
- `src/tools/library-worker.ts`
- `test/integration/dsh-worker.test.ts`
- `web/dist/assets/index-CG07akK9.js`
- `web/dist/assets/index-DvyjqWIu.css`
- `web/dist/favicon.svg`
- `web/dist/fonts/InterVariable.woff2`
- `web/dist/index.html`
- `worker.env.example`
- `worker/Dockerfile`
- `worker/archive.py`
- `worker/catalog.py`
- `worker/ledger.py`
- `worker/manga.py`
- `worker/novel.py`
- `worker/novel_policy.py`
- `worker/requirements.in`
- `worker/requirements.lock`
- `worker/service.py`
- `worker/test_ledger.py`
- `worker/test_manga.py`
- `worker/test_novel.py`
- `worker/test_volumes.py`
- `worker/volumes.py`

## 验证方法

- 在项目根目录安装锁定的 npm 依赖后，执行 npm run typecheck、npm run build、npm test。离线下载测试需要指向本机可执行的 LN_DART_BINARY。Web 子项目也需安装依赖，执行 npm --prefix web run typecheck 和 VITE_API_MODE=live npm --prefix web run build，再运行 node scripts/verify-web-api.mjs。
- 在飞牛项目目录执行下方命令，使用无外网、无正式库挂载的临时容器，启用真实漫画 CLI 本地回环测试。

```sh
docker run --rm --network none --read-only --tmpfs /tmp:rw,size=96m \
  -e MIN_FREE_MIB=0 -e MANGA_TEST_LOCAL=1 -e MANGA_BIN=/engines/manga/manga-downloader \
  --cap-drop ALL --memory 1080m --cpus 1 \
  novel-manga-library-worker:20261214 python -m unittest discover
```

- 八工具隔离串联测试在有 Node 24、npm 依赖和 Python 3.12 的开发机运行。先安装 worker/requirements.in，令 PYTHONPATH 指向 novel-downloader v1.43.0 解压目录中的 src。随后运行 python3 scripts/verify-worker-flow.py。使用回环服务与一次性数据目录，不访问正式书库。
- 生产只读测试脚本为 scripts/verify-worker-dsh.mjs。具体命令见 [运维说明](WORKER.md)。该脚本会读取真实书库计数和一个 Bangumi 系列，不能用离线样本测试代替。
