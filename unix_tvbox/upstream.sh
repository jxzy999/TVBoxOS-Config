#!/bin/sh
# One private run. Supply paths relative to the caller, even outside the checkout.
set -eu
umask 077
exec python3 - "$0" "$@" <<'PY'
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

root = Path(sys.argv[1]).resolve().parent.parent
p = argparse.ArgumentParser(
    prog="sh unix_tvbox/upstream.sh",
    description="采集多仓、校验外置配置与 B 站分类，生成 Unix 复核报告。默认不执行插件、不下载媒体，不发布。",
    epilog="示例  sh unix_tvbox/upstream.sh --online /tmp/x3-new --decode --workers 10")
p.add_argument("out", type=Path, help="仓库外的新工作目录，报告位于其 report/ 下")
mode = p.add_mutually_exclusive_group(required=True)
mode.add_argument("--online", action="store_true", help="采集最新索引、公开外置配置和原站响应")
mode.add_argument("--offline", type=Path, metavar="RUN", help="离线重放旧工作目录的 current、configs、bili/more、http")
p.add_argument("--plugins", type=Path, help="复用已核验的依赖快照，含 upstream、packages.json 和 deps")
p.add_argument("--scripts", type=Path, help="JS 只读规则快照，含 static.json、checked 和 deps")
p.add_argument("--literals", type=Path, help="已审的站点地址映射 literal.json")
jvm = p.add_mutually_exclusive_group()
jvm.add_argument("--jvm", action="store_true", help="显式启用隔离 JVM，联网获取锁定的工具依赖，未指定 --plugins 时获取已审插件")
jvm.add_argument("--jvm-results", type=Path, help="复用已有 JVM JSONL，不执行插件。须匹配插件与检索词")
p.add_argument("--decode", action="store_true", help="解码已批准的短样本，需 FFmpeg 及 Linux 隔离环境")
p.add_argument("--keyword", default="自然", help="公开检索词，默认自然")
p.add_argument("--python-plan",type=Path, help="复验旧报告中的 python-plan.json 或 direct-plan.json")
p.add_argument("--entry",action="append",default=[],help="复验单个编号，可重复")
p.add_argument("--parser-sample", help="交给解析服务的公开授权 HTTPS 样片地址")
p.add_argument("--live-limit", type=int, metavar="N", help="每份直播列表最多抽查的合格频道数，例如 200。默认沿用主程序设置")
for key, default, limit in (("workers",10,32),("seconds",5,15),("samples",2,5),("timeout",10,60)):
    p.add_argument("--"+key, type=int, default=default, metavar="N", help=f"1..{limit}，默认 {default}")
a = p.parse_args(sys.argv[2:])
if not (1 <= a.workers <= 32 and 1 <= a.seconds <= 15 and 1 <= a.samples <= 5 and 1 <= a.timeout <= 60):
    p.error("workers 1..32, seconds 1..15, samples 1..5, timeout 1..60")
if not re.fullmatch(r"[\w -]{1,64}", a.keyword) or not a.keyword.strip() or a.keyword.startswith("-"):
    p.error("检索词应为 1 至 64 个字母、汉字、数字、空格、下划线或连字符")
if a.live_limit is not None and not 1 <= a.live_limit <= 250:
    p.error("--live-limit 应为 1 到 250")
if a.python_plan and (a.jvm or a.jvm_results):
    p.error("Python 复验不应混用 JVM 结果")
if a.jvm and not a.online:
    p.error("离线模式仅支持 --jvm-results，不能下载 JVM 工具")
if a.jvm and not (Path(os.environ.get("JAVA_HOME",""))/"bin/javac").is_file():
    p.error("请设置 JAVA_HOME 指向 JDK 17")
for tool in (["bwrap","prlimit"] if a.jvm or a.decode else []) + (["ffmpeg","ffprobe"] if a.decode else []) + (["node"] if a.scripts else []):
    if not shutil.which(tool):
        p.error("缺少命令 " + tool)
if a.out.is_symlink() or a.out.exists() or a.out.resolve().is_relative_to(root):
    p.error("请在仓库外使用新目录")
work = a.out.resolve()
previous = a.offline.resolve() if a.offline else None
current = work/"current"
plugins = a.plugins.resolve() if a.plugins else current
configs = (previous or work)/"configs"
more = (previous or work)/"bili/more"
cache = (previous or work)/"http"
evidence = a.jvm_results.resolve() if a.jvm_results else None
required = []
if previous:
    required.extend([previous/"current/packages.json",configs/"configs.jsonl",more/"configs.jsonl"])
    if not cache.is_dir():
        p.error("缺少离线 HTTP 缓存")
if a.plugins:
    required.extend([plugins/"upstream/duo.json",plugins/"packages.json"])
if a.scripts:
    required.append(a.scripts.resolve()/"static.json")
for path in [*required, a.literals, evidence]:
    if path and not path.is_file():
        p.error("缺少输入 " + str(path))

def run(module, *args):
    print("→ " + module, flush=True)
    result = subprocess.run([sys.executable, "-m", module, *args], cwd=root, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise SystemExit(result.returncode)

work.mkdir(mode=0o700, parents=True)
print("私有工作目录", work, flush=True)
if previous:
    run("audit_tools.collect", "--out", current, "--offline", previous/"current")
else:
    flags = ["--dependencies"] if a.jvm and not a.plugins else []
    run("audit_tools.collect", "--out", current, "--online", *flags)

# Never run a previous plugin set against a changed site inventory.
if a.plugins:
    sys.path.insert(0, str(root))
    from audit_tools.stage import inventory
    def sites(folder):
        return {sid: digest for sid, kind, _, digest, _ in inventory(folder) if kind == "sites"}
    if sites(current) != sites(plugins):
        p.error("旧插件快照与本次采集的站点或依赖映射不一致")
if a.online:
    run("audit_tools.origin_probe", current, "--fetch-configs", "--out", configs, "--online")
    run("audit_tools.unix_bili", current, configs, work/"bili", "--online")

if a.jvm:
    runtime = work/"runtime"
    evidence = work/"native.jsonl"
    run("unix_tvbox.plugins", plugins, runtime, "--download", "--convert")
    run("unix_tvbox.runtime", plugins, runtime, evidence,
        "--keyword", a.keyword, "--workers", str(min(6, a.workers)))

# unix_tvbox.engine performs the origin checks with a shared HTTP cache.
args = [current/"upstream/duo.json", "--snapshot", current, "--plugins", plugins,
        "--configs", configs, "--more", more, "--http-cache", cache, "--out", work/"report",
        "--keyword", a.keyword, "--workers", str(a.workers), "--seconds", str(a.seconds),
        "--timeout", str(a.timeout), "--samples", str(a.samples)]
for name, path in (("--scripts", a.scripts), ("--literals", a.literals), ("--jvm", evidence)):
    if path:
        args.extend([name,path.resolve()])
if a.online:
    args.append("--online")
if a.decode:
    args.append("--decode")
if a.python_plan:
    args.extend(["--python-plan",a.python_plan.resolve()])
for entry in a.entry:
    args.extend(["--entry",entry])
if a.parser_sample:
    args.extend(["--parser-sample",a.parser_sample])
if a.live_limit is not None:
    args.extend(["--live-limit", str(a.live_limit)])
run("unix_tvbox", *args)
print("复核报告", work/"report/复核报告.html")
PY
