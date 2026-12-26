# X3 离线回放

在独立、无账号的 Android 6.0 模拟器中运行。先关闭外部网络并确认 IPv4、IPv6 路由均为空。不要在有个人数据的设备上运行，不给回放工具授予任何权限。需要 JDK 17、Android SDK 33、Build Tools 35.0.0、adb、Python 3、X3 对应分支源码和 Gson 2.10.1。

## 直播表结构

在配置仓库根目录运行。LIVE 指向 live_probe 的私有输出，包含 results.json 和所有结构合格的原始 .body。WORK 必须是新的绝对目录，SRC 是安卓仓库 app/src/main/java/com/github/tvbox/osc 的绝对路径。GSON 是本机依赖 jar 的绝对路径，OUT 是输出文件的绝对路径。指定一个未安装 org.x3.playlists 的干净测试镜像。

```bash
export ANDROID_SERIAL=emulator-5554
bash audit_tools/replay/replay.sh "$WORK" "$LIVE" "$SRC" "$GSON" "$OUT"
```

脚本原样编译 X3 的 TxtSubscribe.java 和 DefaultConfig.safeJsonString 方法。零权限测试应用仅从 APK 资产读取清单，运行 TxtSubscribe.parseToJsonArray，记录每个文件的 SHA-256、分组数、有地址的频道数、地址条数与耗时。主机将结果与已下载清单逐一比对，哈希或记录数不一致即报错。PARSED 只表示返回至少一个带地址的频道，不能证明完整性、联网可达性、实际播放或授权。原始清单、测试 APK、临时签名文件必须留在本地私有目录中。

## 原版 X3 配置

MERGED 为合并配置的暂存目录，ASSETS 为已通过 audit_tools/video 校验的两段无声测试视频所在目录。测试服务固定监听主机回环，只有四个明确列出的资源，无上游转发。

```bash
adb reverse tcp:18776 tcp:18776
adb forward tcp:19974 tcp:9978
python3 -B -m audit_tools.replay.local "$MERGED" "$ASSETS"
```

在 X3 原版应用打开「设置 → 配置地址」弹窗后执行。在两栏均填入原文件地址后点「确定」，等待重启并确认设置内站点列表。仅 HTTP 返回 ok 不代表生效。

```bash
for action in api liveApi; do
  curl -fsS -d "do=$action" --data-urlencode 'url=http://127.0.0.1:18776/config.json' http://127.0.0.1:19974/action
done
```

单独测试自有样片时，再次打开配置弹窗，仅改直播地址，随后进入直播。此步骤只将 discovery.m3u 中两条素材地址替换为回环路径，不能算上游播放或公网访问。

```bash
curl -fsS -d do=liveApi --data-urlencode 'url=http://127.0.0.1:18776/offline.m3u' http://127.0.0.1:19974/action
```

本次证据见 evidence/config.json 和两张原始截图。原版 X3 1.1.3 的请求、应用解析后写入的配置缓存与暂存输入内容的 SHA-256 三者相同，首页站点也与首条配置一致。未测试应用从公网加载或各路上游节目播放。这些测试与独立的无声样片解码测试分开记录。X3 解析器源码对应安卓工程提交 e9b5964，模拟器同时有其他任务，解析耗时仅供排查超时，不能用于预测实机性能。

结束后停止本地服务，并移除本次使用的两条 adb 转发。不要发布测试地址或包含账号、凭据、频道内部地址的图片或日志。


### 无声样片的应用内回放

另在 Android 6.0 云模拟器 5558 上停用测试插件，确认外网路由为空后，在 X3 1.1.3 配置弹窗仅填写本地直播地址，打开直播并用方向键切换两段 NOAA 样片。见 evidence/noaa-playback.json 和四张原始截图。比对时去除截图左右各 3 像素黑边，将截图与源视频缩至 320×180 灰度图，以平均绝对误差最小的帧估计位置。两段画面均有推进。切台期间有黑帧，第二个文件记录到两次完整传输。截图时间为采集开始时的主机时间，不能据此推断流畅度、完整播放或真机实时帧率。
