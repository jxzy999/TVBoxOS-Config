# Unix TVBox 逐条复核

[开发交接与待适配清单](../HANDOFF.md) · 先运行 `python3 -m unix_tvbox.pending`（在仓库根目录）。

[通用配置与自动巡检](自动化.md) · [本轮结果](results/2026-12-26/README.md) · [离线交互报告](results/2026-12-26/复核报告.html) · [通用规则评估](通用规则可行性.md)

从 TVBoxOS-Config 根目录运行，无需常驻服务器。输入一个 TVBox JSON、带注释的 JSONC 或含 urls 的多仓索引。按来源编号输出首页、分类、搜索命中、详情、选集、播放候选、媒体清单、解码和代理证据。支持受限的站点插件协议，覆盖范围见下表。普通桌面 JVM 无法直接执行 DEX。这里只在显式指定时转换并隔离调用。

## 最短路径

- Python 3.11+ 和 lxml。Linux 解码还需 FFmpeg 7+（含 ffprobe 和 fd 协议）、bubblewrap、prlimit 及可用的无特权用户命名空间。生成演示片需要 libx264。
- JVM 选项需要 Linux、JDK 17 和 JAVA_HOME，可首次从 Maven Central 获取锁定的转换工具。已审 JS 规则在没有脚本快照时使用随代码提供的菜单统计，重新做语法检查需 Node 24 与对应私有快照。
- 本次验证环境为 Linux、Python 3.12、FFmpeg 7.1.5、Node 24 和 JDK 17。组装测试包时用 CPython 3.8 另做客户端插件检查。

先在本机生成三个站点和无声测试视频，全程不联网。

```sh
umask 077
work=$(mktemp -d)
python3 -m unix_tvbox.demo "$work/demo"
python3 -m unix_tvbox "$work/demo/config.json" --fixtures "$work/demo/replies" \
  --decode --seconds 6 --out "$work/demo-report"
```

检查自己的文件时，把下方输入路径换成实际文件。输出目录必须是新目录。默认不开外网、不执行未知插件、不解码。针对已确认的公开资源，可加 --online 和 --decode。

```sh
python3 -m unix_tvbox ./config.json --online --workers 10 --keyword 自然 \
  --decode --seconds 5 --live-limit 10 --http-cache "$work/private" --out "$work/results"
python3 -m unix_tvbox ./config.json --http-cache "$work/private" --decode \
  --python-plan "$work/results/python-plan.json" --out "$work/again"
python3 -m unix_tvbox.compare "$work/results" "$work/again"
```

可用 --entry L01-S001 按编号复验，也可重复传入。--samples 限定每个点播条目最多检查的候选媒体数，默认 2。--live-limit 限定每份直播列表的不同 HLS 样本数，默认 1。每站只取第一页和一部作品，首个父分类为空时若有明确上下级关系会补查一个叶分类。默认只对已审核的媒体主机取样。--media-host 可追加自己已审核的 HTTPS 点播主机。--parser-sample 只填可向外公开的自有或公共领域 HTTPS 样片，地址会交给符合条件的解析服务。不传则只核对模板。

## 对照 X3 日志定位上游条目

X3 版 1.1.6 开始记录点播站点指纹。用**当时实际加载的配置**生成本地对照表。命令只读取本地 JSON 和已核对的快照，不访问网站、加载插件或递交订阅。输出文件须是新路径。单线配置省略 `--snapshot`，条目顺序仅适用于这份输入。

```sh
python3 -m unix_tvbox.site_index "$SNAPSHOT/upstream/duo.json" --snapshot "$SNAPSHOT" --output "$PRIVATE_DIR/site-map.csv"
python3 ../TVBoxOS/scripts/analyze-x3-log.py "$LOG" --site-map "$PRIVATE_DIR/site-map.csv"
```

使用同版本的配置和日志才能匹配。索引保持同一指纹下的全部候选，只含 `siteId` 与 `id`，不录入原站、鉴权参数和视频。首次渲染、解析失败和本机代理使用分别统计。真机样本可以指引下一批验证，但不自动代替 Linux 与 Android 转换验收。旧日志缺字段时不做来源推断。不要把个人日志或私有索引提交到 Git。

## 分清直连视频出画与稳定播放

在同一份已经核对过的公开规则上，先按条目完成首页、分类或搜索、详情、选集和解析。遇到直连 MP4 整文件超时，可单独检查播放器常用的首段请求。以下命令默认只重放私有缓存。

```sh
python3 -m unix_tvbox.watch "$CONFIG" --site "$SITE" --item 1 --seconds 5 --mp4-range --cache "$PRIVATE_CACHE"
```

已审核且允许联网的规则可以用新缓存目录并加 `--online`。只有明确授权的媒体来源才能加入 `--allow-origin`。直连 MP4 最多使用前 2 MiB，验证响应范围、长度和 MP4 文件头。HLS 和整文件模式保持原行为。短片与完整文件使用不同的缓存键，不能互换。503、超时、范围错误都按本次结果记录，不自动改用其他主机。文件尾部才有索引的 MP4 可能无法从首段解码。

报告中 `MP4_PREFIX` 表示首段测试。`RENDERED` 表明采样期间确实有画面和运动。若把截断片段作为整片提供，播放器继续读取后可能产生 EOF 和本地 HTTP 416。长播应使用完整文件或原始线上链路单独验收。参见[逐站表](../audit/Linux逐站功能说明.md)和[Android 抽测](../audit/Android抽测说明.md)。

## 已审上游多仓

```sh
run="$HOME/x3-runs/$(date +%Y%m%d-%H%M%S)"
sh unix_tvbox/upstream.sh --online "$run" --decode --workers 10 --live-limit 200
sh unix_tvbox/upstream.sh --offline "$run" "$run-recheck" --decode \
  --python-plan "$run/report/direct-plan.json"
python3 -m unix_tvbox.compare "$run/report" "$run-recheck/report" --plan direct-plan.json
```

完整插件检查需在第一条命令加 --jvm。会用当前已审多仓依赖，核对原始指纹，在无网络、无用户目录、无项目挂载的独立进程内逐站转换或调用。工具依赖见 [maven.lock](jvm/maven.lock)。一次只将计数和状态带回宿主。原生库、依赖 WebView 和动态联网的步骤可能无法完成。插件离线返回行不计在线成功。只有授权的公开请求由 Python 端发出。原站字段缺失时不猜测私有接口。

同一批次可加 --plugins 旧依赖目录复用已审核包，配置与依赖映射须匹配。--jvm-results 指向已完成的 JVM JSONL，核对站点、包和检索词指纹。--scripts 接受 [静态脚本快照](../audit_tools/scriptcheck/README.md)，--literals 接受[原站复核](../audit/原站复核.md)已有的审核映射。缺少包时无法重查代理方法声明，相关条目回到待确认。重放 Python 时保留相同 --plugins、--scripts、--literals，去掉 --jvm 和 --jvm-results。Python 复验只读静态声明。不能通过复验清单导入任意代码。

完整核对后，运行 `python3 -m unix_tvbox.migration "$run/current" "$run/report"` 生成 DEX 台账。若使用 --plugins 旧依赖目录，首个参数改为该目录。按实际包和类分组，不将同组测试结果复制给别的站点。

| 模块 | 适配范围 | 不证明的内容 |
| --- | --- | --- |
| hbcms.Spider | XML、JSON、HBcms10CAT 公开子集、type 4 部分请求 | 任意插件兼容或全站可播 |
| rule_spider.Spider | 已核对的 JS 公开选择规则与网页模板 | 执行第三方 JS、浏览器交互 |
| bili.Spider | 分类和公开检索入口 | 账号功能及实际媒体 |
| channels、parsers | 直播列表、频道去重、JSON 和静态 HTML 解析入口 | 每个频道都已播放，或所有 WebView 解析均可用 |
| media | 限量、无密钥 HLS/TS 及可直接解码的 MP4，视频帧变化和时间戳 | X3 硬件解码速度、HDR 或长播稳定性 |

[独立 Android Python 候选](../player/py_cms.py) 仅支持绑定过的 HTTPS 接口和媒体主机，尚未获 APP 内实播验收。Unix 验证器及测试清单不可直接填入 TVBox。

## 复验与发布边界

- 每主机串行，最小间隔一秒。重复 URL 命中同批缓存，多个列表共享同一条直播解码任务。DNS、连接或服务异常连续三次后停止该主机余下任务，标为 HOST_STOPPED。超时限制覆盖 DNS 和响应读取。不会重定向到其他站点。
- 正式联网轮次使用新工作目录。旧 HTTP 缓存保留失败结果，重放用来检查代码变动，不能当成重新测了网络。只分享 report 下审核过的文件。缓存含站点原始响应、依赖或小段媒体，勿上传。明细中的耗时可能包括本机排队、缓存读取和限速等待。
- HTML 支持按代理判定和阶段筛选。全部条目.csv 逐项对应 evidence.jsonl。进程中断时查看 progress.jsonl。完成后它改名为 completion-order.jsonl。仓库内只保留一份按编号排序的证据。
- python-plan.json 包含有 Python 适配路径的站点，允许只覆盖部分阶段。direct-plan.json 只含有直连候选者，需继续看出帧和长播证据。代理入口、必须代理、声明待核、网盘单独列出。XML/JSON 原生站点可以不加载任何插件。
- 测试程序不自动发布。经明确选择后，`python3 -m unix_tvbox.promote WORK REPORT --entry L05-S013` 会预览增量，只允许已核对的原生站点，并检查来源、指纹、阶段、直连、解码和线上原始版本。此旧命令只允许预览。使用 `unix_tvbox.pipeline` 做通用规则校验与 Android 验收，并由它更新正式订阅。
- 回归命令为 `python3 -m unittest discover -v`。私有快照测试可传入 X3_JS_SNAPSHOT 和 X3_PROXY_SNAPSHOT 两个环境变量。
