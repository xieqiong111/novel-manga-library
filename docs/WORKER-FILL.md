# 哔哩缺章修复与轻小说百科网页接入

2026-12-19 已部署 `fill-20261219`。[整体运维](WORKER.md) · [上版实测](WORKER-JP.md) · [DSH 工具](WORKER-DSH.md) · [文件清单](WORKER-FILES.md)

## 使用

进入 Studio 的“搜索发现”，选择“轻小说 → 轻小说百科”，输入简体或繁体书名前缀。选中搜索结果，等目录显示后选择分卷，点击下载。通过“下载任务 → 我的书库 → 校验文件”核对 EPUB。只想查哔哩时，单选哔哩可跳过百科的联网检索。查询所有书源时保留百科单独的书号，方便选译本。百科搜索页不一定提供作者和封面，完整详情再读目录。来源卡片表示本机适配器已接入，不保证外站可达。书源缺少封面时允许明确的 404，无效正文和损坏的插图仍拦截。

DSH 可直接使用以下指令。

> 用 search_media 查询《安达与岛村》的哔哩 2059 和百科 1697，比较第 3 卷和第 10 卷的卷名与章节。列出 navigation、unlinked 和卷号。只检查，不下载。

有权下载并选定译本后，用 `paused=true` 创建相应订阅，传 `download_chapter.chapter="3"` 按原卷号取卷。百科还支持章节键。网页仍用 Studio 原任务和 EPUB 入库，DSH 的 Worker 订阅支持 EPUB 或 TXT。已有文件不因本次升级被移动、补写或替换。

## 为什么原先少 6 卷

[哔哩公开目录](https://www.bilinovel.net/novel/2059/catalog)有 7 个脚本占位。上一版一遇到空链接就排除整卷，导致现有 bili_novel_packer 0.2.50 的相邻导航逻辑没有机会运行。现在 Worker 保留原位次，先列为 `navigation` 待下载时核实。通过紧邻下一章公开的上一章导航，验证同一书号、唯一地址、导航标题、实际章名和正文节点，随后由原 Dart 运行器打包。每章继续检查目录顺序、标题、重复正文和图片引用。不会根据数字连续性猜测 URL，也不执行目录中的脚本。无可信相邻页的缺口继续列在 `unlinked`，该卷及整书不自动发布。`catalogComplete=false` 包含待核实的导航项，不能直接理解成不可下载。

| 哔哩卷号 | 恢复的公开页面数 | [百科目录](https://lnovel.org/books-1697)的独立核对 |
| --- | ---: | --- |
| 3 | 1 | 对应第 3 个目录项，第三章 c56606 补章实测通过 |
| 5 | 1 | 后记邻章译名不同，拒绝自动认定 |
| 8 | 1 | 章名相似但相邻上下文不一致 |
| 10 | 1 | 对应第 11 个目录项“第十卷”，后记 c120265 补章实测通过。第 10 项是 BD 特典 |
| 12 | 1 | SS 卷译名和分章不同 |
| 15 | 2 | SS2 缺少可信对应卷 |

**跨源补章的边界**  当同源导航核验失败或遇到 404、410，Worker 在下载流程中尝试查询百科。仅接受唯一同名书、作者相同、相同卷标识、章名唯一、两侧章名有序对应的候选。位于卷首尾时需两个同侧锚点。正文页标题再次核实后，将补章 EPUB 和来源记录生成到订阅缓存的 `supplement/<摘要>/`。任务转人工确认，原因列出百科书号、卷号和章节键。可用百科订阅单章另存。不会混写不同译本，不将补章计作哔哩整卷成功。无下一章、连续空链接、已锁定、普通网络故障以及打包失败都不会触发盲目换源。网页原哔哩下载继续使用 Dart，同源预检和跨源候选流程属于 Worker。

## 实测与范围

- 线上原生 DSH 执行器加载现有插件，8 个新增工具和 4 个旧工具注册正常。Studio 双源搜索命中 2059、1697，Bangumi 81467。哔哩 18 卷 215 条，候选从 12 卷恢复到 18 卷，7 项待下载导航验证，未分配的缺链接卷为 0。百科 15 卷 150 条。原小说和漫画历史完整，复查时漫画队列和 Worker 作业为空。
- 飞牛隔离环境核对全部 7 个目标页的标题和正文区域。哔哩第 3 卷经原引擎及 Worker 分别跑通，EPUB 2,141,969 字节，8 章，15 张图。另 5 卷未逐卷打包。两份跨源测试直接调用候选生成函数，验证真实下载和文件校验。同源正常，未在生产环境人为制造故障。
- 飞牛隔离 Studio 用原部署模块副本和独立空数据目录实测 [百科 1759](https://lnovel.org/books-1759) 搜索、读取、整卷下载，5 章 EPUB 136,248 字节。重复提交触发 EEXIST，旧文件 SHA-256 不变。最终镜像已验证下载、校验及重复保护。新版 Worker 与 Studio 均健康。
- 本机浏览器用真实源操作搜索、选卷、下载、书库复验，显示 133.1 KB、100% 和 SHA-256 一致。临时页面已关闭。NAS 禁止端口转发，正式账号未登录点击，生产核验使用授权的 Studio 和 DSH 接口。未向生产书库写入样本，未触发 Komga 或发送 QQ 消息。
- TypeScript 检查通过，Vitest 28 文件 198 项通过。最终 Linux x86-64 镜像 57 项通过，已开启原版 Go CLI 和本地 HTTP 样站测试，未跳过。上线时全源搜索“安達與島村”约 6.7 秒，百科单源剧场版约 3 秒，哔哩单源“刀剑神域”约 48 毫秒，均为单次测量。

## 部署与回退

Worker 新增 `STUDIO_LNOVEL=1` 开启本地 Unix 套接字。复用现有公开索引目录，宿主 `BILI_INDEX_HOST` 对应 Worker 的 `/bili-index` 和 Studio 的 `<dataDir>/public-books-v1`。目录权限 0700、套接字 0600，两个 Linux 容器需同一 UID。只允许查询百科书名、目录与导出分卷。没有新增外部端口或跨容器共享整个书库。网页侧走原任务队列，独立 Worker 负责抓取与校验。单次合卷最多 50 卷、600 章，成品上限 128 MiB。新安装先启动 Worker，确认套接字就绪后再启动 Studio，启用 bilinovel 或显式配置 lnovel。离线模式禁用，纯本地搜索模式不会查远端百科。现有 Studio 仍要求 Dart runner 就绪。

当前飞牛的 Studio 比交付源码旧。仅覆盖搜索模块、注册器、下载桥接、来源说明和入库防覆盖分支，另增百科模块。安装到这台旧版本时，桥接、入库及来源说明使用[经过比对的兼容差异](compat-studio-20261122.patch)，其余三个模块为包内构建输出。新版本项目已包含修改，不要重复应用旧版差异。未换原前端、API、数据库或 DSH 插件。镜像 ID 为 `sha256:cce1fd20ac7df6b33a2d07836c3b0c7509b7cdaa96ab0b8e953bd7e50c7ed92e`。

在机器专用目录保留候选文件、摘要与上版备份。只读复查使用下面命令，依赖当前公开样本和网络。

```sh
cd /srv/library/library-worker
docker compose --env-file worker.env -f docker-compose.worker.yml ps
docker exec -i -w /usr/local/lib/node_modules/@deepseek-ai/dsh deepseek-harness node --input-type=module < scripts/verify-jp-dsh.mjs
```

真实补章测试只在有权访问样本的环境按需运行，脚本需要临时容器，不能挂正式书库、任务令牌或状态目录。

```sh
docker run --rm -i --read-only --tmpfs /tmp:rw,size=128m --cap-drop ALL --memory 850m --cpus 1 -e MIN_FREE_MIB=1 -v /srv/library/studio/bnp_headless:/opt/bnp/bnp_headless:ro novel-manga-library-worker:fill-20261219 python - < scripts/verify-chapter-repair.py
```

**仅回退本次升级**  先暂停新增订阅并确认两端无运行、排队或重试任务。保留 `fill-20261219/` 与 `rollback-fill-20261219/`，执行下列命令。脚本核对版本，恢复上一版 Worker 和 Studio，保留缓存、原索引、历史和媒体。回退后网页将不再提供百科入口。脚本已做语法与备份校验，未实际触发生产回退。

```sh
cd /srv/library/library-worker
bash rollback-fill-20261219/deploy.sh rollback
```

后续可在网页增加跨源候选的逐章确认界面、卷首尾特殊目录样本和下载进度细分。保留原译本与自动补章的明确来源记录。
