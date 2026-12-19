# DSH 管理书库 Worker

现有 `novel_*`、`manga_*` 和 `studio_read` 继续查询 Studio。新工具只管理 Worker 的订阅、任务与成品。DSH 提交参数后由 Worker 抓取、校验和入库。不得让 Agent 手动打包、移动或删除媒体文件。

## 启用

沿用 [Studio 托管配置](DSH-STUDIO-JOBS.md)，配置 `LN_STUDIO_TASK_MODE=managed`、`LN_STUDIO_READ_URL` 和 `LN_STUDIO_JOB_TOKEN_FILE`。新增配置均位于 DSH 容器内。

| 配置 | 作用 |
| --- | --- |
| `LN_WORKER_URL` | Worker HTTP(S) 根地址。只填协议、主机和端口，省略路径、查询参数和凭据。仅在受控的内部 Docker 网络内使用明文 HTTP。 |
| `LN_WORKER_TOKEN_FILE` | 以只读方式挂载的独立密钥文件。未指定时沿用 `LN_STUDIO_JOB_TOKEN_FILE`，这时 Worker 必须校验同一密钥。 |
| `library-worker.url` | 没有设置 `LN_WORKER_URL` 时，插件读取 Studio 任务密钥所在目录下的这个文件。文件只写一行 Worker 根地址。须挂载该文件或其目录，只挂载密钥文件无法看到同级文件。 |

地址决定密钥会发往哪里。密钥和地址文件只能由管理员改动，不要放在下载目录。插件每次请求重新读取密钥，禁用 HTTP 重定向。地址在插件加载时读取。修改地址后重新加载插件，或者在没有活动任务时重启宿主。没有地址时不注册这八个工具。要回退，可显式将 `LN_WORKER_URL` 设为空字符串，再重新加载插件，订阅调度由 Worker 独立控制。

部署前在项目根目录运行 `npm run build`。加载构建后的完整插件包，包含 `dist/` 和 `server/`。首次连通检查调用 `get_library_status({})`，核对输出，避免用全库更新测试连通性。

## 原生工具

接口为 `POST /v1/<工具名>`，使用 JSON 请求体和 Bearer 认证。工具名和目的地址由插件确定。参数里的 ID 和章节键均为字符串。未列出的参数、空字符串、私有地址或带账号的来源链接会被拒绝。DSH 会额外执行下表所列的 Studio 查询。

| 工具 | 必填 | 可选 | 说明 |
| --- | --- | --- | --- |
| `search_media` | `kind`，以及 `query` 和 `url` 至少之一 | `engine`、`subjectId` | 关键词同时查询托管 Studio 和 Worker，单独传公开详情链接查看 Worker 目录。分别查看 `studio`、`worker` 和各自的 `ok`。 |
| `add_subscription` | `kind`、`engine`、`url`、`title`、`subjectId` | `format`、`intervalHours`、`paused` | 用 Studio 的 `GET /api/bangumi/title` 重新核对正式名称和系列 ID。核对失败不提交。 |
| `update_library` | 无 | `subscriptionId` | 提交一次增量检查。省略 ID 会请求全库更新。 |
| `get_download_status` | 无 | `jobId` | 查询任务进度。省略 ID 查看最近任务。 |
| `download_chapter` | `subscriptionId`、`chapter` | 无 | `chapter` 使用该来源目录的 `key`，粒度由来源决定。 |
| `repair_source` | `subscriptionId`、`url` | `confirm` | 先预检新来源，人工核对同一作品及版本后再传 `true`。 |
| `verify_archive` | `artifactId` | 无 | 提供成品 ID，不能指定磁盘路径。 |
| `get_library_status` | 无 | `subscriptionId` | 查询 Worker 的订阅和书库状态。 |

`kind` 使用 `manga` 或 `novel`。漫画采用 `engine=manga`，省略 `format`。小说可选 `engine=novel` 或 `engine=bnp`，格式字段接受 `epub` 和 `txt`，实际支持以适配器为准。`intervalHours` 为整数，`paused` 和 `confirm` 为布尔值。

搜索候选有重名、不同译本或系列 ID 不明确时先请用户确认。只把正式标题、系列 ID 和同一版本的公开作品链接交给 `add_subscription`。该工具从 Studio 读取别名，并在服务确实返回时转发原始标题、作者、插画师、出版社、简介、封面与标签。禁止模型传入任意 `metadata` 或将第一条别名猜成日文原名。

使用示例按以下顺序操作。尖括号内的值须替换为实际查询结果。

1. `search_media({"kind":"novel","query":"星海旅途"})` 查看候选和各来源状态。
2. `search_media({"kind":"novel","engine":"novel","url":"<作品详情 URL>"})` 核对目录。
3. `add_subscription({"kind":"novel","engine":"novel","url":"<作品详情 URL>","subjectId":"<系列 ID>","title":"<正式名称>","format":"epub","intervalHours":24})` 添加订阅。
4. `get_library_status({"subscriptionId":"<订阅 ID>"})` 和 `get_download_status({})` 核对任务。未运行且确实要更新时调用 `update_library({"subscriptionId":"<订阅 ID>"})`。
5. `verify_archive({"artifactId":"<成品 ID>"})` 核实成品。Komga 扫描与刮削状态另查。

收到 `WORKER_UNCONFIRMED` 说明连接中断、超时或响应无效。写入可能已完成，应先查任务与书库再决定是否补交。HTTP 拒绝和业务错误按 `ok=false`、`error.code`、`error.message` 返回。搜索有一端成功时整体 `ok` 为真，另一端故障仍保留在对应字段中。

## 测试

`npm run typecheck` 和 `npm test -- test/integration/dsh-worker.test.ts` 检查类型、原生 DSH 注册及工具调用、认证、参数校验、故障和兼容性。该套件使用真实 Cordis 和 DSH 原生执行器，HTTP 由测试替身响应，未连接 NAS。
