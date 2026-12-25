# TVBoxOS-Config

从视频网页、订阅源和关键词搜索中发现站点，生成 TVBox 可直接使用的点播片库。发现、校验和存储在电脑或 NAS 上进行，投影仪只请求配置和分页数据，再从媒体来源直连播放。无需上游 TVBox 配置、专用 JAR、第三方 Python 包或云数据库。

## 从本机演示开始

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

## 建立自己的片库

```bash
cp config.example.json config.json
```

编辑 `config.json`。示例中的 example.org 是占位域名，实际使用时换成自有或获准采集和分发的站点。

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

## 配置与回退

- `/config.json` 聚合成一个站点，`/sites.json` 按来源主机分站。二者都是 type 1 JSON 接口。只需订阅一个。服务还必须保持运行，单独复制 JSON 文件无法提供点播接口。
- `/api/all` 返回首页和分类，支持 `?ac=detail&t=分类ID&pg=1`、`?wd=关键词` 和 `?ac=detail&ids=影片ID`。每页 20 条。同一媒体 URL 的 ID 稳定，按完整地址去重，保留查询参数。
- `/health` 显示当前版本和可见条数。无可发布条目时配置端点返回 HTTP 503，避免客户端用空片库替换有效配置。
- `report` 输出本地记录。重点查看 `review`、`review-media`、`unknown`、`unsupported`、`unavailable` 和 `probe-failed`。确认站点许可后才能加入来源列表。未知格式需另行适配。
- 正式状态保存在 `data/library/`，演示保存在 `data/demo/`。SQLite 事务切换版本，保留最近 30 次成功发布。JSON 导出文件也在相应目录。不同环境可用 `--config` 和 `--data` 分开运行。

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
