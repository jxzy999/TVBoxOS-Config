# 20:03 干净云环境重建检查

从开发分支 4da8987 和 APP 源码 JMGO-X3 21bca539acfce106f7ab439667106fc3096688c9 重新检查，不使用旧电脑或旧 APK。

## 数据的可恢复性

- resources.csv、核验表：957 条；待适配：774 条；历史：8572 条。所有这些 CSV 均未携带原始 HTTP(S) 地址。
- 上轮 1081 条脱敏 evidence.jsonl、20 条 direct-plan、152 条 python-plan 均无原始 URL；保留站点编号、指纹、阶段、结论与计划，不能由哈希反推出原始配置。
- 原始响应缓存不是必需前置条件。若有可访问且授权明确的上游配置，可以重新采集，匹配原条目指纹并续测，不依赖原来的机器。原上游根索引此前被网络策略拒绝，本轮未再次请求。
- 17 个目标模块单元测试通过；待适配分组 523/108/128/15，媒体候选 0。合成和静态数据不计实际新增验收。

## 独立 Android 环境重建

通过 Google 官方 SDK 仓库重新下载以下 Linux x86 组件，均通过官方索引所列大小与 SHA-1 校验，解压成功。没有使用旧任务的 Android 安装目录。

| 组件 | 官方下载 | 大小（字节） | 官方 SHA-1 |
| --- | --- | ---: | --- |
| platform-tools 37.0.4 | https://dl.google.com/android/repository/platform-tools_r37.0.4-linux.zip | 9562182 | ea47cb02c83c6194957d618fe62c3d68bccd7f38 |
| emulator 37.4.5 | https://dl.google.com/android/repository/emulator-linux_x64-17302827.zip | 353694848 | 353722f5ea175d007df3dab42df06b362f51bead |
| Android 6 API 23 x86 r10 | https://dl.google.com/android/repository/sys-img/android/x86-23_r10.zip | 260804863 | f6c3e3dd7bd951454795aa75c3a145fd05ac25bb |

创建新的 API23 AVD（1536 MiB、2 核、1280x720，软件图形、禁加速、无窗口、无音频、不读快照）。emulator 37.4.5 成功识别系统目录并通过磁盘、GPU 和通用资源检查，随后退出：

```
ERROR | x86 emulation currently requires hardware acceleration!
CPU acceleration status: KVM requires a CPU that supports vmx or svm
```

本次主机 x86_64 没有 /dev/kvm，CPU vmx/svm 标志计数 0。APP 源码克隆成功，未安装 APK，不存在实际 Android 播放通过。此前隔离 Linux 解码的 bubblewrap 网络命名空间预检也一直失败；不降级原发布门槛。SDK 下载和 AVD 构建成功不等于模拟器运行成功。在具备 KVM 和受支持的隔离能力的环境可重新搭建，不需要旧机器的 SDK。官方解释见 https://developer.android.com/studio/run/emulator-acceleration#vm-linux 。

本轮实际新增站点 0；原核验表、复验历史及正式订阅不变。保留现有通过记录；仅在授权源和双级实测具备时继续发布验收。
