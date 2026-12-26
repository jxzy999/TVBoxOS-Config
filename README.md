# TVBoxOS-Config

[开发交接与待适配清单](HANDOFF.md) · 先运行 `python3 -m unix_tvbox.pending` 核对当前表格。

**当前 X3 订阅** 已在 [publish 分支](https://github.com/jxzy999/TVBoxOS-Config/commit/d40f4ee13c7e623fbc9c19e02461c80e98ae3c05) 加入两条经 Android 6 模拟器缓存回放验证的原生 JSON 点播，保留 18 个直播列表。两条都不支持搜索。旧预览和旧计数见下文。

[通用规则与日常运行](unix_tvbox/自动化.md) · [逐站结果](unix_tvbox/results/2026-12-26/README.md) · [资源总表](audit/resources.csv) · [复验历史](audit/复验历史.csv)

## 历史流程与预览


[Unix 插件复核流程](audit/Unix精选.md)使用 Python 3.11+ 和 lxml。运行 `PLUGINS=1 LIMIT=100 sh audit_tools/unix_run.sh --online "$HOME/x3-runs/$(date +%Y%m%d-%H%M%S)"` 生成逐站表和两档本地试用配置。检查 `plugins.tsv` 了解缺失阶段。网盘和疑似授权类单列，跳过调用和合并。 [上轮逐站复核](audit/recheck/README.md)保留 957 个条目，8 站通过清单双测，另 10 站可供试查目录。以下旧版预览与早期数据留作对照。

自动发现视频，读取 [ouomj/my_tvbox](https://github.com/ouomj/my_tvbox) 公布的多仓入口，检查并合并点播站点、直播列表和解析器。支持 GitHub 静态订阅和局域网服务两种用法。

## 坚果 X3 多仓核验

见 [核验结果与发布流程](audit/README.md)、[957 个站点](audit/resources.csv)、[直播、解析及自采样片](audit/extras.csv) 和 [频道明细](audit/channels.csv)。X3 的单线路预览已在 Android 6 云模拟器中导入。预览含 16 个点播目录和 12 个直播入口，线上版本保持原样。目录解析和实播分开记录。

使用 Python 3.11+ 和新建的私有工作区。完成离线核验后运行 `python3 -m audit_tools.release "$W"` 生成预览。X3 正式发布由该命令校验逐条播放日志、授权和隐私复核记录。下面的通用发布流程与 X3 写入同一分支，切勿交替自动推送。

## 坚果 X3 固定订阅

[主配置](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json) 可直接复制到 TVBox。首版从 6 份配置合并出 17 份直播列表，点播站点为 0。已有点播源的用户建议在 **设置 → 配置地址 → 直播** 填入下方地址，保留「点播」原值。直播列表通过了格式检查，频道需要在设备所在网络中试播。

```text
https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json
```

需要手动挑选线路时也可用 [多仓索引 duo.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/duo.json)。第一项是合并配置。GitHub Raw 提供公开文件，无需自建服务器或启用 Pages。电脑只需在更新时运行。投影仪要能访问 GitHub Raw 和实际播放源。刷新时可能短暂命中旧缓存。

## 通用采集与预览

使用 Python 3.10 或更高版本和 Git。在源码分支 `feature/video-discovery` 的仓库根目录执行。定期运行的完整说明见 [给小毛的任务说明](XIAOMAO.md)。

```bash
# 本地预览，采集一轮并生成 data/publish/preview.zip
python3 app.py publish
```

- 默认读取 [config.publish.example.json](config.publish.example.json)。`upstreams` 接收多仓和单仓地址。默认只允许访问示例上游所在主机和指定的搜索服务，禁用第三方插件。每轮按预算检查直接接口和列表，按功能去重，优先保留先出现的来源。
- 要扩充片库，运行 `python3 app.py publish --candidates` 在本机查看待审核地址。`review` 表示候选页面，`review-media` 表示媒体，`config-review` 表示未获许可的上游引用。候选数不代表可播放站点数。核实可信度和使用、分发许可后，把示例另存为 `config.publish.local.json`，将允许的协议、主机和端口加入 `origins`，将需持续追踪的页面或直链加入 `seeds`。可修改 `queries` 调整搜索词。自定义配置每次都要显式传入 `--config config.publish.local.json`。
- 发布器只将生成的静态文件推到独立的 [publish 分支](https://github.com/jxzy999/TVBoxOS-Config/tree/publish)。订阅内容相同就跳过提交。GitHub 的公开提交和历史可被任何人读取。程序会排除常见内网地址、敏感查询参数和不支持的字段，无法识别所有私密信息。只配置可公开的来源，不在 URL 内填写密钥。
- 线上 `sites.json` 是 `config.json` 的副本。`duo.json` 指向主配置和 `lines/` 下的各条线路。GitHub 只托管配置，播放时仍需访问原站。新发现且通过校验的公开直链会生成 `discovery.m3u` 和 `catalog.json`，可从直播的「发现片库」进入。没有直链时省略这两个文件。静态发布不依赖局域网的 `/api/all`。
- 可选的 [Python 适配器](player/py_discovery.py) 让支持 Python 的 X3 客户端在点播页浏览、搜索发现片库。默认 `adapter_commit` 为 `null`。启用时填入本仓库中已审阅且包含该文件的 40 位完整提交号。它与上游插件开关 `allow_plugins` 相互独立。**当前 X3 远程 Python 加载器未验证下载脚本的 TLS 证书，固定提交号也无法消除脚本被替换的风险。建议保持关闭。**
- 任务记录在 `data/publish/`，保留最近 30 个本地采集版本。仅本地预览、线上无变化、发布被拦截也可能产生新的本地版本。用 `--history` 查版本，用 `--from-version N` 预览已存数据，加 `--push` 后按当前许可重新生成并提交。详见 [操作说明](XIAOMAO.md)。原有局域网模式使用单独的配置和状态目录。

## 局域网模式

需要动态片库接口或局域网内的私有来源时，在电脑或 NAS 上提供服务。投影仪订阅 `http://电脑的局域网地址:8787/config.json`。以下命令和路径均用于此模式。

### 从本机演示开始

使用 Python 3.10 或更高版本。演示需要系统提供 FFmpeg 和 libx264，增加 4K 片段时还需要 libx265。正式采集和自动化测试只使用 Python 标准库。

```bash
python3 app.py demo
```

打开 [本机状态页](http://127.0.0.1:8787/health)，应有三条内容。演示使用本机生成的无声测试片和网页，包含重复链接、错误媒体响应和一个站外候选。默认演示复用同一段低分辨率测试片。按 Ctrl+C 停止。

要在坚果 X3 上测试局域网，先将以下示例地址换成同一网络中电脑的实际 IPv4 地址。运行期间让电脑保持开机。首次生成高分辨率测试片可能需要一分钟。

```bash
python3 app.py demo --x3 --host 192.168.1.10
```

投影仪中打开 **设置 → 配置地址**，填入 `http://192.168.1.10:8787/config.json`。选择「发现片库」，依次测试 360p30、H.264 1080p60、HEVC 4K30。高分辨率片段各 8 秒。使用独立的直播地址时保留该值。投影仪上的 `127.0.0.1` 只指向投影仪本身。

### 接入现有多仓

[多仓示例](config.multirepo.example.json) 引用 [ouomj/my_tvbox](https://github.com/ouomj/my_tvbox) 在 README 中公布的 `duo.json`。这里只订阅数据，不跟踪对方的 Git 分支。入口可随时更换。该示例默认仅允许入口所在主机，且不启用插件。

先执行一次检查，查看哪些线路被保留、哪些需要确认来源。可直接在项目根目录运行。

```bash
python3 app.py sync --config config.multirepo.example.json --data data/multi
python3 app.py report --config config.multirepo.example.json --data data/multi
```

长期运行时，把示例另存为本地 `config.json`。将 `base_url` 和下文的监听地址换成电脑的实际局域网地址。要同时发现新站点，把网页入口放进 `seeds`，关键词放进 `queries`，保留 `upstreams`。将确认可信、可使用的主机加入 `origins`，包括所需的子仓、API 和资源主机。不同协议、端口需分别加入，国际化域名在 `origins` 中使用 Punycode。程序不会根据外部 JSON 自动扩大允许范围。

```bash
python3 app.py watch --config config.json --host 192.168.1.10
```

| 参数 | 行为 |
| --- | --- |
| `upstreams` | 多个 HTTP(S) 入口，可填单仓、`urls` 或 `storeHouse`。支持相对路径、嵌套索引、JSON 注释和尾逗号，忽略循环与重复地址 |
| `max_configs` | 每轮读取的配置文档上限，默认 60。与自动发现网页的预算分开。子仓深度共用 `max_depth`，入口深度为 0 |
| `max_checks` | 每轮最多检查 40 个不同的直接接口或播放列表。优先检查新地址和久未检查的地址。预算不足时，新地址等待下一轮，已通过的地址沿用上次结果。设为 0 仅做配置结构和来源校验 |
| `allow_plugins` | 默认 `false`，排除依赖外部代码的站点。仅在确认来源可信时设为 `true`，允许保留符合规则的 type 3 插件引用。每条线路的 `spider` 转成各站点自己的 `jar`，避免多仓互相覆盖 |

**校验范围**　服务检查子配置能否读取、JSON 结构、必要字段和依赖地址。对 type 0 XML、type 1 JSON 接口检查响应内容，对普通直播列表检查 M3U 或频道文本。不会逐频道播放。解析器、type 4 接口和插件只进行配置层检查。遇到密文、脚本规则、无法识别的扩展对象或未许可的依赖时跳过对应条目。诊断状态包括 `config-index`、`config-ok`、`config-review`、`config-invalid`、`config-filtered`、`config-unavailable`、`checked-live`、`checked-json`、`checked-xml`、`check-deferred`、`check-failed`。

**插件风险**　同步服务不会执行上游代码。启用插件后，TVBox 客户端可能下载和执行第三方代码。示例入口采用明文 HTTP，无法保证内容完整性。建议保持默认设置，先审查来源。若一个仓里的点播站全部依赖插件，默认导出可能只有直播列表。配置通过检查不代表可播放。

### 建立自己的片库

```bash
cp -n config.example.json config.json
```

如果已有本地配置，请直接编辑，保留已有的多仓设置。示例中的 example.org 是占位域名，实际使用时换成自有或获准采集和分发的站点。

| 参数 | 用途 |
| --- | --- |
| `base_url` | 投影仪实际可访问的服务地址，含协议和端口。无路径，不能用 0.0.0.0 |
| `origins` | 允许采集和发布的来源，按协议、主机、端口精确匹配。媒体 CDN 和封面域名需分别列出。只填写可信服务 |
| `seeds` | 网页、RSS、Atom、JSON Feed、视频 Sitemap、公开 PeerTube 视频元数据接口或直接的 MP4 / M3U8。网页内解析 video、source、JSON-LD、分页及站外链接 |
| `queries` | 发现新站点的关键词列表，可与入口同时使用。关键词会发送给指定搜索服务 |
| `providers` | 默认 `["peertube"]` 使用 Sepia Search。可加 `"brave"`，从环境变量 `BRAVE_API_KEY` 读取密钥 |
| `max_depth` / `max_pages` / `max_probes` | 默认从入口延伸 2 层，每轮最多抓 60 页、探测 120 条媒体。优先处理未检查和较早检查的同层链接 |
| `delay` / `interval` | 同一站点默认间隔 1 秒，遵守 robots.txt。完成一轮后默认等待 14,400 秒再同步 |
| `retain_days` | 部分成功时，保留近期已验证但本轮未通过或未覆盖的条目，默认 14 天。全部失败时保持上一版 |

仅想发现候选站点时，可将 `origins` 和 `seeds` 设为 `[]`，填写如 `"queries": ["自然纪录片"]`。运行 `sync` 和 `report`。程序只访问所选搜索服务，未许可的结果留在本机。确认站点和媒体授权后，将对应来源加入 `origins`，将希望持续追踪的页面添加到 `seeds`。

```bash
python3 app.py sync
python3 app.py report
python3 app.py watch --host 192.168.1.10
```

`sync` 仅执行一轮。无新验证条目时返回退出码 2，便于计划任务识别未发布的轮次。`watch` 同时运行 HTTP 服务和定时采集，下一轮开始时重读来源设置。更换监听地址或 `base_url` 后重启。需要立即撤回来源时停止服务，修改范围后重新启动。用外部定时器运行 `sync` 时，常驻进程用 `serve --host 192.168.1.10`，其来源配置在启动时读取。

### 配置与回退

- `/config.json` 为主订阅，优先放置「发现片库」，再合并上游点播、直播和解析器。`/sites.json` 将发现片库按主机分站，使用相同的上游合并结果。支持纯多仓模式，未发现视频时不生成空的本地站点。
- `/duo.json` 的第一项固定指向主订阅，其余项为清理后的单仓 `/lines/<标识>.json`。上游入口地址不变时，即使重定向到新文件，单仓地址仍然不变。TVBox 保存首个子地址后仍能收到整合更新。
- 相同功能的条目保留第一份，API 相同但插件或扩展参数不同的站点分别保留。重名或重复 key 自动区分。局部失败时保留上次成功的线路和原有顺序，超过 `retain_days` 后在下一次有成功线路的发布中移除。本轮各线路均失败时保留整个上一版。同一版本保存发现片库和上游配置，回滚时一同恢复。
- `/api/all` 返回首页和分类，支持 `?ac=detail&t=分类ID&pg=1`、`?wd=关键词` 和 `?ac=detail&ids=影片ID`。每页 20 条。同一媒体 URL 的 ID 稳定，按完整地址去重，保留查询参数。
- `/health` 显示当前版本、发现视频数和可见子仓数。无可发布条目时配置端点返回 HTTP 503，避免客户端用空片库替换有效配置。
- `report` 输出本地记录。重点查看 `review`、`review-media`、`unknown`、`unsupported`、`unavailable` 和 `probe-failed`。确认站点许可后才能加入来源列表。未知格式需另行适配。
- 正式状态保存在 `data/library/`，演示保存在 `data/demo/`。SQLite 事务切换版本，保留最近 30 次成功发布。每次同步和回滚导出 `config.json`、`sites.json` 和 `duo.json`，数据目录须与输入配置分开。单仓和发现片库的分页接口由服务动态提供，使用时请保持服务运行。不同环境可用 `--config` 和 `--data` 分开运行。

```bash
python3 app.py history
python3 app.py rollback 1
```

回退时将 1 换成实际版本号。接口读取当前版本，回退后无需换地址。回退仍遵守当前允许的来源。若希望保持该版本，暂停定时同步并用 `serve` 运行。

## 运行边界与验证

服务面向可信局域网，默认只监听本机。没有公网访问控制。不要将端口直接映射到互联网。配置、报告、SQLite 和媒体 URL 可能含敏感查询参数，请保存在本地。

每个页面最多读取 2 MiB。媒体只读取开头最多 4 KiB，检查 MP4 文件标识或 HLS 清单。无法据此确认完整解码、所有分片和 CDN 的持续可用性。HLS 分片由播放器读取。仅使用可信的公开直连内容。程序不执行站点脚本，不处理付费、登录或 DRM 受限内容。

```bash
python3 -m unittest discover -v
# 如果两个工程位于同一目录，运行过演示后，可用 Android 的配置解析器核对导出文件
bash ../TVBoxOS/scripts/test-config.sh "$PWD/data/demo/config.json" "$PWD/data/demo/sites.json"
```
