# 漫画 Library 适配器

## 实际接入

[elboletaire/manga-downloader v28.2.0](https://github.com/elboletaire/manga-downloader/releases/tag/v28.2.0) 是独立的 AGPL-3.0 命令行程序。镜像使用原版 Linux AMD64 发行包并核对 SHA-256，保留 LICENSE。未复制 Go 实现。需要再分发含该程序的镜像时应一并提供与二进制匹配的[完整对应源码及构建材料](https://github.com/elboletaire/manga-downloader/tree/v28.2.0)，保留上游许可与版权声明。

使用 [CLI 说明](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/docs/cli.md#library)、[目录 JSON](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/cmd/list.go) 和 [Library 的缓存格式](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/library/cache.go)。上游 [Dockerfile](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/docker/Dockerfile) 的入口固定附加下载目录。Worker 直接运行 CLI，逐批传独立临时目录，无需挂载 Docker 套接字。可用管理员环境变量 `MANGA_BIN` 指定绝对可执行文件路径。

| 接入的作品页形式 | 说明 |
| --- | --- |
| `https://manhua.zaimanhua.com/details/数字` | 再漫画，支持简体中文。规范化旧站点 zaimanhua.com 和 www.zaimanhua.com 的 detail、details、details2 详情链接。 |
| `https://jjmhw.cc/book/数字` | 中文，字形取决于原书。 |
| `https://guya.cubari.moe/read/manga/作品标识/` | 支持作品分卷。guya.moe 旧域名映射到该站。 |
| `https://danke.moe/read/manga/作品标识/` | 同一类型的上游解析器，仅核对源码与访问规则，尚未实测目录。 |

只接受作品页，拒绝携带用户信息、端口、查询参数或阅读页的 URL。单话需要单独传 `chapter`。旧 `baozimh.org/manga/…` 继续使用原 Suwayomi。上游的 [Baozimh 域名表](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/grabber/baozimh.go) 不包含这个域名，不能仅凭拼音自动换到其他站。检查时 [twmanga](https://www.twmanga.com/robots.txt) 禁止阅读链路使用的 /user/，[MangaDex API](https://api.mangadex.org/robots.txt) 禁止 /at-home/，均未开放下载。

仅订阅允许下载的公开内容。调用前用 Protego 检查作品页及已知接口路径，拒绝受限章节和无法确认的访问规则。站点内部重定向、图片 CDN、页请求频率由上游 CLI 处理，适配器无法逐个拦截。遇到网站限制或授权变化应暂停对应订阅。

## 使用和故障定位

- [DSH 接口](WORKER-DSH.md) 的 `search_media` 传 `kind=manga` 及作品链接可取目录。核对 Bangumi 条目和版本后，用 `engine=manga` 新建订阅。未暂停的订阅首次执行会抓取全部可用且尚未入库的编号话。
- 仅需一话时，创建时设 `paused=true`，再向 `download_chapter` 提供订阅 ID 和目录返回的 `key`。例子中的话号为字符串 `"2.5"`。已确认入库的章节会跳过。
- 每次任务执行 `manga-downloader list --json <作品链接>`，以十进制话号做增量比对。排除已入库、收费锁定、无编号、同号多版本和精度超过一位小数的编号。上游[文件名实现](https://github.com/elboletaire/manga-downloader/blob/v28.2.0/packer/filename.go)会四舍五入到一位，不能据此认定为同一话。
- 每批最多 8 话，按目录写入 `series.yaml` 的单个条目及明确的 `chapters`，再执行 `manga-downloader library series.yaml`。每次 1 话、每话 2 页并发，单页最多重试 2 次。库文件与 `series.cache.json` 存于订阅缓存的 `md-*` 子目录。文件由 Worker 维护，描述最后一批请求。可在该目录执行 `manga-downloader library status series.yaml` 做离线诊断，勿手动重跑该批下载。
- 校验作品名称、实际产物和 CLI 结果。退出码为 0 但缺文件也视为失败。Worker 逐话验证压缩包、图像和重复页，写入 ComicInfo.xml 并复验后才发布。每话独立记账。重启或失败时重取尚未记账的章节，不保证在单张图片内续传。
- 订阅状态的 `gaps` 是目录整数话号之间的缺号，超大空档按范围显示。它未必表示源站漏章。另看 `missingFromSource`、`ambiguous`、`locked` 和 `unnumbered`，依次表示本地有但当前来源没有、同号或精度不安全、锁定话号、无编号数量。合卷和不同版次需要人工核对。

## 分卷与兼容

源站给出卷号时沿用原值。无卷号时，`volumes.py` 只读查询 Studio 设置中的 `bangumi-manga` 和 `manga-volume-catalogs`。只采用相同 Bangumi ID、正式名、Suwayomi 漫画 ID、来源 ID 和规范化作品 URL 的唯一目录，并核对源站标题或已确认别名。只读已启用、明确核验且无冲突的卷目录。重复归属、拆话、卷号冲突、不同版本或显式禁用分卷时不从 Studio 补卷号。

新 Worker 将有卷号的单话 CBZ 放入卷目录，无卷号保持单话。原 Studio 三种归档方式、原 Suwayomi 合卷、历史记录和已有文件保持不变。新 Worker 不主动搬迁原单话，也不会把来源推断的卷写回 Studio。回退时暂停订阅并停用 Worker，保留缓存和独立数据库，避免误触发全量重新下载。

## 已完成检查

在 macOS ARM64 校验官方发行包摘要，确认版本 55525eb (v28.2.0)。实际读取公开目录，再漫画样例为 30 条、缺号 30 和 31，JJMHW 样例 89 条，Guya 样例 343 条、28 卷。实跑 Library 空范围后通过 status 确认再漫画目录缓存。未对上述外站下载章节。

在 `worker/` 和已安装依赖的 Python 3.12 环境运行：

```sh
MANGA_BIN="$(command -v manga-downloader)" MANGA_TEST_LOCAL=1 python -B -m unittest -v test_manga test_volumes
```

17 项通过。其中两项调用真实 CLI，分别验 YAML 解析和在仅监听 127.0.0.1 的临时站点执行两次单话下载。后者使用自制图片，确认第二话未请求，生成的 CBZ 通过解码校验。未设置测试环境变量时跳过相应外部依赖检查。实际 NAS、DSH 和 Komga 验收以部署报告为准。
