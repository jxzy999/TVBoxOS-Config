// Run with the Codex primary Node runtime and @oai/artifact-tool.
// node audit_tools/shortlist_book.mjs audit/shortlist /private/X3线路精筛.xlsx [/private/previews]
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {pathToFileURL} from "node:url";

const require = createRequire(import.meta.url);
const pkg = require.resolve("@oai/artifact-tool", {
    paths: [process.cwd(), process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES].filter(Boolean),
});
const {Workbook, SpreadsheetFile} = await import(pathToFileURL(pkg).href);
const dir = path.resolve(process.argv[2] || "audit/shortlist");
const dest = path.resolve(process.argv[3] || "X3线路精筛.xlsx");
assert.match(dest, /\.xlsx$/i);
assert.notEqual(path.basename(dest), "X3多仓资源核验表.xlsx");
const scratch = process.argv[4] || await fs.mkdtemp(path.join(os.tmpdir(), "x3-shortlist-"));
await fs.mkdir(scratch, {recursive:true});

// Keep unsanitised CSV text out of the spreadsheet engine. Never evaluate
// scraped names, hyperlinks or untrusted formulas when loading a source row.
function parse(text) {
    let cell = "", row = [], quoted = false;
    const rows = [];
    for (let i=0; i<text.length; ++i) {
        const ch = text[i];
        if (ch === '"' && (quoted || cell === "")) {
            if (quoted && text[i+1] === '"') { cell += '"'; ++i; }
            else quoted = !quoted;
        } else if (!quoted && [",","\r","\n"].includes(ch)) {
            row.push(cell);
            cell = "";
            if (ch !== ",") {
                if (row.some(Boolean)) rows.push(row);
                row = [];
                if (ch === "\r" && text[i+1] === "\n") ++i;
            }
        } else cell += ch;
    }
    if (row.length || cell) rows.push([...row,cell]);
    assert(!quoted && rows.length, "Malformed CSV");
    return rows;
}

function clean(value) {
    const text = value.replace(/[\p{Cc}\u202a-\u202e\u2066-\u2069]/gu, " ").trim()
        .replace(/(?:[a-z][a-z0-9+.-]*:\/\/|www\.|magnet:|javascript:|data:)\S+/giu, "[地址已隐藏]")
        .replace(/(?:authorization|token|secret|password|cookie|auth_key)\s*[:=]\s*\S+/giu, "[凭据已隐藏]");
    return /^[=@+\-]/u.test(text.normalize("NFKC")) ? "'" + text : text;
}

const workbook = Workbook.create();
const font = (color, bold=false, size=10) => ({name:"Arial",size,color,bold});
const muted = "#4A6376";
const ink = "#142F46";
// Re-use the same layout and escaping for the per-site recheck ledger.
const recheck = process.argv.includes("--recheck");
const definitions = recheck ? [
    ["picks","点播试用","X3 点播候选","#135665",
        "按站点分开记录播放清单与目录检查。两档都没有经过真机连续播放验收，直播频道另外计数。",
        [["清单两测通过","入选分级","清单两测通过"],["仅目录与直链","入选分级","仅目录与直链"]]],
    ["sites","逐站复核","非网盘条目","#174569",
        "横向查看原站、Unix 规则与安卓离线结果。空白表示未到该步或不适用。用时含共享加载与排队。",
        [["安卓插件","接入方式","安卓插件"],["原站有响应","原站核验","原站有响应"],["调用超时","本轮执行结果","调用超时"]]],
    ["drive","网盘单列","网盘与疑似授权入口","#854820",
        "按名称、服务域名、接口和配置参数归类。保留每个上游编号，跳过运行、推荐和合并。",
        [["疑似网盘聚合","判定依据","疑似网盘聚合（待复核）"]]],
] : [
    ["picks","优先候选","X3 线路精筛","#174569",
        "目录至少两轮成功，HLS 清单两次均可解析。按顺序复核首帧、连续播放和错误日志。",
        [["点播站点","类型","点播站点"],["直播频道","类型","直播频道"]]],
    ["drive","网盘授权类","网盘与疑似授权入口","#854820",
        "网盘、混合线路及疑似入口均从候选中排除。分类依据来自配置，未登录也未尝试授权。",
        [["疑似网盘聚合","判定依据","疑似网盘聚合（待复核）"]]],
    ["sites","站点分组","上游站点与去重分组","#345575",
        "同组站点以首条编号标识。同一接口可使用不同参数或依赖，请结合各列核对。",
        [["网盘授权类","大类","网盘授权类"],["其他站点","大类","其他"]]],
    ["metadata","Unix 复核","Unix 目录与清单复核","#574584",
        "三轮目录复测按成功轮次统计耗时，不含限速等待。HLS 清单另行抽样，未读取媒体分片。",
        [["三轮都成功","三轮成功数",3],["有直链","直链","有"]]],
];
const loaded = [];
const heading = 6;
function letter(n) {
    let s = "";
    for (let j=n+1; j>0; j=Math.floor((j-1)/26)) s=String.fromCharCode(65+(j-1)%26)+s;
    return s;
}
const measure = text => Array.from(String(text ?? "")).reduce((s,c)=>s+(
    /[\u200d\ufe0f]/u.test(c) ? 0 : c.codePointAt(0)>255 ? 15 : 8), 0);
function width(key, data) {
    const minimum = Math.max(98,measure(key)+47);
    if (/指纹|SHA256/i.test(key)) return Math.max(minimum, 320);
    if (/条目ID|编号/.test(key)) return Math.max(minimum, 132);
    if (recheck && /本轮执行结果|原站核验/.test(key)) return Math.max(minimum,225);
    if (/名称/.test(key)) return Math.max(minimum, 225);
    if (key==="判定依据") return Math.max(minimum,270);
    if (key==="实播状态") return Math.max(minimum,132);
    const sizes = data.map(measure).sort((a,b)=>a-b);
    return Math.max(minimum, Math.min(330,(sizes[Math.floor(sizes.length*.95)]||0)+34));
}
function typed(key, value) {
    if (!value) return null;
    if (key==="目录成功" && /^[0-3]\/3$/.test(value)) return Number(value[0]);
    if (/^(?:URL|API|网址|原始地址|播放地址|口令|密钥|凭据)$/i.test(key)) return "[已隐藏]";
    if (/分类数$/.test(key) && /^\d+$/.test(value)) return Number(value);
    if (!/ID|指纹|编号|SHA|名称|分组|去重组|分类|标签|画质|网址|状态/i.test(key)
        && /^\d{1,12}(?:\.\d+)?$/.test(value)) return Number(value);
    return clean(value);
}
async function read(file) {
    const raw=(await fs.readFile(path.join(dir,file+".csv"),"utf8")).replace(/^\uFEFF/,"");
    const [names,...values] = parse(raw);
    const order = names.map((_,i)=>i);
    if (file==="picks" && names.indexOf("名称")>1) {
        order.splice(1,0,order.splice(names.indexOf("名称"),1)[0]);
    }
    const keys = order.map(j=>clean(names[j]));
    assert(keys.length>=2 && keys.every(Boolean) && new Set(keys).size===keys.length, file+" headers");
    const data = values.map(r => {
        assert.equal(r.length,keys.length,file+" row width");
        return order.map((j,i)=>typed(keys[i],r[j]));
    });
    return {keys,data};
}

const tests=[];
function build(sheet, def, keys, data) {
    const [file,, title, accent, explanation, metrics] = def;
    const n = data.length;
    const last = letter(keys.length-1);
    const end = n+heading;
    const column = key => keys.indexOf(key);
    const id = keys.findIndex(k=>/^(?:条目ID|站点ID|编号|资源ID)$/i.test(k));
    const sizes = keys.map((key,j)=>width(key,data.map(row=>row[j])));
    sizes[0] = Math.max(115,sizes[0]);
    sizes[1] = Math.max(126,sizes[1]);
    if (keys.length>3) sizes[3] = Math.max(133,sizes[3]);
    sheet.showGridLines = false;
    sheet.tabColor = accent;
    const top = sheet.getRange("A1:"+last+heading);
    top.format.font=font(ink);
    top.format.verticalAlignment="center";
    for(const [j,size] of sizes.entries()) sheet.getCell(0,j).format.columnWidthPx=size;
    [10,36,3,31,28,37].forEach((height,j)=>sheet.getCell(j,0).format.rowHeightPx=height);
    sheet.getRange("A2").values=[[title]];
    sheet.getRange("A2").format.font=font(ink,true,16);
    for (const [i,[label,key,value]] of metrics.entries()) {
        const target=3+2*i;
        if(!n || keys.length<=target+1 || column(key)<0) continue;
        const cell=sheet.getCell(1,target+1);
        const col=letter(column(key));
        const criteria=typeof value==="string" ? '"'+value+'"' : String(value);
        const expected=data.filter(row=>row[column(key)]===value).length;
        sheet.getCell(1,target).values=[[label]];
        sheet.getCell(1,target).format.font=font(muted,true);
        cell.formulas=[["=COUNTIFS("+col+(heading+1)+":"+col+end+","+criteria+")"]];
        cell.format.font=font(accent,true,14);
        cell.format.horizontalAlignment="center";
        cell.setNumberFormat("#,##0");
        tests.push([cell,expected,file+" "+label]);
    }
    sheet.getRange("A3:"+last+"3").format.fill=accent;
    sheet.getRange("A4").values=[[explanation]];
    sheet.getRange("A4").format.font=font(muted);
    sheet.getRange("A5").values=[["记录总数"]];
    sheet.getRange("A5").format.font=font(accent,true);
    const keyCol=letter(id>=0?id:0);
    if (n) sheet.getRange("B5").formulas=[["=COUNTA("+keyCol+(heading+1)+":"+keyCol+end+")"]];
    else sheet.getRange("B5").values=[[0]];
    sheet.getRange("B5").setNumberFormat('#,##0" 条"');
    sheet.getRange("B5").format.font=font(accent,true,11);
    sheet.getRange("B5").format.horizontalAlignment="center";
    if (keys.length>=3) {
        sheet.getRange("C5").values=[["未实播"]];
        sheet.getRange("C5").format.font=font("#90431E",true);
        sheet.getRange("C5").format.fill="#FFF0D9";
        sheet.getRange("C5").format.horizontalAlignment="center";
    }
    if (keys.length>=4) {
        sheet.getRange("D5").values=[["来源为 "+file+".csv"]];
        sheet.getRange("D5").format.font=font(muted);
    }
    const header=sheet.getRange("A"+heading+":"+last+heading);
    header.values=[keys];
    if(n) {
        const body=sheet.getRange("A"+(heading+1)+":"+last+end);
        body.values=data;
        const table=sheet.tables.add("A"+heading+":"+last+end,true,"X3_"+file);
        table.style="TableStyleLight9";
        table.showFilterButton=true;
        body.format.font=font(ink);
        body.format.verticalAlignment="center";
        body.format.rowHeightPx=33;
        body.format.wrapText=true;
        for (const key of keys) {
            const j=column(key);
            const cells=sheet.getRangeByIndexes(heading,j,n,1);
            const numeric=data.some(r=>typeof r[j]==="number");
            if(numeric) {
                cells.setNumberFormat(key==="目录成功"?'0"/3"':data.some(r=>typeof r[j]==="number"&&!Number.isInteger(r[j]))?"#,##0.00":"#,##0");
                cells.format.horizontalAlignment="center";
            } else {
                cells.setNumberFormat("@");
                cells.format.horizontalAlignment="left";
            }
            if (j===id) cells.format.font=font(accent,true);
            if (/目录成功|三轮成功数/.test(key)) {
                cells.conditionalFormats.add("cellIs",{operator:"lessThan",formula:3,format:{fill:"#FFF0D9",font:{color:"#88401A"}}});
            }
            if (key==="实播状态") cells.format.font=font("#90431E",true);
            if (key==="大类") cells.conditionalFormats.add("cellIs",{operator:"equal",formula:'"网盘授权类"',format:{fill:"#FCEEE2",font:{color:"#88401A"}}});
            if (/指纹|SHA256/i.test(key)) cells.format.font=font(muted);
            if (/^(?:失败|错误|异常)|处理|核验|判定|状态|复核|结论/.test(key) && !numeric) {
                for (const text of ["失败","超时","异常"]) {
                    cells.conditionalFormats.add("containsText",{text,format:{fill:"#FCE9E7",font:{color:"#8E3229"}}});
                }
            }
        }
        for (const [i,row] of data.entries()) {
            const lines=Math.max(...row.map((v,j)=>Math.ceil(measure(v)/(sizes[j]-26))));
            if (lines>1) sheet.getCell(i+heading,0).format.rowHeightPx=20*lines+11;
        }
    }
    header.format.fill=accent;
    header.format.font=font("#FFFFFF",true);
    header.format.horizontalAlignment="center";
    header.format.verticalAlignment="center";
    header.format.borders={insideVertical:{style:"thin",color:"#FFFFFF"}};
    for (const [j,key] of keys.entries()) {
        if (/目录成功|三轮成功数|两测通过|实播状态|判定依据/.test(key)) sheet.getCell(heading-1,j).format.fill="#156368";
    }
    sheet.freezePanes.freezeRows(heading);
    sheet.freezePanes.freezeColumns(2);
}

for (const def of definitions) {
    const [file,name] = def;
    const {keys,data}=await read(file);
    const sheet=workbook.worksheets.add(name);
    build(sheet,def,keys,data);
    loaded.push({file,sheet,keys,data});
}
// Reconcile the shortlist with evidence IDs, not with display names. One
// playlist may contribute several channels, so compare frequencies per ID.
if (recheck) {
    const [picks,sites,drive] = loaded.map(({keys,data})=>
        data.map(row=>Object.fromEntries(keys.map((k,j)=>[k,row[j]]))));
    const byId = new Map(sites.map(r=>[r.条目ID,r]));
    assert.equal(new Set([...sites,...drive].map(r=>r.条目ID)).size,sites.length+drive.length);
    assert.equal(new Set(picks.map(r=>r.条目ID)).size,picks.length);
    assert.deepEqual(new Set(picks.map(r=>r.条目ID)),new Set(sites.filter(r=>
        ["清单两测通过","仅目录与直链"].includes(r.入选分级)).map(r=>r.条目ID)));
    for(const r of picks) {
        assert.equal(byId.get(r.条目ID).入选分级,r.入选分级);
        if (r.入选分级==="清单两测通过") assert(r.清单两测通过 > 0);
    }
} else {
const [picks,drive,sites,metadata] = loaded.map(({keys,data})=>
    data.map(row=>Object.fromEntries(keys.map((k,j)=>[k,row[j]]))));
const excluded = new Set(drive.map(row=>row.条目ID));
const tested = new Set(metadata.map(row=>row.条目ID));
assert.equal(excluded.size,drive.length);
assert.equal(tested.size,metadata.length);
assert.equal(new Set(sites.map(r=>r.条目ID)).size,sites.length);
assert.deepEqual(excluded,new Set(sites.filter(row=>row.大类==="网盘授权类").map(row=>row.条目ID)));
for (const row of picks) {
    assert(tested.has(row.入选来源) && !excluded.has(row.入选来源),"Unverified candidate ID");
}
for(const row of metadata) {
    assert(!excluded.has(row.条目ID),"Drive included in probe results");
    assert.equal(row.入选数,picks.filter(r=>r.入选来源===row.条目ID).length,"Mismatched pick count");
}
if (picks.length) {
    const {sheet,keys} = loaded[0];
    const idx=keys.indexOf("类型");
    if (idx>=0 && tests.length) {
        const sample=sheet.getCell(heading,idx);
        const value=sample.values[0][0];
        sample.values=[[value==="点播站点"?"直播频道":"点播站点"]];
        workbook.recalculate();
        assert.equal(tests[0][0].values[0][0],tests[0][1]+(value==="点播站点"?-1:1));
        sample.values=[[value]];
    }
}
}
workbook.recalculate();
for (const [cell,expected,label] of tests) assert.equal(cell.values[0][0],expected,label);
for(const {file,sheet,data,keys} of loaded) {
    assert.equal(sheet.getRange("B5").values[0][0],data.length,file+" total");
    if (data.length) {
        for (const i of new Set([0,Math.floor(data.length/2),data.length-1])) {
            const row=sheet.getRangeByIndexes(heading+i,0,1,keys.length).values[0];
            assert.deepEqual(row,data[i],file+" sample row "+i);
        }
    }
    const check=await workbook.inspect({kind:"table",range:sheet.name+"!A5:D8",include:"values,formulas",
        tableMaxRows:4,tableMaxCols:4,maxChars:400});
    console.log(check.ndjson.slice(0,260));
    const image=await workbook.render({sheetName:sheet.name,
        range:"A1:"+letter(Math.min(8,keys.length-1))+Math.min(heading+data.length,14),scale:1,format:"png"});
    await fs.writeFile(path.join(scratch,file+".png"),new Uint8Array(await image.arrayBuffer()));
}
const scan=await workbook.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!",
    options:{useRegex:true,maxResults:20},summary:"formula errors",maxChars:400});
console.log(scan.ndjson);
await fs.mkdir(path.dirname(dest),{recursive:true});
const file=await SpreadsheetFile.exportXlsx(workbook);
await file.save(dest);
console.log(JSON.stringify({dest,counts:Object.fromEntries(loaded.map(d=>[d.file,d.data.length]))}));
