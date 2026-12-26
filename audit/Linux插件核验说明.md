# Linux 插件逐项验证

[插件方法表](插件方法表.csv) 列出当前 756 条能在快照中匹配到依赖包的条目，按公开 Spider 接口追踪声明、继承和调用线索。固定组件为 19 个已核对指纹的依赖包。数据限于已转换的可见方法，未加载受保护的内部组件。分组依次为入口未定位、基类委托与原生调用、浏览器调用线索、原生调用线索、可见请求调用、其他接口。遇到多类线索时看右边的方法列。每个方法最多沿调用边展开七层，队列上限 400，未展开处标记“限深”。分组只描述静态特征，不能断言某一分支实际会被触发。

[Linux插件核验](Linux插件核验.csv) 逐个启动无网络 JDK 17 进程，传入对应公开参数和同一搜索词“自然”，从首页、推荐或分类中有返回的 ID 继续调用详情、选集、播放解析。被标为需复核的扩展不传入。接口执行进度与返回状态分列，“到达”表示已调用，异常、空返回、禁用、没有上一步输入时未执行分别记录。仅返回地址不会认定为出画。宿主不访问账号、不读取设备、不联网，也不把客体输出当作网络请求。网络、WebView 离线重放及播放结果分别在通用规则实验和播放记录中保存。

- SDK 仅在 Linux JVM 类路径末尾提供公开类型声明，不提供 Android 系统服务、真实屏幕、Dalvik 或原生库。即使能加载类型，调用 SDK 占位方法也会失败。
- 仅沿输入站点的正常接口执行，不运行从配置中临时下载的代码。每个条目保留完整配置、包和运行指纹。脚本、运行库、SDK 声明或输入改变时重新计算身份，未变的已完成记录可断点续跑。
- 归档仅更新本次运行的检查时间和独立的插件核验列，不改变已有通用规则、成功日期或发布决定。网盘类、已验收资源不在运行队列内。不能用同一个基类的成功推断其他入口也能通过。

在已准备好的私有目录用以下命令重建。依赖准备方法见 Unix 工程文档。每个 JSON 批次至多十项。已提交的批次不可覆盖。

```sh
python3 -m unix_tvbox.logic "$snapshot" "$work"
python3 -m unix_tvbox.linux_probe "$snapshot" "$work" "$private/jobs" --sdk "$sdk/platforms/android-33/android.jar" --workers 4
python3 -m unix_tvbox.dex_archive "$private/jobs/probe-L05-S001-L05-S030.json" 004-linux-dex
```

## 源文件核对

[19 份插件包清单](插件包来源.csv) 以依赖 SHA-256 分组。756 条记录对应 524 个“包和入口类”组合。19 个包都包含 DEX，7 个包含共 16 个原生库，未见 Java、Kotlin、C 或 C++ 源文件，未发现常见的许可证文件。检查范围是快照内已取得的包。上游 [my_tvbox](https://github.com/ouomj/my_tvbox) 的说明描述多仓整合，不能据此断定第三方插件的授权方式。

在 [FongMi/CatVodSpider](https://github.com/FongMi/CatVodSpider) 的历史中核对编译产物与已公布的版本校验记录，发现两条来源线索。

- L19-S004 为本地文件目录。[Local.java](https://github.com/FongMi/CatVodSpider/blob/db4cf26356fa59d1331769f11cbbfb2a779227e6/app/src/main/java/com/github/catvod/spider/Local.java) 同一提交中提供的 JAR 与快照的 Git 文件对象完全一致。目录、子目录、选集、字幕与本地文件播放为其主要功能。
- L05-S003 为应用市场。[Market.java](https://github.com/FongMi/CatVodSpider/blob/edd26315f453a4967a85048dbfd6aaf4537df5b5/app/src/main/java/com/github/catvod/spider/Market.java) 同一提交含历史发布的 [MD5 文件](https://github.com/FongMi/CatVodSpider/blob/edd26315f453a4967a85048dbfd6aaf4537df5b5/jar/custom_spider.jar.md5)，值与快照一致。另核对 [gao 分发包](https://github.com/gaotianliuyun/gao/blob/master/jar/custom_spider.jar) 在检查时的 Git 文件对象与快照一致。仓库中只有旧校验值的历史提交未做源码重编译验证。这一插件读取应用分类和软件信息。

其余 17 份只标注未匹配，未据此推断闭源。公开可读、同名、编译包一致、可以再分发是四个不同问题。本工程不收录第三方源码或二进制。使用 `python3 -m unix_tvbox.package_origin "$snapshot" "$catvodRepo"` 可重新核对两项关联。历史版本校验值仅用于比对发布记录，不用于核准运行。
