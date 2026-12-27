# TVBox 公开多仓

[2026 年 12 月 27 日收尾记录](multi/acceptance/close-20261227.md)列出了已发布的订阅、后续增补的采集清单和未读范围。本轮采集已结束，线上定时任务未开启。

`tvbox-multi` 将公开订阅展开、去重，整理成可直接填写的固定地址。后续刷新仍使用相同地址。此分支独立于坚果 X3 的[正式订阅](https://github.com/jxzy999/TVBoxOS-Config/tree/publish)，[原工程说明](https://github.com/jxzy999/TVBoxOS-Config/blob/tvbox-multi/README-X3.md)单独保留。

## 坚果 X3 怎么用

在点播配置里粘贴一个地址，加载后再从列表选择线路。建议首次使用先选本仓的小分组。切换线路时，应用只需读入对应的一份站点配置。

| 点播入口 | 适合的场景 |
| --- | --- |
| [扩展多仓 all.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/all.json) | 希望尽量多收线路。前面是本仓分组，后面是独立上游原仓，部分会执行第三方插件 |
| [本仓分组 duo.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/duo.json) | 每组最多 20 个目录有返回的标准接口，不含外部插件。优先展示搜索命中和目录信息较完整的接口 |
| [网盘提示 drive.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/drive.json) | 单列含网盘标识的上游配置，可能需要授权 |
| [代理提示 proxy.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/proxy.json) | 单列含代理标识的上游配置，包含本机代理 |
| [分页仓库 storehouse.json](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/storehouse.json) | 仅供识别 `storeHouse` 的客户端，每页最多 80 条 |

分组名中的“搜索命中”表示用“中国”试查时能返回匹配标题的接口数。直播配置栏可填写[直播短表](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/live-lite.json)，或自行筛选[完整清单](https://raw.githubusercontent.com/jxzy999/TVBoxOS-Config/tvbox-multi/feed/live.json)。短表对清单开头做过文本抽样，完整清单包含未确认项。同轮的长、短表使用相同编号，同名清单可以按编号辨认。下次刷新后排序和编号可能变化。

**使用边界**　目录有返回、搜索命中和清单可读都不能证明视频可播。上游原仓可能变化，插件由第三方提供，未做安全或播放验收。请只加载可信来源，使用有权访问的服务。含网盘或代理标识的整仓单列，两类可能重叠。标识来自配置声明，无法确定每个节目实际需要的条件。

## 数据和更新

- [本轮报告](feed/README.md)按项目、配置、站点和线路分别计数。[候选项目表](multi/upstreams.csv)包含项目目录未成功读取的记录。[项目贡献](feed/ledger/projects.csv)仅统计本轮提供可识别配置的项目和独立域名。
- [首发后登记的入口](multi/additions.csv)列出新增的上游文件和各自的获取时间。首发使用 [6,190 个起点](https://github.com/jxzy999/TVBoxOS-Config/blob/81e6ec4b970d677c6c7a1c0725adf6d9239ffad1/multi/seeds.txt)。登记只更新采集范围，下次成功刷新才会改变用户看到的线路。
- [多仓贡献](feed/ledger/indexes.csv)、[来源明细](feed/ledger/sources.csv)、[父子引用](feed/ledger/links.csv)保留来路。[拉取结果](feed/ledger/attempts.csv)、[目录与搜索](feed/ledger/native.csv)、[直播抽样](feed/ledger/live.csv)保留本轮证据。各次变更可通过[历史](feed/ledger/history.jsonl)和 Git 追溯。
- [首轮清单对照](multi/initial-live.csv)将公开仓库文件和订阅地址的检查分开记录。仓库文件有内容、订阅地址可达和频道可播是三个不同的判断。
- [首发核对](multi/acceptance/README.md)记录了 GitHub 下载、离线重建、X3 读取和三天间隔的测试结果。
- [候选文件核对](multi/acceptance/selection.json)按平台列出去重结果、未读文件和待恢复的目录。[核对说明](multi/README.md#核对文件去重和未处理量)解释如何用本地记录复算。
- 采集器在 Linux 临时目录读取[上游起点](multi/seeds.txt)及其新增子线路，生成静态文件。相同文档一轮只取一次，异常降幅会阻止覆盖。无需常驻服务器。
- 三天一次的刷新逻辑见[运行与交接说明](multi/README.md)。[GitHub Actions 样例](multi/examples/refresh.yml.example)在当前路径不会运行。启用时需要默认分支上的工作流，输出只写回 `tvbox-multi` 的 `feed/`。
