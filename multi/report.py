"""Human-readable release totals generated from the same ledger as the JSON feeds."""


def report(s, root):
    def n(k):
        return f"{s.get(k, 0):,}"

    def source(file):
        return f"[{file}]({root}{file})"

    hits = s["search"].get("MATCH", 0)
    lines = [
        "# 公开多仓本轮记录",
        "",
        f"完成时间为 {s['completed_at']}，所有计数只对应本次快照。",
        "",
        "## 在 X3 上使用",
        "",
        "| 入口 | 内容 |",
        "| --- | --- |",
        f"| {source('duo.json')} | 本仓重组的 {n('native_groups')} 条线路，共 {n('catalogue_sites')} 个目录有返回的标准接口 |",
        f"| {source('all.json')} | 合计 {n('all_lines')} 条线路，含 {n('original_lines')} 条独立上游配置，部分会加载第三方插件 |",
        f"| {source('live-lite.json')} | 直播短表从抽样可读的清单中选取 {n('live_shortlist')} 个订阅，填到直播地址栏 |",
        f"| {source('live.json')} | 收集到的 {n('live_subscriptions')} 个直播清单地址，含未验证项 |",
        f"| {source('drive.json')} | {n('drive_lines')} 条含网盘标识的配置，含混合线路 |",
        f"| {source('proxy.json')} | {n('proxy_lines')} 条含代理标识的配置，含本机代理 |",
        f"| {source('storehouse.json')} | 给识别 storeHouse 的客户端，按每页不超过 80 条拆分 |",
        "",
        f"X3 选择第一项后会打开本仓分组。名称里的“搜索命中”是本组用“{s['search_word']}”返回匹配标题的接口数。短表和完整直播清单共用本轮编号，方便从电视菜单找到对应记录。",
        "",
        "第三方原仓的内容可以随时变化，加载时可能执行上游插件。网盘和代理两类可以重叠，均未把整份混合原仓带进扩展入口。可独立读取的普通接口会单独判断。",
        "",
        "## 本轮覆盖",
        "",
        "| 核对项 | 数量 |",
        "| --- | --- |",
        f"| 访问计划中的唯一文档地址，含未取到项 | {s['crawl']['documents']:,} |",
        f"| 读到的文本 | {s['fetch'].get('OK', 0):,} |",
        f"| 提供配置的项目或独立域名 | {n('projects')} |",
        f"| 其中 GitHub 项目 | {n('github_projects')} |",
        f"| 多仓索引 | {s['parse'].get('INDEX', 0):,} |",
        f"| 声明点播站点的配置 / 不同文件内容 | {n('fresh_sites')} / {n('distinct_site_bodies')} |",
        f"| 站点声明总次数，包含重复 | {s['declarations'].get('sites', 0):,} |",
        f"| 可独立复查的标准接口 | {n('native_candidates')} |",
        f"| 目录有返回的接口 / 涉及主机 | {n('catalogue_sites')} / {n('catalogue_hosts')} |",
        f"| 使用“{s['search_word']}”搜索时命中标题的接口 | {hits:,} |",
        f"| 启用快捷搜索的接口 | {n('quick_search_sites')} |",
        f"| 直播清单开头包含至少两条不同公开地址 | {n('live_text_ok')} |",
        f"| 暂时保留上轮记录的来源 | {n('retained_documents')} |",
        "",
        "## 本轮复查",
        "",
        "| 检查 | 首次之后的检查次数 | 复查后达到条件的条目 |",
        "| --- | ---: | ---: |",
        f"| 目录有返回 | {n('catalogue_retries')} | {n('catalogue_recoveries')} |",
        f"| 标题命中关键词 | {n('search_retries')} | {n('search_recoveries')} |",
        f"| 直播清单可读 | {n('live_retries')} | {n('live_recoveries')} |",
        "",
        "同一条目可能复查多次。目录和搜索按标准接口统计，同址多种接口格式共用目录响应。较早的检查时间和结果保留在对应的 CSV 中。",
        "",
        "目录检查只读分类和节目元数据，搜索只检查一次标题匹配。直播检查最多读取每份清单开头的 64 KiB 文本。没有请求其中的频道或视频，没有执行上游插件，也没有做真机播放验收。来自云端的超时、限流和 HTTP 失败仅代表本轮结果。",
        "",
        "## 证据与历史",
        "",
        "[上游项目](ledger/projects.csv) · [多仓贡献](ledger/indexes.csv) · [配置明细](ledger/sources.csv) · [父子关系](ledger/links.csv) · [逐条拉取](ledger/attempts.csv)",
        "",
        "[接口和搜索](ledger/native.csv) · [目录复验](ledger/probes.csv) · [直播清单](ledger/live.csv) · [网盘提示](ledger/drive.csv) · [代理提示](ledger/proxy.csv)",
        "",
        "[本轮变化](ledger/changes.csv) · [完整统计](ledger/current.json) · [历次汇总](ledger/history.jsonl) · [运行说明](../multi/README.md)",
        "",
    ]
    return "\n".join(lines)
