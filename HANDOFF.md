# TVBox X3 开发交接

更新于 2026-12-26。下一项工作是继续适配[待适配表](audit/待适配.csv)，保持正式订阅稳定。先从这份文档开始，README 和 XIAOMAO 中标为历史的预览与发布命令仅用于追溯。

## 先确认分支

| 工程 | 分支和当前基线 | 用途 |
| --- | --- | --- |
| TVBoxOS-Config | [feature/video-discovery](https://github.com/jxzy999/TVBoxOS-Config/tree/feature/video-discovery) | 此处开发 Unix 程序、通用规则、验收和发布流程，维护表格 |
| TVBoxOS | [JMGO-X3 · 21bca53](https://github.com/jxzy999/TVBoxOS/commit/21bca539acfce106f7ab439667106fc3096688c9) | X3 1.1.5，API 23，Python32，包名 `com.github.tvbox.osc.jun.x3`。见[设备与构建说明](https://github.com/jxzy999/TVBoxOS/blob/JMGO-X3/docs/JMGO-X3.md) |
| 正式订阅 | [publish · d40f4ee](https://github.com/jxzy999/TVBoxOS-Config/commit/d40f4ee13c7e623fbc9c19e02461c80e98ae3c05) | APP 填写[固定配置地址](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json)。仅发布通过验收的产物 |

正式配置当前有两个原生 JSON 点播站（`L05-S013` 和 `L05-S051`）、18 个直播列表、0 个外部解析器。搜索、快搜和筛选关闭。未下发上游 JAR、DEX、JS 或 Python 插件。直播列表数不能当作已出画频道数。此次交接只推开发分支。

## 从干净环境接手

在 Linux 上使用 Python 3.11+ 和 lxml。若已有本分支，先确认本地改动，再快进更新。下列核对命令只读仓库内的表格，不联网、不播放，也不写入新的核验时间。

```sh
git clone -b feature/video-discovery https://github.com/jxzy999/TVBoxOS-Config.git
cd TVBoxOS-Config
python3 -m unix_tvbox.pending
python3 -B -m unittest unix_tvbox.test_pending unix_tvbox.test_app_rules \
  unix_tvbox.test_bili_rules unix_tvbox.test_web_rules
```

完整环境依赖及演示见 [Unix 工具说明](unix_tvbox/README.md)。全量回归用 `python3 -B -m unittest discover -v`。交接环境提供了 `X3_JS_SNAPSHOT` 和 `X3_PROXY_SNAPSHOT` 两个私有快照，324 项通过。其他环境可能跳过可选快照测试。没有旧缓存时，先读表和编写小型本地样例。

## 当前工作量

上游 19 条线路有 14 条成功读取。共录入 957 条点播配置，可能存在重复站点。159 条网盘、疑似或混合授权入口单列。24 条已经能生成生产流程的规则草稿，其中 22 条暂缓，2 条通过并发布。还剩 **774 条待适配**。详见[上次发布和 Android 实测](unix_tvbox/results/2026-12-26/README.md)。

本轮只在缓存上做适配研发，以下三类新增模块与生产流程分开。112 条生成了离线检查计划，139 条只归类，523 条没有新的适配器。未取得新的媒体候选，未执行新站的 Android 播放验收。

| 工作组 | 条目 | 可离线重放 | 进度和下一步 |
| --- | ---: | ---: | --- |
| [网页模板](unix_tvbox/web_rules.py) | 15 | 15 | `L12-S059` 取得 34 个选集链接，首个为 iframe。`L13-S096` 取得跨线路 1,963 个选集链接，首个依赖非明文播放器。链接数可能含同集多线路。优先补首页、详情身份和播放交接测试。不要把 iframe、重定向或栏目页当媒体 |
| [B 站菜单](unix_tvbox/bili_rules.py) | 108 | 65 | 42 套不同菜单，共 1,763 个分类，882 个有筛选。53 条分类请求遇到访问策略限制，12 条缺可测分类词，43 条没有可用菜单。只计静态菜单能力 |
| [App 公开入口](unix_tvbox/app_rules.py) | 128 | 32 | 共 14 个不同入口。11 条引导 JSON、6 条引导 URL、1 条 HTML、14 条缓存错误。其余为 51 条依赖插件、33 条仅别名、11 条无扩展、1 条入口冲突。优先对有明确公开接口的同类做适配 |
| 待开发 | 523 | 0 | 上轮路径为 505 条 JVM 隔离、14 条 JS 规则、3 条依赖缺失和 1 条 Python 静态检查。缺少本轮适配器的行保留原证据，未补造时间 |

## 接着做哪几步

1. 按 `id` 与 `hash` 对照[核验表](audit/核验表.csv)、[资源总表](audit/resources.csv)与[历史](audit/复验历史.csv)。同一编号换了内容需要重新匹配。待适配表的 `at` 为本轮离线操作时间，空白表示本轮未执行。`planHash` 只标识试验计划。采样和网络时间请查原证据。
2. 按[DEX 迁移台账](unix_tvbox/results/2026-12-26/DEX迁移台账.csv)中的包指纹和入口类分组。在剩余 505 条 JVM 条目里有 443 个这样的组合。可先看同实现覆盖 7 条的 `csp_NiuLai`、各 4 条的 `csp_XPath` 和 `csp_HBSportAiCAT`。共享代码，但每条配置分别验收。将网盘授权保持单列，代理依赖、直连和未知分别记录。
3. 参照上述三个模块实现 `compile_rule(source, data)` 与 `probe(rule, client, keyword)`，在 [pending.py](unix_tvbox/pending.py) 注册并补本地测试。仅提取声明式数据。首页、搜索、分类、详情、选集、解析、媒体、解码逐项记结果。遇登录、授权、访问拒绝、私参或未知脚本时保留具体原因。
4. 对已能获取真实媒体的模板，再完善 [universal.py](unix_tvbox/universal.py)、[安卓请求对照](unix_tvbox/x3_wire.py)和 [pipeline.py](unix_tvbox/pipeline.py) 的验收路径。检查模板、站点、媒体及应用版本匹配。原来通过且未变的记录沿用，发现巡检退化或依赖变化再补测。不要直接把试验计划放入订阅。
5. 授权的公开测试源需先有 Linux 解码证据，再经专用 Android 6 模拟器打开该站、选片，确认首帧、渲染计数和进度推进。WebView 依赖必须测真实路径。原来的自制页面只证明演示流程可跑。模拟器结果不能替代 X3 硬解、HDR 或返回前台条纹的真机复测。

## 有私有缓存时重放

`RUN` 是一次匹配的 Unix 上游采集工作目录，包含 `current/`、`configs/`、`bili/more/` 和 `http/`。额外缓存目录用可重复的 `--cache`。首次检查时可以不加 `--record`，实际复验时加上它，将带 UTC 时间的结果追加到历史，保持已有的实测时间和验收结论。命令只接受新输出文件。

```sh
umask 077
: "${RUN:?请先指定匹配的上游采集目录}"
out="$(mktemp -d)"
python3 -m unix_tvbox.pending --run "$RUN" --out "$out/pending.csv" --record
git diff --stat -- audit
```

检查输出并确认整批覆盖后，再用新 CSV 更新 `audit/待适配.csv`。快照和核验表的编号或指纹不符时会中止，保留旧表。不要把不同批次的响应混在一起。未携带原站缓存的 Git 克隆仍可以核对已提交的表、运行单元测试和阅读脱敏证据。不要将私有缓存、运行目录、外置插件、原始设备日志和签名材料提交到公开仓库。

## 日常维护和发布

从配置仓库根目录运行。固定使用同一私有 `X3_HOME` 保存状态和回放缓存。先读[自动化操作说明](unix_tvbox/自动化.md)，按需准备专用模拟器。下面的预览会联网读取已审上游，且会更新本地核验表，不推送。

```sh
export X3_HOME="${X3_HOME:-$HOME/.local/share/tvbox-x3}"
sh unix_tvbox/x3.sh preview
```

- `preview` 用于检查新增和变更。查看本轮目录里的 `conversion.json`、`pending.json`、`observations.json` 和候选差异。需要刷新完整上游依赖快照时，另看 [upstream.sh 说明](unix_tvbox/README.md)。日常增量不需要全量重采。
- `patrol` 从线上订阅重新逐条检查，仅在安排巡检时使用。它会主动复测已发布项。日常增量会复用通过记录。
- `publish` 和 `cycle` 会写正式分支。新增站点须在已正确配置的 `X3_EMULATOR` 上完成验收。自动下架默认关闭。不要混用历史发布入口。发布后回读固定链接、比对提交、确认原有直播和已通过站点未误删。
- 每次交班说明变更分支和提交号、沿用数、新测数、验证层级、阻塞、发布增删和下一批编号。当前没有新增定时任务。

## 17:47 续接（开发分支，正式订阅不变）

已增加 [续测分组表](audit/续测分组.csv)、[网盘授权单列](audit/网盘授权单列.csv)、[代理依赖单列](audit/代理依赖单列.csv)，均由历史证据按指纹核对生成，不代表重测。参见 [本轮测试和阻碍](unix_tvbox/results/2026-12-26-continuation/README.md)。有匹配的私有缓存时，可以用 `pending --run "$RUN" --out "$out/pending.csv" --entry L12-S059 --record` 只复验指定条目，或用 `--group App` 限定交接表中的分组；输出仍包含全量待适配队列，仅追加实际复验行。原有两个已发布站点和历史验收时间保持不变。新 App CMS 候选规则仅测试缓存中的显式公开原生 JSON 接口；不将引导地址或私有协议转换为可发布站点。

## 17:54 小批次持久化

新增 pipeline 定向 `--entry`（每批 1 至 10 条，严格匹配原台账；仅预览，与 `--push` 互斥）。局部台账更新保持其他行和原成功记录，并核对/修整待适配索引。见 [批次检查点](unix_tvbox/results/2026-12-26-batch-checkpoint/README.md)。每累计 10 个实际新增或实测验证站点才对外汇报，合成数据、分组和历史复用单独计算。当前没有新增真实验收，不能用新测试数替代站点数。

## 20:03 独立重建复查

见[独立重建检查](unix_tvbox/results/2026-12-26-rebuild/README.md)。旧缓存不是必需条件；重新采集授权上游并匹配指纹即可，但公开台账的哈希无法还原原始地址。已从 Google 官方索引下载校验 Android SDK、API23 镜像，创建新 AVD 并尝试启动；当前云主机无 KVM/CPU 虚拟化支持，x86 模拟器未启动。APP 源码已独立克隆，未完成实播。本轮新增真实验收 0，正式订阅不变。
