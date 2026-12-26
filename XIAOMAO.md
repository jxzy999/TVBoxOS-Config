# 给小毛的任务说明

[开发交接与待适配清单](HANDOFF.md) · 先运行 `python3 -m unix_tvbox.pending` 核对当前表格。

## 当前 X3 任务

使用本项目根目录和同一持久化 X3_HOME。只运行用户安排的模式。日常增量用 `sh unix_tvbox/x3.sh publish`，单独巡检用 `sh unix_tvbox/x3.sh patrol`，需要两步连续执行时用 `sh unix_tvbox/x3.sh cycle`。新站需要指定已准备的专用 X3_EMULATOR。没有模拟器时，只发布仍具有有效验收记录的站点。详见[操作说明](unix_tvbox/自动化.md)。

每轮报告沿用数、新测数、暂缓原因、模拟器通过数、正式新增和移除数、版本及输出目录。不要把失败改为通过，不自动调整授权或加载新插件。默认关闭自动下架。不要与下方旧版发布命令交替推送。

## 以下是旧版工作流说明

[Unix 插件复核流程](audit/Unix精选.md)使用 Python 3.11+ 和 lxml。运行 `PLUGINS=1 LIMIT=100 sh audit_tools/unix_run.sh --online "$HOME/x3-runs/$(date +%Y%m%d-%H%M%S)"` 生成逐站表和两档本地试用配置。检查 `plugins.tsv` 了解缺失阶段。网盘和疑似授权类单列，跳过调用和合并。 分别汇报能还原菜单、能查详情、清单两测通过、实播通过的数量。空白和访问受限不能当作通过。

## 旧版 X3 任务

每次触发执行一轮[多仓核验](audit/README.md)，使用 Python 3.11+ 和新的私有目录。先更新目录与证据，再用 `python3 -m audit_tools.release "$W"` 生成本地预览。汇报站点、清单、实播通过和待复核数量。缺少隔离模拟器、审核记录或当轮日志时，保留[当前公开订阅](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json)，列出未完成步骤。

只有明确获准发布且逐条审核通过后才执行文档中的 `--approvals … --push`。通用任务和 X3 共用 `publish` 分支。不要用 `app.py publish --push`、旧版本回退或直接提交预览替代 X3 核验。无需启动常驻服务或另建定时器。

## 通用采集任务的本地预览

在这台云电脑上执行以下命令。

```bash
cd /workspace/TVBoxOS-Config && python3 app.py publish
```

如果使用另一台电脑，准备 Python 3.10 以上版本和 Git。首次使用时克隆源码，后续复用同一目录。

```bash
git clone --branch feature/video-discovery https://github.com/jxzy999/TVBoxOS-Config.git
cd TVBoxOS-Config
python3 app.py publish
```

- 始终在源码分支运行。只有明确获准发布通用订阅后，才可使用有仓库写权限的 Git 环境。发布时程序会读取远端 `publish` 分支，只在生成文件变化时提交。无需执行 `git add`、切换到 `publish`、手工提交或强制推送。不要把凭据写入远端地址、配置或日志。
- 默认使用 `config.publish.example.json`。用户指定本地配置后，每次都追加 `--config config.publish.local.json`。不要自行扩大允许的来源或启用插件。
- 请持久保存 `data/publish/`。临时工作区可用 `--data /持久目录/tvbox-publish`，所有命令使用同一路径。此目录包含本地历史、复查记录和任务锁，不能提交到 GitHub，也不能与局域网同步共用。

## 运行后汇报

- 退出码为 0 时，读取标准输出的 JSON。`published` 表示已发布，`unchanged` 表示无需更新，均为成功。`preview` 只生成本地预览。汇报 `commit`、`counts.lines` 线路数、`counts.sites` 点播站点数、`counts.lives` 直播列表数、`counts.videos` 直链数和 `candidate_hosts` 待审核视频来源主机数。不要把直播列表数当作可播放频道数。
- 退出码非 0 时，报告本轮失败原因，保留现场，等待下次运行或用户处理。不要上传候选清单、认证信息和本地数据库。若推送期间断网，可在下次运行时重新比较远端状态。
- 同一状态目录不允许重叠运行。上游全部失败、结果为空、点播站点或直播列表数量比线上减少超过一半、发现片库消失时，自动发布会停止。定时任务不要加 `--allow-shrink`。仅用户确认有意缩减后才可在人工操作中用它放行数量或片库缩减，空结果仍会被拦截。

## 本地复核与回退

```bash
python3 app.py publish --candidates
python3 app.py publish --history
```

前者列出尚待审核的地址，后者列出本地采集版本。二者均不执行采集或推送。`data/publish/last-run.json` 记录最近一次生成任务，`candidates.json` 只统计待审核的视频来源，`preview.zip` 是最近一次成功生成的预览，可能与线上版本不同。

仅在明确要求回退通用订阅时，先暂停定时更新，选定本地版本号。以下示例中的 `1` 要替换为实际编号。第一行重建预览，核实线上版本与发布授权后才执行第二行。不会重新抓取，也不会改写 Git 历史。已移出当前允许范围的来源不会恢复。

```bash
python3 app.py publish --from-version 1
python3 app.py publish --from-version 1 --push
```
