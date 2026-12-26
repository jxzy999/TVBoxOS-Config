# 坚果 X3 多仓核验与单线路发布

**当前 X3 订阅** 已在 [publish 分支](https://github.com/jxzy999/TVBoxOS-Config/commit/d40f4ee13c7e623fbc9c19e02461c80e98ae3c05) 加入两条经 Android 6 模拟器缓存回放验证的原生 JSON 点播，保留 18 个直播列表。两条都不支持搜索。旧预览和旧计数见下文。

[通用规则与日常运行](../unix_tvbox/自动化.md) · [逐站结果](../unix_tvbox/results/2026-12-26/README.md) · [资源总表](../audit/resources.csv) · [复验历史](../audit/复验历史.csv)

## 历史流程与预览


[Unix 插件复核流程](Unix精选.md)使用 Python 3.11+ 和 lxml。运行 `PLUGINS=1 LIMIT=100 sh audit_tools/unix_run.sh --online "$HOME/x3-runs/$(date +%Y%m%d-%H%M%S)"` 生成逐站表和两档本地试用配置。检查 `plugins.tsv` 了解缺失阶段。网盘和疑似授权类单列，跳过调用和合并。 [上轮逐站复核](recheck/README.md)保留 957 个条目，8 站通过清单双测，另 10 站可供试查目录。以下旧版预览与早期数据留作对照。

**2026-12-26 快照**　联合预览含 16 个点播目录、11 份上游直播清单和 1 个自采「发现片库」。原版 X3 1.1.3 在 Android 6 云模拟器中成功导入。**本轮没有上游条目通过在线实播验收，未更新公开订阅。**

交付包的 `历史目录预览/config.json` 是本地目录预览，含第三方公开地址。导入前保留旧配置。它只保存入口，节目仍须访问原站。「发现片库」指向 GitHub 的 `publish/discovery.m3u`，本地预览不会更新该线上文件。检查应用导入和回放两段本地样片的方法见[离线回放](../audit_tools/replay/README.md)。

## 查表与结论

| 文件 | 核验范围与结果 |
| --- | --- |
| [线路](lines.csv) | 多仓 19 条线路，14 份配置可读。另 1 份返回 JPEG、2 份跳转到未审核目标、各 1 份返回 401 和 403，内部资源仍未知。 |
| [站点](resources.csv) | 上次 957 个条目均保留。前 16 列为历史，包括 116 条完整运行记录。本轮看「本轮模拟器」「核验结论」「发布判定」等列。画质标签来自声明。 |
| [其他入口](extras.csv) | 33 份直播清单、91 项解析服务、2 段自采样片。解析服务仅检查配置。 |
| [频道](channels.csv) | 18 份清单在 X3 解析器中返回 221 个分组，含 1 个空组。离线重建 11,822 条频道、15,766 次地址引用。各清单三项总数均与模拟器一致。保留跨清单重复，所有频道均未实播。 |
| [设置](settings.csv) | 14 份配置中 16 类设置共 473 行，含 1 个空数组。仅保留字段、类型、可公开标签和指纹。 |

按线路和原始顺序定位，例如 `L05-S006` 表示第 5 线第 6 个站点，`L`、`P` 后缀分别用于直播和解析。上游共 1,081 个入口，1,080 个通过配置检查，`L12-L001` 缺少有效直播入口。[汇总](summary.json)和[逐条事件](evidence/android.jsonl)可对照复查。

- **直接接口**　20 个中 18 个目录和单条详情在主机及 Android 均可解析。另 1 个地址无效，1 个返回 302。直播中 18 份能解析，17 份满足预览筛选。按响应指纹去重后保留 16 个点播、11 份直播。见[合并对应表](evidence/selection.json)。
- **插件与脚本**　937 条依赖中，919 条启动了 DEX 隔离检查，917 条有结果。62 条返回本地列表、222 条仅初始化、262 条初始化异常、145 条入口未加载、226 条超时。另 2 条中断，见[备注](evidence/notes.json)。15 条脚本有检查结果，1 条 JS 编译成功、13 条缺导入、1 条 Python 仅通过主机语法检查。另有 3 条依赖未取得。离线宿主和约 3 秒调用时限会影响结果，不能据此判定公网可达性或安全性。预览排除全部插件、脚本和解析器。
- **应用测试**　[原版应用缓存证据](../audit_tools/replay/evidence/config.json)显示输入文件、回环请求与应用缓存的 SHA-256 相同，首页显示首个站点。[自采解码](../audit_tools/video/evidence/results.json)与[原版应用回放](../audit_tools/replay/evidence/noaa-playback.json)均看到两段 NOAA 无声样片出画并推进。后者走本地直播列表，截图匹配源帧 2→9、2→8。切台期间出现黑帧，第二段传输两次。样片各 8 秒、1000×568、6 fps，无法推断真机长播、4K、HDR 或掉帧表现。

## 重跑一轮

在配置工程源码根目录执行。需要 Python 3.11+、Git、JDK 17、Android SDK 33、Build Tools 35.0.0、adb 和安卓工程 `JMGO-X3` 分支。保留旧版证据，每轮在独立工作副本操作。采集主机按已审核地址联网，原始下载、日志、签名文件及测试 APK 只保存在私有目录。交付包不含这些输入。入口或条目变化时先复核 ID、名称和允许地址，禁止沿用旧实播结论。

### 1. 采集与核对

```bash
set -eu
umask 077
W="$(mktemp -d)/run"
python3 -m unittest tests.test_x3_audit audit_tools.scriptcheck.test_stage
python3 -m audit_tools.collect --out "$W" --online --dependencies
python3 -m audit_tools.catalog_probe --configs "$W/upstream" --matrix audit/resources.csv \
  --out "$W/metadata" --online --keep-bodies
python3 -m audit_tools.live_probe --configs "$W/upstream" --out "$W/livecheck" --online --keep-bodies
```

可用 `python3 -m audit_tools.collect --out "$W-recheck" --offline "$W"` 离线复算依赖。首次快照有 36 条声明 MD5 且全部匹配，901 条未声明。校验和只用于核对文件内容。未经审阅的新来源留待复查。

### 2. 模拟器隔离运行

仅用无账号、无私人数据的临时 ARMv7 API 23 云模拟器。**全程断开模拟器公网，先核实 IPv4 和 IPv6 路由均为空。** 只在该隔离环境运行第三方 DEX，结束后废弃镜像。先将 `ANDROID_SERIAL` 设为目标模拟器编号，导出环境变量 `ANDROID_SERIAL` 和 `ANDROID_HOME`。用绝对路径设置 `SRC`（X3 工程中 `app/src/main/java/com/github/tvbox/osc`）、`GSON`（2.10.1 JAR）、`X3_APK`、`QUICKJS_AAR` 和 `QUICKJS_JAR`。QuickJS 版本见[脚本检查](../audit_tools/scriptcheck/README.md)。

```bash
test "$(adb shell getprop ro.kernel.qemu | tr -d '\r')" = 1
test "$(adb shell getprop ro.build.version.sdk | tr -d '\r')" = 23
test -z "$(adb shell 'ip route; ip -6 route' | tr -d '\r')"
python3 -m audit_tools.stage "$W"
bash audit_tools/android/build.sh "$W/probe" "$SRC/api/ConfigDocument.java" "$GSON"
adb install "$X3_APK"
adb install "$W/probe/probe.apk"
adb shell am start -S -n org.x3.audit/com.github.tvbox.osc.api.Check
```

等画面显示 `Completed`，再执行以下命令。单台可完整跑一轮。分机时各机先跑完整配置检查，再以 `--groups` 分配不同依赖组的首个 ID，`--output` 指定各自事件文件，汇总时把全部文件传给 `--events`。保留中断项，复查后按需用 `--retry` 指定 ID。

```bash
python3 -m audit_tools.run "$W" --serial "$ANDROID_SERIAL" --output events-avd.jsonl
bash audit_tools/scriptcheck/build.sh "$W" "$QUICKJS_AAR" "$QUICKJS_JAR"
python3 audit_tools/scriptcheck/run.py "$W" --serial "$ANDROID_SERIAL"
bash audit_tools/replay/replay.sh "$W/replay" "$W/livecheck" "$SRC" "$GSON" "$W/replay.json"
```

核对本轮 ID 和哈希后，将 `$W/replay.json` 复制至本轮工作副本的 `audit_tools/replay/evidence/results.json`。自采片库读取 `config.publish.reviewed.json` 的已审核直链和解码证据。新增素材须同步核对来源、使用许可、文件指纹和出画。同样用独立的离线模拟器，按 640×360 RGB565 配置，主机准备 curl、FFmpeg 和 NumPy，执行 `bash audit_tools/video/run.sh`。核对其输出目录中的 `evidence/` 后再更新 `audit_tools/video/evidence/`。

### 3. 汇总与试看

```bash
python3 -m audit_tools.report "$W" --events "$W/events-avd.jsonl"
python3 -m audit_tools.release "$W"
```

汇总会校对历史矩阵、配置指纹和运行事件，更新 `audit/`。有 Node.js 和 `@oai/artifact-tool` 时可用 `node audit_tools/workbook.mjs audit "$W/X3.xlsx"` 导出工作簿。预览位于 `$W/merged/config.json`，按[原版 X3 测试步骤](../audit_tools/replay/README.md)单独核对缓存和画面。

## 正式发布

每个候选都要用有权播放的内容单独验收。将 X3 导出的原始日志存为 `$W/playback/<条目ID>.jsonl`。自采测试片不能代替上游验证。日志不含标题或 URL，复核人须现场记录所选条目、会话和播放器编号。直播按清单审核，抽测一个频道不能证明全部频道有效。

在私有的 `$W/approvals.json` 中以条目 ID 为键，只列允许公开的资源。每个值包含从当轮 `merged/selection.json` 核对的 `hash`、`response`，原日志文件 `logSha256`、会话 `run`、整数 `player`，并在授权和隐私分别审查通过后将 `rightsReviewed`、`privacyReviewed` 设为 `true`。

[发布器](../audit_tools/release.py)要求采集记录在 7 天内，实播发生在采集之后。直播还须匹配同一份模拟器清单。对应的 [Media3 日志](../audit_tools/playback.py)须有唯一开始和结束、首帧、播放类型一致、无拖动及加载、播放器、编解码错误。同一连续采样段须处于就绪播放状态、渲染帧增加，实际时间和播放位置均推进至少 30 秒。

```bash
python3 -m audit_tools.release "$W" --approvals "$W/approvals.json"
```

复核 `$W/release/` 的内容。仅在确认允许对外发布后，运行 `python3 -m audit_tools.release "$W" --approvals "$W/approvals.json" --push`。它校验 Git 远端、历史数量及片库，向 `origin/publish` 分发静态文件。审核为空、证据过期、资源变化或数量异常时保留线上版本。固定订阅为 [GitHub Raw 单线路配置](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json)。不要将本地预览或私有工作目录直接提交。
