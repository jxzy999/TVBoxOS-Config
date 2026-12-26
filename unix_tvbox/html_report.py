"""Write a portable, offline HTML viewer for one Unix TVBox audit directory."""

import base64
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

_OPTIONAL = "首页行数 分类行数 搜索行数 标题命中 选集数 标称帧率 软件解码帧率 不同帧 时间戳推进 任务耗时ms JVM耗时ms JVM入口 JVM错误 原站访问 代理判定 判定依据 Python插件".split()
_COLUMNS = "编号 类型 名称 适配 结论 首页 分类 搜索 详情 解析 清单 解码 帧数 分辨率 JVM初始化 原因".split()


def write(folder: Path):
    """Read only public report columns. Embedded data is inert, even in file://."""
    folder = Path(folder)
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8-sig"))
    with (folder / "全部条目.csv").open(encoding="utf-8-sig", newline="") as src:
        reader = csv.DictReader(src)
        missing = set(_COLUMNS).difference(reader.fieldnames or [])
        if missing:
            raise ValueError("复核表缺少 " + "、".join(sorted(missing)))
        extra = [key for key in _OPTIONAL if key in reader.fieldnames]
        rows = [{key: row[key] or "" for key in _COLUMNS + extra} for row in reader]
    start = str(summary.get("startedAt") or "")
    try:
        start = datetime.fromisoformat(start).isoformat(" ", timespec="minutes")
    except ValueError:
        pass
    if summary.get("fixtures") is True:
        mode = "自制样片 · 离线演示"
    elif summary.get("online") is True:
        mode = "在线复核"
    elif summary.get("online") is False:
        mode = "离线复核"
    else:
        mode = ""
    if summary.get("decode") is False:
        mode = (mode + " · " if mode else "") + "未启用解码"
    if summary.get("transport", {}).get("cacheHits") and summary.get("online"):
        mode += " · 含本轮缓存回放"
    if "cacheWindow" in summary and not summary.get("online"):
        window = summary["cacheWindow"]
        mode += (
            " · HTTP 记录 "
            + window["from"][:16].replace("T", " ")
            + " 至 "
            + window["to"][:16].replace("T", " ")
            + " UTC"
        )
    scope = ""
    if "vodSamples" in summary:
        scope = (
            f"去重后，点播出帧 {summary['vodSamples']['decoded']} 个地址，直播出帧 {summary['liveSamples']['decoded']} 个地址。"
            f"直播共收录 {summary['channels']} 行频道。列表中有一个样本出帧即可计入列表出帧。"
        )
    if summary.get("liveSamples", {}).get("warnings"):
        scope += " 部分直播样本的时间戳帧率与标称值差异较大，详见出帧样本.csv。"
    data = json.dumps(
        dict(
            scopeText=scope,
            start=start,
            keyword=str(summary.get("keyword") or ""),
            rows=rows,
            mode=mode,
            extra=extra,
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # Avoid HTML tokenization (including </script>) in the inert JSON block.
    data = data.translate({60: r"\u003c", 62: r"\u003e", 38: r"\u0026", 0x2028: r"\u2028", 0x2029: r"\u2029"})
    digest = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    page = _PAGE.replace("@HASH@", digest).replace("@SCRIPT@", _SCRIPT).replace("@DATA@", data)
    path = folder / "复核报告.html"
    path.write_text(page, encoding="utf-8", newline="\n")
    return path


_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-@HASH@'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>TVBox X3 · 线路复核报告</title>
<style>
:root{--ink:#162f39;--sub:#536970;--edge:#dce4e3;--teal:#046b62;--paper:#f2f6f5}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:14px/1.55 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:1480px;margin:auto;padding:30px 4vw 42px}
button,input,select{font:inherit;color:inherit;border:1px solid var(--edge);background:#fff;border-radius:8px;padding:8px 12px;min-width:0}
button,select{cursor:pointer}button:disabled{opacity:.45;cursor:default}
button:not(:disabled):hover,select:hover{border-color:#548e83;background:#f1fbf8}
:focus-visible{outline:3px solid #e5a92c;outline-offset:2px}
h1,h2,p{margin:0}h1{font-size:clamp(25px,3vw,34px);line-height:1.35;letter-spacing:.035em}
h2{font-size:18px}small,.note{font-size:13px;color:var(--sub)}
header{background:#10363d;color:#fff;border-radius:17px;padding:25px 28px 52px}
.line{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.brand{color:#8de1ca;letter-spacing:.12em;font-weight:700;font-size:12px;margin-bottom:8px}
#meta{font-size:13px;overflow-wrap:anywhere;color:#c4dedf}
#metrics{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:-32px 18px 12px}
.metric{text-align:left;padding:16px 18px;border-radius:12px;box-shadow:0 3px 8px #122e3410}
.metric b{display:block;font-size:32px;line-height:1.35;font-variant-numeric:tabular-nums}
.metric span{font-weight:600;color:var(--sub)}.metric:last-child b{color:var(--teal)}
.metric[aria-pressed=true]{border-color:var(--teal);box-shadow:0 0 0 1px var(--teal);background:#f3fff9}
#scope{margin:14px 20px 22px}summary{cursor:pointer;color:var(--teal);font-weight:600}
#scope p{margin-top:6px;max-width:95ch}
section{background:white;border:1px solid var(--edge);border-radius:14px;overflow:hidden}
.toolbar{padding:18px 20px 15px}.filters{display:flex;flex-wrap:wrap;gap:9px;margin-top:14px}
#query{flex:1 1 215px}select{max-width:215px;padding-right:8px;font-size:13px}
#tabs{display:flex;gap:5px;flex-wrap:wrap;margin:0 0 12px}
#tabs button{border:0;background:#f0f4f4;color:#465c65;font-size:13px;padding:7px 11px}
#tabs button[aria-pressed=true]{background:#16484e;color:#fff}
#tabs button:hover{box-shadow:0 0 0 1px var(--teal)}
#count{font-weight:500;color:var(--teal);font-size:14px;padding-left:8px}
#reset{font-size:13px;color:var(--teal)}
table{width:100%;border-collapse:collapse;table-layout:fixed}
th,td{padding:13px 4px;text-align:center;border-block-start:1px solid #e8eded;overflow-wrap:anywhere}
th{background:#f5f8f7;font-weight:600;font-size:12px;color:var(--sub)}
th:first-child,td:first-child{padding-left:20px;text-align:left}
th:nth-child(2),td:nth-child(2){text-align:left;padding-inline:10px}
th:first-child{width:21%}th:nth-child(2){width:19%}th:nth-last-child(2){width:10%}th:last-child{width:5%}
td{font-size:13px}tbody tr.entry:hover{background:#fafcfb}
.name{display:block;font-size:14px;font-weight:650;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.id{font:12px/1.6 ui-monospace,monospace;color:var(--sub);font-variant-numeric:tabular-nums}
.reason{color:var(--sub);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.badge{display:inline-block;padding:3px 7px;max-width:100%;border-radius:6px;font:600 12px/1.45 system-ui}
.good{color:#00664d;background:#dcf5e8}.part{color:#805314;background:#fff1d8}
.fail{color:#a13731;background:#fdeae7}.skip{color:#566a74;background:#eff3f4}
.expand{padding:2px 8px;font-size:17px;background:transparent;color:var(--teal)}
.panel td{background:#f4f9f7;padding:16px 22px;text-align:left}
.inside{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px 18px;margin-top:12px}
.inside strong{display:block;color:#465f66;font-size:12px;font-weight:500}
.inside code{font-size:12px;white-space:pre-wrap}.wide{grid-column:1/-1;white-space:pre-wrap}
#blank{padding:36px;text-align:center;color:var(--sub)}
footer{border-top:1px solid var(--edge);padding:14px 20px;color:var(--sub);font-size:13px}
nav{display:flex;gap:6px;align-items:center}footer button,footer select{padding:6px 10px}
#number{min-width:48px;text-align:center;font-variant-numeric:tabular-nums}
@media(max-width:1050px){
main{padding:18px 2vw}.metric{padding:12px}.metric small{display:none}
.badge{padding-inline:3px;font-size:11px}.toolbar{padding:15px}th:first-child,td:first-child{padding-left:12px}
}
@media(max-width:840px){
main{padding:12px}header{padding:20px 16px 38px}#metrics{grid-template-columns:repeat(2,1fr);margin:-22px 9px 10px;gap:8px}
.metric:first-child{grid-column:span 2;display:flex;align-items:center;justify-content:space-between}
.metric b{font-size:25px}#scope{margin:12px 5px 18px}
.step{display:none}th:first-child{width:36%}th:nth-child(2){width:34%}th:nth-last-child(2){width:20%}th:last-child{width:10%}
.inside{grid-template-columns:repeat(2,minmax(0,1fr))}.filters select{flex:1;max-width:100%}
#query{flex-basis:100%}.filters{gap:6px}.filters select{padding:7px 4px}#reset{padding:7px}
.expand{padding:2px 6px}footer{padding:12px}.toolbar{padding:12px}#tabs button{padding:5px 8px}
th:nth-child(2),td:nth-child(2){padding-inline:4px}.panel td{padding:12px}
}
</style>
</head>
<body>
<main>
<header><p class="brand">TVBOX X3　/　UNIX<span id="mode"></span></p><div class="line"><h1>线路复核报告</h1><p id="meta"></p></div></header>
<noscript>请使用支持 JavaScript 的浏览器查看，或直接打开「全部条目.csv」。</noscript>
<div id="metrics" aria-label="按复核结果筛选"></div>
<details id="scope" class="note"><summary>统计说明 · 目录有返回、找到候选地址、解码出帧分别统计</summary>
<p id="unique"></p>
<p>总数按原始条目计，同一站点可能出现在多个仓库。点击上方数字可筛选，切换数字会清除其他筛选条件。网盘单列，不计入目录、解析和出帧统计。</p>
<p>目录有返回表示点播的首页、分类或搜索至少一项返回 OK 或 ROWS，可能包含预置内容和说明。仅返回分类菜单的记录不计入。</p>
<p>解析候选表示点播解析阶段返回 OK，清单可读表示点播或直播的清单返回 OK。解码出帧要求点播或直播的解码结果为 OK 且帧数大于零。软件解码帧率表示云端处理速度，短样本无法证明长时间流畅播放，也无法代表投影仪硬件表现。</p>
<p>“入口代理”用于获取配置或解析服务，“样本直连出帧”表示本次样本无需应用中转。“仅声明代理能力”只代表有相应方法。点击行末的加号，可查看全部阶段的原始状态、适配方式和原因。空白表示该阶段没有记录。</p></details>
<section aria-label="复核明细">
<div class="toolbar">
<div id="tabs" role="group" aria-label="按类型筛选"></div>
<div class="line"><h2>条目明细<span id="count" aria-live="polite"></span></h2><button id="reset">清空筛选</button></div>
<div class="filters">
<input id="query" type="search" placeholder="搜索编号、名称、适配、原因或状态" aria-label="搜索全部字段">
<select id="route" aria-label="代理判定"></select><select id="result" aria-label="结论"></select><select id="stage" aria-label="核验阶段"></select>
<select id="status" aria-label="阶段状态"></select>
</div>
</div>
<table aria-label="复核结果"><thead><tr><th>名称 / 编号</th><th>结论 / 原因</th>
<th class="step">首页</th><th class="step">分类</th><th class="step">搜索</th><th class="step">详情</th>
<th class="step">解析</th><th class="step">清单</th><th class="step">解码</th>
<th>帧数 / 分辨率</th><th aria-label="展开"></th></tr></thead><tbody id="body"></tbody></table>
<p id="blank" hidden>没有匹配的条目，请调整筛选条件。</p>
<footer class="line"><span id="range"></span><nav aria-label="分页">
<select id="size" aria-label="每页条数"><option value="20">20 条 / 页</option><option value="50">50 条 / 页</option><option value="100">100 条 / 页</option></select>
<button id="prev">上一页</button><span id="number"></span><button id="next">下一页</button>
</nav></footer>
</section>
</main>
<script id="payload" type="application/json">@DATA@</script>
<script>@SCRIPT@</script>
</body></html>"""


_SCRIPT = r"""
'use strict';
const el=id=>document.getElementById(id);
const {scopeText,start,keyword,rows,mode,extra}=JSON.parse(el('payload').textContent);
el('unique').textContent=scopeText;
const steps=['首页','分类','搜索','详情','解析','清单','解码','JVM初始化'];
const videos=r=>['点播','直播'].includes(r.类型);
const metrics=[
  ['全部条目','按原始记录统计',()=>true],
  ['目录有返回','点播 · 可能含预置信息',r=>r.类型==='点播'&&steps.slice(0,3).some(k=>['OK','ROWS'].includes(r[k]))],
  ['解析候选','点播 · 解析返回 OK',r=>r.类型==='点播'&&r.解析==='OK'],
  ['清单可读','点播与直播',r=>videos(r)&&r.清单==='OK'],
  ['解码出帧','点播与直播 · 短样本',r=>videos(r)&&r.解码==='OK'&&/^\d+$/.test(r.帧数)&&Number(r.帧数)>0]
];
const route=el('route'),q=el('query'),result=el('result'),stage=el('stage'),statusBox=el('status');
const fmt=n=>n.toLocaleString('zh-CN');
let page=1,scope=0,type='',filtered=[];
function node(tag,text,cls){
  const e=document.createElement(tag);
  if(text!==undefined)e.textContent=text;
  if(cls)e.className=cls;
  return e;
}
function options(box,title,items,empty=false){
  box.replaceChildren(new Option(title,''));
  if(empty)box.add(new Option('空白','-'));
  for(const s of items)box.add(new Option(s,'='+s));
}
function unique(items){return [...new Set(items.filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));}
function stages(){return stage.value?[stage.value.slice(1)]:steps;}
function statuses(){options(statusBox,'所有状态',unique(rows.flatMap(r=>stages().map(k=>r[k]))),true);}
function normalized(s){return s.normalize('NFKC').toLowerCase();}
const keys=rows.map(r=>normalized(Object.values(r).join(' ')));
el('mode').textContent=mode?'　/　'+mode:'';
el('meta').textContent=[start&&'开始时间　'+start,keyword&&'检索词　'+keyword].filter(Boolean).join('　·　');
options(route,'全部代理状态',unique(rows.map(r=>r.代理判定).filter(Boolean)));
options(result,'所有结论',unique(rows.map(r=>r.结论)));
options(stage,'所有阶段',steps);
statuses();
metrics.forEach(([title,description,test],idx)=>{
  const button=node('button',undefined,'metric');
  button.append(node('span',title),node('b',fmt(rows.filter(test).length)),node('small',description));
  button.onclick=()=>reset(idx);
  el('metrics').append(button);
});
const types=['',...unique(rows.map(r=>r.类型))];
types.forEach(t=>{
  const button=node('button');
  button.onclick=()=>{type=t;filter();};
  el('tabs').append(button);
});
function reset(idx=0){
  scope=idx;type='';route.value=q.value=result.value=stage.value='';statuses();filter();
}
function filter(){
  page=1;
  const words=normalized(q.value.trim()).split(/\s+/);
  const tests=stages(),want=statusBox.value.slice(1);
  const matched=rows.filter((r,i)=>metrics[scope][2](r)
    &&(!route.value||route.value.slice(1)===r.代理判定)
    &&(!result.value||result.value.slice(1)===r.结论)
    &&(!statusBox.value||tests.some(k=>r[k]===want))
    &&words.every(w=>keys[i].includes(w)));
  Array.from(el('metrics').children).forEach((button,i)=>button.setAttribute('aria-pressed',i===scope));
  Array.from(el('tabs').children).forEach((button,i)=>{
    const t=types[i];
    button.textContent=(t||'全部类型')+'　'+fmt(t?matched.filter(r=>r.类型===t).length:matched.length);
    button.setAttribute('aria-pressed',t===type);
  });
  filtered=matched.filter(r=>!type||type===r.类型);
  render();
}
const labels=new Map(Object.entries({
  OK:'正常',ROWS:'有返回',EMPTY:'空结果',CATEGORIES_ONLY:'仅分类',SKIPPED:'跳过',DISABLED:'已关闭',
  NO_ID:'无条目',NOT_REQUESTED:'未请求',NEEDS_PARSE:'待解析',DIRECT:'直链',LOCAL_DETAIL:'本地生成',
  NO_APPROVED_MEDIA:'未选样',BLOCKED:'受限',TIMEOUT:'超时',AUTH_REQUIRED:'需授权',INVALID_DATA:'格式异常',SEARCH_UNSUPPORTED:'不支持',NO_MATCH:'不匹配',HOST_STOPPED:'暂停请求'
}));
function badge(s){
  let cls='part';
  if(['OK','ROWS'].includes(s))cls='good';
  else if(['','DISABLED','SKIPPED','NO_ID','NO_APPROVED_MEDIA','NOT_REQUESTED'].includes(s))cls='skip';
  else if(/^(HTTP_|INVALID|TIMEOUT|ERROR|BLOCKED)|FAILED/.test(s))cls='fail';
  const short=labels.get(s)||(/^HTTP_\d+$/.test(s)?s.slice(5):(s.length>7?'查看':s||'—'));
  const b=node('span',short,'badge '+cls);b.title=s||'无记录';return b;
}
function details(r){
  const tr=node('tr',undefined,'panel'),cell=node('td'),box=node('div',undefined,'inside');
  cell.colSpan=11;
  cell.append(node('strong',r.编号+'　'+r.名称));
  for(const k of ['类型','适配','结论',...steps,'帧数','分辨率',...extra,'原因']){
    const v=node('div',undefined,k==='原因'?'wide':'');
    const value=k==='时间戳推进'?(r[k]==='True'?'是':r[k]==='False'?'否':r[k]):r[k];
    v.append(node('strong',k),node(steps.includes(k)?'code':'span',value||'—'));box.append(v);
  }
  cell.append(box);tr.append(cell);return tr;
}
function entry(r){
  const tr=node('tr',undefined,'entry'),name=node('td'),verdict=node('td');
  name.append(node('span',r.名称||'未命名','name'),node('span',r.编号+' · '+(r.代理判定||r.类型),'id'));
  name.title=r.名称+' · '+r.适配;
  verdict.append(node('b',r.结论||'—'),node('div',r.原因||r.适配,'reason'));verdict.title=r.原因;
  tr.append(name,verdict);
  for(const key of steps.slice(0,7)){
    const td=node('td',undefined,'step');td.append(badge(r[key]));tr.append(td);
  }
  const video=node('td'),control=node('td'),button=node('button','+','expand');
  video.append(node('b',r.帧数||'—'),node('div',r.分辨率||'','id'));
  button.setAttribute('aria-expanded','false');button.setAttribute('aria-label','查看 '+r.编号+' 的完整结果');
  let panel=null;
  button.onclick=()=>{
    if(panel){panel.remove();panel=null;}
    else{panel=details(r);tr.after(panel);}
    button.setAttribute('aria-expanded',Boolean(panel));button.textContent=panel?'−':'+';
  };
  control.append(button);tr.append(video,control);return tr;
}
function render(){
  const total=filtered.length,size=Number(el('size').value),pages=Math.max(1,Math.ceil(total/size));
  page=Math.max(1,Math.min(page,pages));
  const offset=(page-1)*size;
  el('body').replaceChildren(...filtered.slice(offset,offset+size).map(entry));
  el('blank').hidden=total>0;
  el('count').textContent=fmt(total)+' 条';
  el('range').textContent=total?'显示 '+fmt(offset+1)+'–'+fmt(Math.min(total,offset+size))+' 条，共 '+fmt(total)+' 条':'0 条';
  el('number').textContent=page+' / '+pages;
  el('prev').disabled=page===1;el('next').disabled=page===pages;
}
q.oninput=filter;route.onchange=result.onchange=statusBox.onchange=filter;
stage.onchange=()=>{statuses();filter();};
el('reset').onclick=()=>reset();
el('size').onchange=()=>{page=1;render();};
el('prev').onclick=()=>{page--;render();};
el('next').onclick=()=>{page++;render();};
filter();
"""
