# 飞牛书库升级交付与运维

2026-12-19 复核。独立 Worker、Studio 元数据补充和 DSH 八个工具均已在飞牛运行。历史记录仍由 Studio 管理，Worker 从空订阅表开始。没有迁移旧库，没有自动订阅任何作品，也没有下载真实站点的正文或图片到正式书库。

当前 Worker 版本为 `fill-20261219`。最新[哔哩缺章、百科 WebUI、验证和回退](WORKER-FILL.md)。Studio 与 DSH 均可查哔哩和轻小说百科。另见[首版索引](WORKER-JP.md)和[其他来源](WORKER-NOVEL.md)。

## 第一次使用

打开新的 DSH 对话。可以直接发送下面这段话，先查目录，不产生下载。

> 用 get_library_status 和 get_download_status 查新书库状态。再用 search_media 搜索轻小说《魔王》，列出标题、作者、来源、链接和可用目录，遇到重名先让我选。先不要订阅或下载。

漫画可直接提供受支持的作品页。选定有权下载的版本后，建议先让 DSH 创建暂停的订阅，只取一话或一卷。检查成品路径后再开追更。

> 请核对我选中的来源和 Bangumi 系列，用正式中文名创建暂停的订阅。只下载我指定的那一话或那一卷。下载完成后，用 verify_archive 校验文件，并告诉我书库里的相对路径、页数或图片数、缺章提示和任务状态。

**首次启用未暂停的订阅会尝试补齐整部作品。** 重复调用 add_subscription，使用同一 URL、格式、正式标题和条目 ID，再传 paused=false 与 intervalHours 即可恢复追更或调整间隔。要立即检查某本书，明确指定订阅 ID 调用 update_library。暂停时，已排队的任务会取消，正在运行的外部进程可能继续到下一次检查。暂停的订阅仍可主动指定单章。

[八个工具的参数和用例](WORKER-DSH.md) · [漫画来源与分卷](WORKER-MANGA.md) · [轻小说引擎](WORKER-NOVEL.md) · [文件清单](WORKER-FILES.md)

## 数据怎么走

| 环节 | 实际职责 |
| --- | --- |
| 原有 Studio WebUI | 保留原下载、历史、登录、刮削设置、Suwayomi 与 Komga 流程。新增调度入口在 DSH。新任务不写回旧任务列表。 |
| DSH 0.2.2-rc.1 | 通过 Studio 查询 Bangumi 系列 ID、正式名称和别名。Agent 负责选源和调度，不能指定 Worker 落盘路径。 |
| 独立 Python 3.12 Worker | 内部 HTTP 仅接入已有 Docker 网络，使用 Bearer 认证。SQLite 保存订阅、作业、来源变更、待发布记录和成品。HTTP 请求与后台消费者分开，串行处理下载。 |
| 漫画 | 按订阅调用官方 Go CLI 列目录，过滤锁定、歧义和已有章节。每批最多 8 话，生成 series.yaml 执行 Library。校验页、补 ComicInfo.xml，有可信卷号时按卷建目录。 |
| 小说 | Python 复用上游解析、EPUB 构建器和章节缓存。Dart 沿用现有 headless 引擎。支持 EPUB 和 UTF-8 TXT。卷目录更新时生成新文件，保留旧版。 |
| 文件保护 | 初始下载只进缓存。发布前在目标卷隐藏目录 .library-staging 再校验，通过硬链接原子新增。目标同名异内容则停止。记录文件摘要，进程中断后先核实已发布文件再恢复。 |
| 旧数据 | 只读查询 Studio 漫画绑定、卷目录和历史记录。历史不是有效文件的保证。遇到未确认的旧合卷、旧小说或同名异版先转人工。不会自动移动旧文件或覆盖旧库。 |

新 Worker 按卷号给单话 CBZ 分目录。Studio 原有的三种模式和核验后合卷流程继续服务原 Suwayomi 任务。新 Worker 不触发旧归档器的自动合卷，也没有主动向 Komga 发起扫描或改写其元数据。文件发布、Komga 收录、阅读进度和刮削结果需分开核对。

## 上游核验和选型

下表为 2026-12-14 经 GitHub Release 清单与对应标签源码核对的版本。核对了 README、许可、容器和调用入口。没有在 NAS 安装第二套书库管理器。

| 上游 | 核验内容 | 采用方式 |
| --- | --- | --- |
| [manga-downloader v28.2.0](https://github.com/elboletaire/manga-downloader/releases/tag/v28.2.0) | AGPL-3.0，[Dockerfile](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/docker/Dockerfile) 与 [Library](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/docs/cli.md#library) | 独立原版 Linux amd64 CLI，运行版本 55525eb。镜像校验压缩包 SHA-256 并保留许可。 |
| [novel-downloader v1.43.0](https://github.com/lingyi-ling/novel-downloader/releases/tag/v1.43.0) | MIT，[容器配置](https://github.com/lingyi-ling/novel-downloader/tree/v1.43.0/packaging)、[REST 路由](https://github.com/lingyi-ling/novel-downloader/blob/v1.43.0/src/novel_downloader/apps/api/routes.py) | 直接载入标签中的 Python 包。复用搜索结果解析、目录与正文解析、EPUB 构建器。未启用上游桌面或 API 服务。 |
| [bili_novel_packer v0.2.52](https://github.com/montaro2017/bili_novel_packer/releases/tag/v0.2.52) | MIT，预发布，未见上游项目级 Dockerfile。原 CLI 为交互式。 | 沿用项目 [0.2.50 定制版](../THIRD_PARTY_NOTICES.md)，只读挂载 NAS 已有 bnp_headless。版本依据项目源码，二进制按实际 pack 输出验证。 |
| [Maki v0.40.0](https://github.com/OrbitMPGH/Maki/releases/tag/v0.40.0) | GPL-3.0，[Compose](https://github.com/OrbitMPGH/Maki/blob/v0.40.0/docs/docker-compose.example.yml)、[SearchController](https://github.com/OrbitMPGH/Maki/blob/v0.40.0/src/Maki.Api/Controllers/SearchController.cs) 提供 GET /api/v1/search/source 等 | 有独立下载调度和书库管理。整包下载超时，改查官方标签文件树与所需原始文件。未引入或运行。 |
| [Uchiyomi v0.111.1](https://github.com/AngeloSha/uchiyomi/releases/tag/v0.111.1) | MPL-2.0，[Compose](https://github.com/AngeloSha/uchiyomi/blob/v0.111.1/docker-compose.yml)、[来源路由](https://github.com/AngeloSha/uchiyomi/blob/v0.111.1/bff/src/routes/sources.ts) 提供 GET /api/sources/search 和 POST /api/sources/fetch | 自带服务和阅读器，来源依赖独立插件。保留当前 Suwayomi 和 Komga，未引入或运行。 |

上游镜像与源站可用性没有逐一实测。外部程序保留各自的许可。本交付包不附带第三方 CLI、镜像、Python 轮子、账号或登录令牌。NAS 留有已校验的构建输入。若计划重新分发镜像，需一并处理对应源码和许可证义务。

## 人工确认与去重

跨源主键为作品类型与 Bangumi 系列 ID。每条订阅保留来源网址、来源 ID 和引擎。中文正式名决定书架目录，原名和别名用于匹配。统一字段还包含作者、插画师、出版社、简介、封面、标签、卷数、章数、连载状态、最近抓取时间和锁定字段。无来源证据的字段可能为空。不会从别名顺序猜测日文原名。

同一系列和格式按漫画话号、小说卷键及内容摘要去重。小说卷键包含卷序、章数和有序章名摘要。章名或分卷规则不同的译本可能无法自动判重。两种导出格式各自保留一份。重复页按图片原始字节判断，不识别重压缩后的视觉重复。

管理员可在部署目录 config/overrides.json 写入人工核对结果。该文件只读挂载，Agent 无写入口。下面仅为示例，不会自动生效。

```json
{
  "manga:123": {
    "aliases": ["确认过的另一译名"],
    "summary": "人工核对后的中文简介",
    "illustrator": "画师姓名",
    "skipKeys": ["1", "2", "2.5"],
    "acceptExisting": false,
    "blocked": false
  }
}
```

- 先核对来源、作品和版本。手工字段优先，别名合并去重。标题和系列 ID 由 Studio 确认。blocked 可阻止发布。
- 对无法自动判断的旧文件，仅在已逐项核对后列出 skipKeys，确认旧目录可共用才将 acceptExisting 设为 true。此操作不允许覆盖文件，也不能解决异版绑定冲突。
- 发生 review 时查看 get_download_status 的 reason 与 get_library_status 的 diagnostics。修正后手动对该订阅执行 update_library。整书任务最近一次进入 review 时，定时器不再反复提交该任务。
- repair_source 默认只预检。用户确认版本一致后才提交 confirm=true。跨引擎需新建订阅。旧 baozimh.org 仍走原 Suwayomi，未自动替换域名。

## 飞牛运维示例

以下命令假设项目部署在 `/srv/library/library-worker`。首次部署请将 [配置模板](../worker.env.example) 复制为 `worker.env`，按实际挂载、用户组及网络修改。不要覆盖已有配置。各阶段的回退命令依赖部署时在本机生成的备份和脚本，仓库不包含这些私有目录。

```sh
cd /srv/library/library-worker
docker compose --env-file worker.env -f docker-compose.worker.yml ps
docker compose --env-file worker.env -f docker-compose.worker.yml logs --tail 60
docker exec -i -w /usr/local/lib/node_modules/@deepseek-ai/dsh deepseek-harness node --input-type=module < scripts/verify-worker-dsh.mjs
```

- 持久化目录为 state、cache、config。独立数据库为 state/worker.sqlite3，启用 WAL。做备份时使用 SQLite 的在线备份接口，或暂停 Worker 后备份完整 state 目录。不要用历史快照覆盖在线库。
- 漫画、轻小说分别映射到 /srv/library/media/漫画、/srv/library/media/轻小说。进程使用 1001:1001 和与旧归档器相同的附加组 1000。未改共享目录权限。
- 默认每 12 小时检查，可设 1 至 720 小时。单任务串行，漫画每话最多 2 页同时下载。Worker 临时失败按 90、360、1440 秒重试，首次加重试共最多 4 次。按已成功的作品条目恢复，不提供图片字节级续传。
- 空间不足 8192 MiB 时停止新工作并重试。空间检查发生在任务、批次和发布边界，无法为外部进程预留全部空间。限制 1 CPU、1280 MiB、128 个进程，日志 4 份各 8 MiB。健康检查每 30 秒，进程异常退出自动拉起。没有对外发布端口。
- Worker 使用 DSH 内部网络和只读 Studio 任务密钥文件，地址由 DSH 的 library-worker.url 提供。只把密钥文件路径写入部署配置。新安装建议配置独立 Worker 密钥，两个容器必须读取同一份 Worker 凭据。
- 状态接口显示最近 40 条作业和 150 条成品。时间为 Unix 秒，容器日志默认 UTC。旧任务仍查 novel_tasks、manga_tasks 和 Studio。重装 DSH 插件可能替换本次部署的 dist 文件，重装后请重新检查工具注册。

## 重建与回退

当前生产机已经完成启用，无需重跑激活脚本。仅重建 Worker 时先确认没有正在执行的任务，保留旧镜像。其他主机须先按 [原部署说明](DEPLOY-NAS.md) 准备 Studio、DSH、可执行的 Linux x86-64 Dart runner，以及正确的挂载、用户组与内部网络。

1. 在有 Python 3.12、pip、curl 和 Bash 的构建机执行 bash scripts/prepare-worker.sh。该脚本下载两份校验过的上游压缩包和 27 个固定哈希的 Linux 轮子。将 worker/assets 和源代码一起放到部署目录。需预先具备 python:3.12-slim-bookworm 基础镜像。
2. 首次安装按实际环境填写 worker.env，按[共享索引说明](WORKER-JP.md)配置 BILI_INDEX_HOST，创建 state、cache、config 并让运行账号能访问。运行 docker compose --env-file worker.env -f docker-compose.worker.yml config -q，随后执行同一命令前缀的 build 和 up -d --wait。仅对本项目操作。
3. `scripts/activate-nas.sh` 仅供匹配旧版本的主机使用，需先导出 `STUDIO_LIVE_DIR` 和 `DSH_DATA_DIR` 两个绝对目录路径。脚本依赖旧文件摘要、挂载和进程名，一次性安装前会检查空闲、备份并逐个重启。其他机器请按 [DSH 接入说明](WORKER-DSH.md) 安装完整插件包。不要把本源码目录整体覆盖到原 NAS 项目。

**先撤回本次补章和百科接入** 请按[最新回退说明](WORKER-FILL.md#部署与回退)恢复到 jp-20261215。

**继续回退日系书源与网页排序** 请先执行[最新回退步骤](WORKER-JP.md#回退)，回到 `sources-20261215` 后再按需继续。不要跨版本直接执行旧脚本。

**继续回退 17K 和 SF 的书源增量** 时，先确认队列空闲、没有依赖 17K 的活动订阅。以下脚本比对摘要后恢复 Worker 的上一版源码、配置及 20261214 镜像，保留 SQLite、缓存与成品。已做语法检查并校验备份，未触发正式回退。

```sh
cd /srv/library/library-worker
bash rollback-sources-20261215/rollback.sh
```

**完全退出本次升级** 时，先确认新旧任务和共享机器人均空闲，停止新增调度，再还原两个 Studio 文件和 DSH 入口。下面的回退会短暂中断 Studio 和 DSH。不会删除缓存、数据库或媒体。

```sh
cd /srv/library/library-worker
docker compose --env-file worker.env -f docker-compose.worker.yml stop library-worker
bash scripts/activate-nas.sh rollback
```

回退根为 rollback-20261214，包含旧 index.js、bangumi-komga.mjs、studio.py 和仅用于上次重试修正的 before-identity-retry.mjs。若在线代码已被后续版本改变，脚本会拒绝覆盖，先核对文件差异。回退后检查 Studio、DSH、原工具、小说历史和漫画队列。回退脚本已通过语法检查，备份已比对摘要，未主动触发生产回退。

## 验收证据与限制

[日系简中译本最新验收](WORKER-JP.md)记录了 196 项插件测试、51 项容器测试、网页检索和真实分卷下载。下表保留上一版的验收记录。

| 验收层 | 结果 |
| --- | --- |
| 本地项目 | npm 类型检查、插件构建、Web 类型检查及 Live 构建成功。最终 Vitest 28 个文件、191 项通过。离线 Studio API 51/51。旧归档器 18 项通过。 |
| 飞牛容器 | Linux amd64 书源镜像内 46/46 通过。含原版 Go CLI 在本地样本站的 YAML、单话 CBZ、重复调用，解析器和 EPUB/TXT、定时重试、旧目录保护、重复页、断电窗口模拟。15 个 Python 文件与本地 SHA-256 一致。 |
| 联合测试 | 在 Mac 临时目录启动真实 Worker HTTP、SQLite、DSH 原生执行器。Studio 和网页源用受控样本。8 个工具均调用成功，生成 1 个带两张图片的 EPUB，二次更新新增 0 个。错误的换源书号被拒绝。服务已关闭。 |
| 真实 NAS | Worker 和 Studio healthy，DSH HTTP 302 返回登录入口。真实 DSH 插件日志出现全部 8 个新工具，原生执行器读取新书库和队列。Studio 原有小说任务和漫画记录可读，漫画队列为空。Bangumi 系列 143597 读回中日文名称。一次 504 后复查恢复，已给明确条目 ID 的核对增加一次超时或连接失败重试，限流与写入不重试。 |
| 真实来源 | NAS 再漫画目录返回 30 条，提示 30、31 缺号。小说关键词“魔王”返回 8 个结果。17K 免费榜单合并 60 部，命中《空白之旅》。17K 与 SF 各一章 TXT 和带图 EPUB 通过隔离校验。轻之文库禁止搜索，已按来源降级。此版本尚未接入哔哩书名索引。 |
| Dart | 飞牛禁网隔离容器使用线上 runner 生成《星海旅途》样书第一卷，7744 字节，校验通过并识别 2 张图片。样书未写入正式库。 |

尚未用外站整部作品做正式入库、Komga 扫描、阅读端打开或实际 QQ 消息验收。没有指定授权作品，未用旧藏书做自动追更试验。后续优先选择获准的一话或一卷，核对阅读客户端路径与封面，再考虑在 Studio 统一显示 Worker 任务和在成功发布后定向触发 Komga 扫描。建议下一步给任务历史增加分页，按使用量设置缓存保留策略，并把已验证的插件版本固定到 DSH 的可重装来源。
