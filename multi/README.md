# 多仓采集与三天刷新

`tvbox-multi` 独立维护公开订阅。只需一台能联网、装有 Python 3.11 或 3.12 和 Git 的 Linux 电脑。采集器按次运行，生成物是静态文件，不需要常驻服务、Android 模拟器、第三方插件或私有 API 密钥。

## 日常运行

在本分支的仓库根目录运行以下命令。只有最后一条在到期时下载上游文件。

```bash
python3 -m unittest tests.test_multi
python3 -m multi.review
python3 -m multi.verify feed
python3 -m multi.refresh --check-due --by-day
python3 -m multi.refresh --if-due --by-day
```

- `--if-due --by-day` 比较上次成功完成的 UTC 日期和今天。每天调用一次即可，前两天跳过，日期差达到三天再重新拉取。跨月、跨年和闰日沿用同一规则。运行耗时不同，两次采集的实际小时数可能略有出入。
- `--if-due` 严格按上次成功完成时间加 72 小时判断。每天只检查一次时，刚好差几分钟也会顺延到下一次检查。
- `--check-due` 只返回 `true` 或 `false`。加上 `--by-day` 使用自然日口径。
- `--force` 立即拉取一次，适合新建分支、手动补跑或验证新增上游。它仍然执行完整的输出校验和异常降幅保护。
- `--hold 主机名` 可重复使用，暂停指定来源的网络请求。工作目录里的同轮成功记录仍可读取。
- `--outage-retries 2` 允许这一次采集在大范围断网后最多恢复两次，每次先等五分钟。默认值为 0。此选项不影响三天间隔，也不会在校验失败时重试。

脚本成功后只替换本地 `feed/`。日常更新只提交这个目录。手工审核种子变更时另行提交 `multi/seeds.txt`。不要把整个工作区一起加入 Git。

```bash
python3 -m multi.verify feed
git status --short -- feed
git add -A -- feed
git diff --cached --check
git commit -m "更新公开多仓与本轮核对记录"
git push origin HEAD:refs/heads/tvbox-multi
```

## GitHub Actions 接入

[工作流样例](examples/refresh.yml.example) 以普通文本保存，在此位置不会运行。GitHub 的计划事件只读取[默认分支上的工作流](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)。本项目默认分支为 `feature/video-discovery`。实际启用时的目标路径是默认分支的 `.github/workflows/tvbox-multi.yml`。无需把整个多仓分支合到默认分支。

样例每天 UTC 02:17（北京时间 10:17）先读本仓时间记录，仅在到期时拉取上游。举例来说，12 月 30 日成功，下次在 1 月 2 日到期。GitHub 可能延迟执行。定时入口与手动入口共用并发锁，只有手动勾选强制刷新才会跳过间隔限制。

采集任务只读本仓，检出时不保留写凭据。它只上传通过校验的 `feed/`。独立的发布任务再校验一次，检查分支头未发生变化，只把 `feed/` 提交到 `tvbox-multi`。不强推，不写 `publish`，不修改 Android 仓库。仓库必须允许该发布任务写入分支。失败时远端成功时间不变，下次检查仍可补跑。

## 收集和更新上游

[种子表](seeds.txt) 每行一个公开文档地址，以 `#` 开头的行是说明。常规刷新读取当前地址的最新内容，随后跟随新增的多仓和子线路。GitHub 搜索、项目目录扫描与日常刷新分开，避免每三天反复扫描数千个完整项目。

[初次发现统计](discovery.json)和[候选项目表](upstreams.csv)记录这次公开项目搜索的范围。GitHub 读取递归目录，过大时只取根目录。GitLab 和极狐 GitLab 读取公开项目的根目录首屏。目录状态 `OK` 只说明取得了目录，`ROOT_ONLY` 表示回退到根目录，`PENDING` 表示尚未读取。相同文件会先按 Git 对象去重，镜像项目可能没有独立的刷新起点。经多仓递归展开后，还可能找到不在初次搜索里的项目。最新贡献以 [projects.csv](../feed/ledger/projects.csv) 为准。

1. 读取公开的 `urls`、`storeHouse`、`sourceUrl`、相对路径、JSON、部分 JSONC 和明确标注的订阅链接。按重定向后的实际地址解析相对引用，按规范地址去重，阻断自引用和循环。
2. 只接受公开 HTTP 或 HTTPS 文本。不读取登录区，不收集用户授权，不使用上游提供的请求头，不执行 JAR、DEX、JS、Python、WebView 或原生库。跳过私有地址、带凭据或查询参数的订阅、媒体文件、插件包和无法辨认的内容。
3. 同轮已下载的文件只读本地副本。每份配置上限 3 MiB，默认展开六层、最多三万个文档。普通主机每轮最多取 200 个文档。达到全局预算时终止并保留前版。遇到 429 或要求稍后再试的响应即暂停该主机。连续出现 GitHub Raw 网关异常时停止发布。
4. 提取原生 XML、JSON 采集接口及明确公开标准地址的 `csp_HBcms10CAT`。接口仅保留白名单字段。按协议类型和规范地址去重，单次读取同址目录，分别按声明的格式解析。分类或节目有合法编号及名称才进入本地分组。每组最多 20 站，优先分散不同主机。
5. 对允许搜索且目录有效的接口，按 X3 的 XML 或 JSON 参数用“中国”取一次搜索样本。必须有编号且标题包含关键词才算命中。无匹配不代表搜索失效。普通搜索保留上游声明，快捷搜索仅对允许且命中的接口启用。
6. 直播只检查公开 TXT 或 M3U 清单前 64 KiB。至少两个不同的公开频道地址才列入可读候选，短表最多 60 项。不会读取频道内容、视频或音频。完整直播索引保留未确认项。
7. 准备独立的上游索引，对 X3 读取使用的字段做结构检查。忽略空格、注释及对象键顺序差异，保留数组顺序和相对依赖的基准路径。原仓仅引用来源地址。带网盘或代理标识的混合原仓另列。识别依据是配置声明，无法证明每个节目都需要授权或代理。
8. 对暂时失败的来源保留一次历史摘要并标记。失效的原仓地址不会进入本轮可选原仓。既有标准接口须在本轮重新读到目录才会进入分组。主动撤下、明确拒绝访问和已删除的引用不靠历史强行恢复。没有目录证据或核心覆盖量降到前轮一半以下时，拒绝用残缺结果替换现有文件。

### 增补 GitHub 候选

可直接在种子表中加一个已公开的订阅，或按下列步骤从公开项目目录生成待审列表。也可以自行提供包含 `repo` 和 `branch` 字段的 JSON 数组。公开 GitHub API 有匿名调用额度，扫描器在接近限额时停止。有同轮记录时，目录和内容扫描会跳过已处理项。

```bash
WORK=$(mktemp -d)
python3 -m multi.register search "$WORK/projects.json" --query "TVBox 多仓"
python3 -m multi.discover "$WORK/projects.json" "$WORK/trees"
python3 -m multi.bootstrap "$WORK/projects.json" "$WORK" --per-repo 24
python3 -m multi.register merge "$WORK" "$WORK/new-seeds.txt"
diff -u multi/seeds.txt "$WORK/new-seeds.txt"
```

GitHub 扫描只读取公开目录和候选文本。按 Git 文件对象去重，核对内容是否与目录条目相符。审核新增地址后再更新种子表。对其他托管平台，可以直接在种子表中加入公开的原始文件地址。目录与下载阶段各自在工作目录中记录服务端暂停时间。连续多次网关故障也会暂停，恢复后只读尚未取得的部分。`multi.bootstrap --limit` 只计算未处理文件。

如果已在同一私有工作目录中递归拉取过候选文件，可以用下面的命令复现首轮筛选。它离线读取本轮内容，保留已登记的地址、项目目录中直接找到的点播和直播配置、各级多仓索引，以及能沿引用找到站点、直播或解析配置的说明页和链接表。只有循环引用或只指向未取得文档的说明页不会自动加入。原仓的普通子线路仍会随父仓更新。

```bash
python3 -m multi.register merge "$WORK" "$WORK/expanded.txt" --expanded --additions "$WORK/added.csv"
diff -u multi/seeds.txt "$WORK/expanded.txt"
```

首发后的[增量记录](additions.csv)以 [首发时的采集范围](https://github.com/jxzy999/TVBoxOS-Config/blob/81e6ec4b970d677c6c7a1c0725adf6d9239ffad1/multi/seeds.txt) 为基准。可通过 `--seeds` 指定对比基准。登记时间按初次读取该文本的 UTC 时间记录，文件摘要可用于识别镜像。数量按声明统计，尚未对新增文档做播放验证。查找本轮实际处理情况时，用文档编号关联 [attempts.csv](../feed/ledger/attempts.csv)，层数为 0 表示该地址是本轮起点。扩充采集范围不更新 `feed/` 或三天计时，下一轮刷新直接读取最新种子表。

### 离线核对采集范围

`python3 -m multi.review` 对比项目目录、采集起点、增量表和统计数据，检查重复、记录时间、公开地址和声明数量的格式。该命令只读取文件。核对通过后再提交采集范围的变更。日常刷新无需重新搜索项目。

若要验证首发时的每个入口都保留了，可在 Git 检出目录中导出当时的起点。若还保留登记这批入口时的原始下载缓存，可在最后一条命令后加 `--archive "$WORK/work"`。程序会重新计算每个新增文档的摘要、解析结果和各类声明数。原文缓存只保存在本地。

```bash
BASELINE=$(mktemp)
git show 81e6ec4b970d677c6c7a1c0725adf6d9239ffad1:multi/seeds.txt > "$BASELINE"
python3 -m multi.review --baseline "$BASELINE"
```

### 可选的 GitLab 与极狐 GitLab 搜索

沿用刚才的私有目录。下面的命令只查询公开的 TVBox 项目，从每个项目的默认分支根目录最多选 24 份候选文本。上游返回登录跳转时停止追踪该地址。遇到平台限流会记录暂停时间，再次使用同一个工作目录可以读取这一记录。无需提供访问令牌。

```bash
for host in gitlab.com jihulab.com; do
  python3 -m multi.labs scan "$host" "$WORK" --pages 6 --limit 50
  python3 -m multi.labs plan "$host" "$WORK" --new-content
  python3 -m multi.labs read "$host" "$WORK" --limit 50 --new-content
done
python3 -m multi.register merge "$WORK" "$WORK/new-seeds.txt"
python3 -m multi.inventory "$WORK" "$WORK/review" --seeds "$WORK/new-seeds.txt"
```

`scan` 的上限是本次增量读取的项目目录数，`read` 的上限是本次下载的候选文件数。搜索页每页至多 100 个项目。后续批次可以复用当前工作目录，跳过已经获取的目录和文件。订阅的三天刷新使用单独的新工作目录。

平台额度较低时可在 `scan` 或 `read` 后加 `--interval 65`，同一进程内两次请求的开始时间至少相隔 65 秒。该参数只能降低访问频率，不会提前结束服务端要求的等待时间。不要对同一平台同时启动多个采集进程。

`plan` 离线统计候选文件的进度。用 `--new-content` 时，程序会在同一工作目录查找其他平台已取得的正文，核对内容摘要并重算 Git 文件编号。只有与当前目录所列文件一致时，才会将未请求的副本标记为 `DUPLICATE_CONTENT`。这个标记不能证明镜像地址可以访问。相对路径可能随镜像地址发生变化，若需要补查这些地址，可去掉 `--new-content` 运行 `read`。

`NEW` 表示尚未读取。`RETRY` 表示有一次 429 记录和对应的暂停时间。服务允许恢复之后，下载阶段会对这个地址补查一次，保留第一次限流的时间和结果。若仍限流，暂停整个主机，不循环补查同一个地址。

平台暂停时，私有工作目录中的 `gitlab-pause.json` 或 `jihu-pause.json` 记录请求时间、最早恢复时间和原因。目录接口返回明确的拒绝状态时，在对应项目留存记录，不对该项目反复请求。返回 429 时，恢复后继续本条并保留上次限流时间。若接口已成功返回但剩余额度很低，先保存该条结果，再暂停后续请求。暂停期间没有发出请求的项目保留为待查。

`multi.inventory` 只统计本次搜索工作目录包含的候选项目，支持单独运行。它生成 `upstreams.csv` 和 `discovery.json`。目录记录时间来自扫描记录，早期批次使用本地保存记录的文件修改时间并换算为 UTC，待查项目留空。首次发布的项目表包含多个批次的搜索结果。请保留完整的候选目录数据，避免用单次小范围搜索替换完整候选表。日常订阅更新不会重写候选表。

### 核对文件去重和未处理量

[文件核对统计](acceptance/selection.json)按平台记录项目、已选文件和未读数量。可用下面的命令从私有工作目录离线生成。对 GitHub，每个项目先取至多 24 份候选文本，再按 Git 文件编号合并相同副本。若首次选择使用了其他数量，在下列命令后附上相同的 `--per-repo` 参数。

```bash
python3 -m multi.selection "$WORK" --out "$WORK/selection.json"
```

- GitHub 的 `git_download` 是通过项目目录下载的文件，`already_checked_at_url` 是在同一轮递归采集时已取得地址记录的文件。程序读取缓存并核对 Git 文件编号，每个对象只计一次。`CHANGED` 表示正文与目录版本不同，`NOT_TEXT` 表示没有作为文本接收。
- GitLab 与极狐 GitLab 的 `directories_pending` 包含待查目录和上次被限流的目录。`unread_or_deferred` 只包括已选文件中尚未读取和等待恢复的文件，读取新目录后可能增加。
- 结果按平台分别去重。不同平台之间还有相同文件，不能把各平台数量相加当作不同的订阅数。入口数量以 `seeds.txt` 为准，发布数量以当次 `feed/` 为准。

### 直播清单的文件对照

[首轮对照表](initial-live.csv) 把订阅地址的直接读取结果和公开项目文件中的文本证据并排列出。只对照能精确关联到 GitHub 公开目录、分支、文件路径及文件对象的 TXT 地址。多个副本可以对应同一个文件对象。表中记录样本大小、读取时间和结果，不保存频道内容。

“仅仓库有清单”表示仓库样本中有至少两个不同的公开频道地址，直接读取未确认。“均未确认”表示两个样本都没有达到条件。仓库中有文件不能证明订阅地址可达。这项补充核对不会修改短表或将失败记录改成成功。首轮文件对照保留原时间，后续每轮直接读取的结果在 [live.csv](../feed/ledger/live.csv)。

```bash
python3 -m multi.file_check "$WORK" feed "$WORK/comparison.csv"
```

该命令离线读取本轮目录和已下载的 Git 文件，重新核对文件大小与 Git 对象编号，再检查开头 64 KiB。可选的补充输入是可信 GitHub 文件读取工具在同轮导出的 `$WORK/git-prefixes/<对象编号>.json`，字段为接口返回的 `sha`、读取时间 `at`（Unix 秒）和文件前 100 行文本 `sample`。只在对象编号与公开目录相同时采用，最多分析 64 KiB。部分文本无法独立校验完整文件的哈希，表中用“公开文件前 100 行”区分。原文样本仅留在私有目录，不能提交。

### 同轮恢复和离线重建

不传 `--work` 时默认用临时目录，结束即清理。需要保存本轮证据时，工作目录必须在仓库外且归自己所有。它可能含有未筛选的上游原文，不要公开或上传为 Actions 构件。断网后可在同一轮内重用该目录。跨轮使用新目录。在线构建拒绝超过 12 小时的工作数据。

```bash
WORK=$(mktemp -d)
python3 -m multi.refresh --force --work "$WORK"
python3 -m multi.refresh --offline --work "$WORK" --output "$WORK/replay"
python3 -m multi.verify "$WORK/replay"
```

离线模式不联网，只写入新的输出目录，不能推进正式订阅的成功时间。对不完整快照，未采集到的证据会显示为未检查。复现历史版本时同时保留当时的种子表和本地缓存。

同轮恢复会复用已有成功记录。云端网关连接失败标记为 `GATEWAY_ERROR`，至少三分钟后再次读取同一工作目录时，最多补查一次。目录、搜索、清单和上游文档都保留补查前的时间与状态。该规则不适用于拒绝访问、限流、普通 503 或明确要求稍后再试的响应。遇到主机限流请遵守其等待时间，需要时用 `--hold` 暂停该主机。

若多个不同主机连续出现相同的云端网关连接错误，采集器会暂停三分钟。连续两次等待后仍大面积失败时，终止本轮并保留现有订阅。普通来源和 GitHub Raw 分开计数，避免把某个站点暂时不可达当成整轮网络中断。

工作流样例对这类中断启用了两次恢复机会，继续使用同一个临时下载目录。服务返回 429 或要求稍后重试时，采集器把暂停的主机写入本轮私有目录里的 `paused-hosts.json`。目录、搜索和直播清单阶段都会遵守这一记录，恢复后也不再请求这些主机。新一轮使用全新的目录。

### 可选的 X3 读取检查

有可信的 `JMGO-X3` 本地 Git 检出、JDK 17 或更新版本、应用使用的 Gson 2.10.1 时，可在 Linux 上运行以下命令。仅编译指定版本的应用配置读取方法、`ConfigDocument` 和小型测试程序。不会加载第三方插件或请求媒体。省略 `--archive` 时只检查生成的本地文件。

```bash
python3 -m multi.x3check --app /path/to/TVBoxOS --rev JMGO-X3 \
  --gson /path/to/gson-2.10.1.jar --feed feed --archive "$WORK/work"
```

## 如何看记录

[本次报告](../feed/README.md) 按文档、配置和接口分别统计。一个项目可以提供多仓，一条线路可能包含很多重复站点。一个主机也可以有不同接口。目录可读、搜索命中、清单有频道、实际播放是不同的证据。本工程不把任何一项换算为视频播放成功率。

引用表保留未产生有效配置的父仓编号。用父仓编号和子文档编号关联拉取记录即可回溯每条关系。`NOT_SCHEDULED` 表示超出本轮层数或单个主机的文档上限。`DEFERRED` 和 `HOST_PAUSED` 表示暂停访问。`GATEWAY_ERROR` 表示云端网关没有连通上游。这些状态都不能断定站点已失效。

| 文件 | 用途 |
| --- | --- |
| [项目表](../feed/ledger/projects.csv) / [多仓表](../feed/ledger/indexes.csv) | 统计项目和每个多仓直接引用的子文档贡献，避免嵌套重复累计 |
| [来源表](../feed/ledger/sources.csv) / [引用表](../feed/ledger/links.csv) | 用稳定来源编号回溯文档及父子关系 |
| [拉取记录](../feed/ledger/attempts.csv) | 包含失败和暂停，未确认的外部地址只记编号 |
| [原生接口](../feed/ledger/native.csv) / [复验记录](../feed/ledger/probes.csv) | 核对来源数量、目录结果、搜索结果和 UTC 时间 |
| [网盘](../feed/ledger/drive.csv) / [代理](../feed/ledger/proxy.csv) / [直播](../feed/ledger/live.csv) | 单列依赖标识和直播清单抽样 |
| [变更](../feed/ledger/changes.csv) / [本轮](../feed/ledger/current.json) / [历史](../feed/ledger/history.jsonl) | 新增、变化、恢复、保留和移除。各轮明细可用 Git 历史回溯 |

原仓属于第三方，来源内容、授权和隐私行为由各自维护者决定。配置可读不能保证其中的插件安全。仅使用自己有权访问的服务。
