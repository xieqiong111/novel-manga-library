# 日系轻小说简中译本

> 本页为 jp-20261215 的历史记录。百科已接入网页，哔哩 6 卷均可重新选择。当前行为和回退顺序请看[新版说明](WORKER-FILL.md)。

飞牛 2026-12-19 初次复核。Worker 版本 `jp-20261215`，Studio 搜索模块已更新至 12 月 19 日排序版。[整体部署](WORKER.md) · [工具参数](WORKER-DSH.md) · [全部小说来源](WORKER-NOVEL.md) · [文件清单](WORKER-FILES.md)

## 怎么找书

网页从工作台或“搜索发现”输入书名，筛选“轻小说 → 哔哩轻小说”。新索引的卡片可能显示“卷数待确认”或“未知”，打开目录再核实。输入《刀剑神域》时正篇在前，明确输入《刀剑神域 进击篇 Progressive》时对应版本在前。短词也可检索，但可能先出现设定集。正篇排序是依据标题结构的提示，选书仍以书号、作者、目录为准。

DSH 可直接发送这段话。

> 用 search_media 查轻小说《安达与岛村》。分别查哔哩轻小说和轻小说百科的目录，核对作者、系列 ID、可选卷和缺链接的卷，先不要订阅或下载。

| 来源 | 使用入口 | 目录与下载粒度 |
| --- | --- | --- |
| [哔哩轻小说 2059](https://www.bilinovel.net/novel/2059.html) | 网页原搜索框、DSH 和 Worker，`engine=bnp` | 公开书目本地检索，可贴原站详情链接。按原卷序号下载，支持 EPUB 和 TXT。 |
| [轻小说百科 1697](https://lnovel.org/books-1697) | DSH 和 Worker，`engine=novel` | 以简体书名开头检索，或直接查详情。可选单章或卷。与轻之文库 linovel.net 是不同来源。 |

先用 `search_media` 查 `{"kind":"novel","query":"安达与岛村"}`，再单独查 `{"kind":"novel","engine":"bnp","url":"https://www.bilinovel.net/novel/2059.html"}`。比对返回的 `worker.chapters`、`unlinked`、`locked`、`gaps` 和 `catalogComplete`。多源不同卷号、译名和分章可能对应不同版本，不能按序号互补。只有一个精确标题或多个精确标题且作者一致时才标记首选。首选不代表正文已经验证。

有权下载且确认版本后，调用 `add_subscription` 时指定 `paused=true` 和所需格式，随后调用 `download_chapter`，传订阅 ID 与字符串卷号，例如 `"17"`。轻小说百科也可传该站章节键，如 `"c43867"`。用 `get_download_status` 和 `verify_archive` 核对成品。首次启用非暂停订阅会尝试补整书。缺链接时整书和对应残卷均被拒绝，Worker 不重排后续卷号。网页旧下载队列仍使用原有流程，新增的缺卷诊断和分卷保护适用于 Worker。

## 验收记录

- 公开索引从 50 条增长至 5,544 个不同书号。复查时已处理 185 页，下一页游标 186，状态为 ok。记录数只说明可检索范围。
- 线上 Studio 认证接口抽查安达与岛村、刀剑神域、無職轉生、Re:从零开始的异世界生活、欢迎来到实力至上主义的教室、魔法禁书目录、凉宫春日、小书痴的下克上，8 个关键词均有匹配。排序版另核验 6 个系列、2 个指定衍生版本均首位命中，短词“书痴”命中 73，无关检索 0 条。前 8 次排序验收接口内部用时 37 至 55 毫秒，不含客户端网络与 DSH 联网查目录时间。
- 在本机隔离的 Studio 前端实操工作台、搜索框和书源筛选。使用线上样本与排序对照书目，验证繁体输入、正篇与外传顺序及短词召回。临时页面已关闭。未登录生产账号点击下载。
- 飞牛 DSH 原生执行器在隔离上下文加载部署插件，核对 8 个新增和 4 个旧工具。实查同名双源 2059 与 1697，Bangumi 81467。Studio 返回 18 卷。保留原小说和漫画历史，复查时漫画队列为空。没有通过 QQ 发消息，没有新增生产订阅，没有把实测书籍写入正式书库，也未验证 Komga 扫描或阅读端。
- 真实目录中，哔哩 2059 有 18 卷 215 条，12 卷链接齐。第 3、5、8、10、12 卷各缺 1 条，第 15 卷缺 2 条。整书和第 3 卷的拒绝行为均已实测。百科 1697 有 15 卷 150 条。两站目录不可直接合并。
- TypeScript 类型检查通过，Vitest 28 文件 196 项通过。飞牛隔离镜像 51 项通过，含真实 Go CLI 对本地样本站的测试。8 工具离线闭环生成 1 个 EPUB，重复更新没有新增成品。

以下文件仅在飞牛临时环境内生成并通过归档校验。测试容器不挂载正式数据库和书库。测试的是公开样本，不能推算全站可读率。

| 来源与范围 | TXT 字节 | EPUB 字节 | EPUB 图片 | 说明 |
| --- | ---: | ---: | ---: | --- |
| 哔哩 2059 第 17 卷 | 43,946 | 98,908 | 1 | 6 章，真实卷下载 |
| 哔哩 2059 第 18 卷 | 未测 | 1,881,294 | 7 | 单独调用打包路径验证插图 |
| 百科 1697 单章 c43867 | 56,587 | 30,352 | 0 | 封面返回 404，标记 coverMissing |
| [百科 1759 魔法禁书目录剧场版](https://lnovel.org/books-1759) 单章 c45935 | 41,804 | 31,634 | 1 | 带封面 |

百科只容许明确的封面 404 缺图降级，正文和插图失败仍会中止。部分前缀查询如刀剑神域和无职转生返回 404，记录为 not_found。公开目录可能变更，暂时的网络或访问错误不等于无此书。其他候选中，轻之文库和文库 8 受访问规则限制，8novel 返回 403，37yq 返回跳转，ESJ Zone、轻之国度和文库中文的抽测未建立可用链路。lnovel.animes.garden 的 [robots 规则](https://lnovel.animes.garden/robots.txt) 限制 API。未将这些结果计入新增可用来源，也未绕过验证或启用登录采集。

## 实现和部署

1. [bili_novel_packer](https://github.com/montaro2017/bili_novel_packer) 继续使用项目内 0.2.50 headless 入口。[novel-downloader v1.43.0](https://github.com/lingyi-ling/novel-downloader/tree/v1.43.0/src/novel_downloader/plugins/sites/lnovel) 提供 LnovelSearcher、LnovelFetcher、LnovelParser 和通用 EPUB 构建器。Worker 增加 opencc-python-reimplemented 0.1.7，Studio 沿用 opencc-js。简繁归一仅用于匹配，原书名和正文保留。
2. 按[重建说明](WORKER.md#重建与回退)准备构建输入。将 `BILI_INDEX_HOST` 指到 Studio 数据根下专用的 `public-books-v1`。示例为 `/srv/library/studio-data/public-books-v1`。预建独立目录，确保 Worker 可写、Studio 可读。Compose 只把该目录额外挂到 Worker 的 `/bili-index`，不授予整个 Studio 数据目录。若未设置宿主路径，回落到 Worker 的 `./cache/bili-index`，网页不会自动共享。Studio 必须启用 bilinovel 且未设置 offlineOnly。
3. Worker 只运行一个索引写入进程。四个入口各 12 小时更新，分页推进至少间隔 15 分钟，走完后在距上次翻页超过 7 天的书库首页刷新时重启轮次。失败保留旧文件，30 分钟后重试。索引与 Dart 调用互斥。只记录公开书目字段和进度，临时文件刷盘后原子替换 `books-v1.json`，上限 16 MiB，条目保留 90 天。超过 24 小时未更新时 Worker 报 stale。索引异常时检查挂载、权限、空间与站点响应。
4. Studio 在原有搜索模块旁读取索引，不回写到用户书目，同书号优先保留原数据。只部署了 Studio 的 `dist/search.js`，未换前端或 DSH 插件。部署前备份并确认空闲，重启后以健康检查、搜索结果和历史校验为准。Worker 镜像 ID 为 `sha256:de8c8b4035e75c1d63bef37cf39540c477289d065c0f95b05033a6b1648f83e1`，18 个 Python 文件已核对。最终 Studio 搜索模块 SHA-256 为 `005a370cd4423e347c98480d842b12077d4af106d91644c21b519835645b2519`。

在飞牛部署根执行以下只读检查。最后一条会访问实际书源与 Studio，需要在 DSH 主程序目录加载 Cordis。样本或目录变化可能导致断言失败，应核对实际响应。

```sh
cd /srv/library/library-worker
docker compose --env-file worker.env -f docker-compose.worker.yml ps
docker exec novel-manga-library-library-worker-1 python -c 'import bili_index; print(bili_index.lookup()[1])'
docker exec -i -w /usr/local/lib/node_modules/@deepseek-ai/dsh deepseek-harness node --input-type=module < scripts/verify-jp-dsh.mjs
```

`worker/check_jp_sources.py` 另用于独立容器的真实下载抽测，要求无正式数据挂载和可执行的只读 Dart runner，不能在生产 Worker 内运行。历史日志保留在飞牛项目的 `jp-20261215/` 和 `studio-rank-20261219/apply.log`。日志、备份和专用脚本均留在原机。

## 回退

确认 Studio 新旧队列与 Worker 均空闲，暂停依赖新增来源的订阅，先回退排序。若只想恢复旧排序，到此为止。

```sh
cd /srv/library/library-worker
bash studio-rank-20261219/rank.sh rollback
```

如还需撤回整个日系书源升级，在确认 Studio 恢复健康且队列仍为空后运行下列命令，恢复上一版搜索模块及 Worker 镜像 `sources-20261215`。保留数据库、媒体与独立索引。不要删除候选文件或旧镜像，摘要不符时先查差异。更早版本按[主文档](WORKER.md#重建与回退)顺序回退。

```sh
cd /srv/library/library-worker
bash rollback-jp-20261215/rollback.sh
```

上述两步均会短暂重启 Studio。备份和脚本语法已检查，正式上线未触发回滚。回退后用旧版状态工具、任务历史和健康检查验收，日系来源的专用断言不再适用。后续优先观察第二轮索引刷新、补充更多译本对照样本，并在有授权作品时核对正式入库和阅读端。
