# 轻小说 Worker

Studio 原有小说下载与历史查询继续走原接口。新订阅由独立 Worker 管理，使用 [DSH 工具](WORKER-DSH.md) 查询和调度。两个引擎的 EPUB 与 TXT 分开订阅，原库文件不会因新版本自动替换。

[日系简中译本实测与部署](WORKER-JP.md)包含哔哩的缺链接卷号、分卷选择、索引状态和回退顺序。

[最新缺章修复与网页入口](WORKER-FILL.md)说明同源导航核实、跨源补章和独立验收。轻小说百科现在可在 Studio 筛选。

## 来源与实际复用

| 引擎 | 可提交的公开作品页 | 关键词 | 产物 |
| --- | --- | --- | --- |
| `novel` | 17K `https://www.17k.com/book/{id}.html`，同站 `/list/{id}.html` 自动归一 | [免费轻小说总点击榜](https://www.17k.com/all/book/2_30_0_0_0_4_1__1.html)与[另一免费分类](https://www.17k.com/all/book/2_30_0_1_0_6_1__1.html)首页内匹配，可贴榜外链接 | 单章、分卷 EPUB 或 UTF-8 TXT |
| `novel` | 轻之文库 `https://www.linovel.net/book/{id}.html` | 站点允许时可搜 | 单章、分卷 EPUB 或 UTF-8 TXT |
| `novel` | SF 轻小说 `https://m.sfacg.com/b/{id}/`，兼容同站 `/i/{id}/` 和 `https://book.sfacg.com/Novel/{id}/` | 站点允许时可搜 | 单章、分卷 EPUB 或 UTF-8 TXT |
| `novel` | 轻小说百科 `https://lnovel.org/books-{id}` | 中文标题前缀，独立于轻之文库 | 公开单章、分卷 EPUB 或 UTF-8 TXT |
| `bnp` | 哔哩轻小说 `https://www.bilinovel.net/novel/{id}.html`，旧 `bilinovel.com` 和 `linovelib.com` 详情链接统一到当前主站 | Studio 与 Worker 共享公开书目索引，支持简繁标题 | 分卷 EPUB 或从同卷导出 TXT |

- [novel-downloader v1.43.0](https://github.com/lingyi-ling/novel-downloader/releases/tag/v1.43.0) 使用 MIT 许可。上游 [Docker 配置](https://github.com/lingyi-ling/novel-downloader/tree/v1.43.0/packaging) 面向完整 REST 服务。Worker 直接载入固定标签下的 Python 包与许可证，复用 `LinovelSearcher` 和 `SfacgSearcher` 的搜索解析、Fetcher 的 URL 构造、Parser 的书目与正文解析，17K 的 `N17kFetcher` 地址构造与 `N17kParser` 目录、正文解析，以及 [EpubBuilder](https://github.com/lingyi-ling/novel-downloader/tree/v1.43.0/src/novel_downloader/libs/epub_builder)。上游搜索器的 `_parse_html` 是内部方法，升级前需要重跑解析测试。网络请求统一用限流的公开 GET，避开登录、VIP 图片请求与 OCR 路径。
- [bili_novel_packer](https://github.com/montaro2017/bili_novel_packer/releases/tag/v0.2.52) 使用 MIT 许可。核查到的 v0.2.52 为预发布，源码未提供项目级 Dockerfile。继续复用 [仓库现有 0.2.50](../THIRD_PARTY_NOTICES.md) 和项目增加的 [headless 入口](../vendor/bili_novel_packer/bin/headless.dart)。透过 Compose 的 `BNP_BINARY` 只读挂载经验证的 Linux x86-64 可执行文件到 `/opt/bnp/bnp_headless`。仅运行 `volumes` 与 `pack`，显式使用 `--allowed-sources bilinovel --require-public-sources`。不启用 wenku8，不传登录凭据。上游交互程序不可直接替代这个二进制文件。

## 搜索、订阅与增量

1. 用 `search_media` 指定 `kind=novel` 和中文书名。Worker 匹配哔哩本地索引，并行检查轻小说百科、SF、轻之文库和 17K 两张免费榜单，按标题过滤，合并同一地址。只有一个精确匹配，或多个精确匹配且作者相同时，首选候选带 `preferred=true`。模糊命中、作者冲突或不同版本交由用户核对。搜索故障按来源记日志。`preferred` 仅表示标题匹配，`contentStatus=unchecked` 表示尚未核实正文。
2. 将候选的 `url` 和 `engine` 传回 `search_media`，检查标题、作者及目录。返回的 `chapters` 按卷组织，各卷的 `items` 列出章节。使用 Studio 核对 Bangumi 正式标题与系列 ID，日文原名与中文译名通过同一系列及别名关联。确认后调用 `add_subscription`。
3. 省略 `chapter` 的全书更新依次处理未入库的卷。单独下载时将 `download_chapter.chapter` 设为卷的 `key` 或卷序号，Python 引擎还接受 `items[].key`，形如 `c12345`。编号是字符串。订阅选 `paused=true` 时可先按需下载，避免立即抓整部。
4. 卷键由卷序号、章数和顺序章名摘要组成。Python 按章节地址和名称缓存解析后的正文，按地址缓存图片。新增章节只抓缺少的内容，重建完整新卷并保留旧卷。Dart 引擎按卷重新打包变化的卷。仅正文纠错而目录不变时，不会自动重新下载。不同站点的相同卷键会跳过，目录命名差异或异版仍须人工核对。
5. 目录空缺、不可访问章节、重复正文、数字章名跳号及相对上次全量检查消失的章节会阻止自动发布。跳号检查识别卷内“第 1 章”这类阿拉伯数字章名，未编号章节依赖目录与 ID 记录。发现源站异常请查看 `get_download_status` 和 `get_library_status` 的诊断，核对版本后再重试。若源站合法重编了章节 ID，应先暂停订阅，备份并核对该订阅缓存内的 `chapter-ids.json`，由管理员处理目录基线。保留数据库与原有书籍。
6. EPUB 保留封面、插图及目录。TXT 只有章名和正文，纯插图章无法完整导出时停止。最终校验和只新增入库由统一归档模块完成。回退时暂停相应订阅并停止 Worker 即可，原 Studio 和已有文件继续保留。

## 访问与验证边界

小说的 Python 网络层按域名缓存 robots 规则 30 分钟，同主机请求至少间隔 4 秒，尊重更长的站点间隔。要求超过 30 秒时放弃该请求，以免堵住队列。拒绝未允许域名、非公开响应和重定向。SF 的 robots 地址返回特定“页面找不到了”的站点模板时按无规则处理，其他未知 HTML 拒绝。Dart 外部进程预检详情、目录和已知章链接，后续分页、插图、重定向与限速由现有引擎控制，不能当作逐请求的网络隔离。仅用于有权访问且站点允许的公开来源。

离线验证需能导入 Worker 依赖和上游包。进入 Worker 容器的 `/app` 运行 `python -m unittest test_novel -v`。测试调用固定版本的真实解析器与 EPUB 构建器，模拟站点响应和 Dart 命令返回。另用项目离线样本运行实际 Dart 入口，第一卷三章，得到含两张图片的 EPUB 和纯文本，两者均通过 Worker 文件校验。

## 2026-12-15 早期版本 sources-20261215 飞牛验证

Worker 通过 `search_media` 返回检索结果和 `worker.sources`。其中 `state` 区分正常、受限、不可达和未检查，`count` 为过滤去重后的匹配数，`searchAvailable=false` 表示本次没有成功查询的站点。17K 的 `mode=free_listing` 只查两张免费榜单首页，每张缓存 6 小时，实测合并 60 部。榜单会变动。没有请求禁止自动访问的搜索站，没有启用登录、付费或验证挑战处理。轻之文库本次禁止搜索，且限制同站请求间隔一天。哔哩的检索及正文验证见[后续版本](WORKER-JP.md)。次元姬公开搜索页缺少上游解析器需要的列表，未启用。

查目录请区分 `chapterCount`（目录总条数）和 `candidateCount`（去除锁定后的候选）。`locked` 按卷汇总，`emptyVolumes` 记录空卷，`gaps` 记录数字跳号。空卷不会导致后续卷号前移。目录存在缺口或锁定时整书任务停止，可用暂停订阅单独请求完整公开卷或未锁定单章。即使 `catalogComplete=true`，正文仍由 Worker 下载时逐章判断。客户端引导、二维码和付费提示不会作为正文发布，已有 Python 章节缓存同样检查。

| 样本 | 真实目录 | 单章 TXT | 单章 EPUB |
| --- | --- | --- | --- |
| [17K 空白之旅](https://www.17k.com/book/3315103.html) | 10 条，10 条候选 | 8,555 字节 | 18,602 字节，1 张图 |
| [SF 失业魔王](https://m.sfacg.com/b/101382/) | 2,023 条，185 条候选，38 卷含锁定章节 | 11,163 字节 | 108,245 字节，1 张图 |

测试在飞牛独立容器中完成，未挂载正式媒体库、数据库、密钥。两章的 TXT 与 EPUB 均通过 `archive.verify`。SF 只返回 APP 提示的另一章被拒绝。以上是单章抽测，无法证明其余候选均可读。复测命令仅用于有权访问这些样本的环境，临时空间门槛只对无挂载的测试容器生效。

```sh
docker run --rm --read-only --tmpfs /tmp:rw,size=96m --cap-drop ALL --memory 850m --cpus 1 -e MIN_FREE_MIB=1 novel-manga-library-worker:sources-20261215 python check_public_sources.py
```

可在 DSH 中发送“用 search_media 查 https://book.sfacg.com/Novel/101382/ 的目录，列出各卷锁定数量和前几个候选章节，不下载”。17K 与 SF 的新增入口在 Worker 和 DSH。正式订阅仍核对 Bangumi。《失业魔王》返回系列 461446。《空白之旅》未自动确认系列，必须核对匹配，不能借用其他条目 ID 订阅。
