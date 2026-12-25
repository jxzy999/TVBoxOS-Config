# 给小毛的任务说明

每次触发时只更新一次 [TVBoxOS-Config 的公开订阅](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/publish/config.json)。按用户指定的频率运行。无需启动常驻服务或另建定时器。

## 运行一次

在这台云电脑上执行以下命令。

```bash
cd /workspace/TVBoxOS-Config && python3 app.py publish --push
```

如果使用另一台电脑，准备 Python 3.10 以上版本、Git 和具有本仓库写权限的 Git 登录环境。首次使用时克隆源码，后续复用同一目录。

```bash
git clone --branch feature/video-discovery https://github.com/jxzy999/TVBoxOS-Config.git
cd TVBoxOS-Config
python3 app.py publish --push
```

- 始终在源码分支运行。程序会读取远端 `publish` 分支，只在生成文件变化时提交。无需执行 `git add`、切换到 `publish`、手工提交或强制推送。不要把凭据写入远端地址、配置或日志。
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

需要恢复旧内容时，先暂停定时更新，选定本地版本号。以下示例中的 `1` 要替换为实际编号。第一行重建预览，确认后第二行才发布。不会重新抓取，也不会改写 Git 历史。已移出当前允许范围的来源不会恢复。

```bash
python3 app.py publish --from-version 1
python3 app.py publish --from-version 1 --push
```
