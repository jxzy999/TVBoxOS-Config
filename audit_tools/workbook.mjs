// node audit_tools/workbook.mjs audit /private/output.xlsx [/private/previews]
// Requires @oai/artifact-tool. All inputs are offline, redacted CSV exports.
import {createRequire} from "node:module";
import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import {fileURLToPath, pathToFileURL} from "node:url";
import assert from "node:assert/strict";
const require=createRequire(import.meta.url);
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const modulePath=require.resolve('@oai/artifact-tool',{paths:[root,process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES].filter(Boolean)});
const { Workbook, SpreadsheetFile }=await import(pathToFileURL(modulePath).href);
const dir=path.resolve(process.argv[2] || path.join(root,'audit'));
const dest=path.resolve(process.argv[3] || 'X3多仓资源核验表.xlsx');
const work=process.argv[4]?path.resolve(process.argv[4]):await fs.mkdtemp(path.join(os.tmpdir(),'x3-workbook-'));
await fs.mkdir(work,{recursive:true});
const clean = v => {
    // All upstream values are text unless explicitly typed. Never build a
    // formula or a link from a resource name, remote path, or plugin field.
    if (v === undefined || v === null || v === '') return '';
    let s = String(v).replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/gu,'').replace(/[\r\n]+/g,' ');
    s = s.replace(/(?:https?|ftp|file|magnet|data|javascript|ws|wss|thunder|ed2k|content):(?:\/\/)?\S+/giu,'[地址已隐去]')
         .replace(/\bwww\.\S+/giu,'[地址已隐去]')
         .replace(/\b(?:authorization|token|access_key|password|cookie|userpass|auth_key)\s*[:=]\s*\S+/giu,'[认证信息已隐去]');
    return /^[\s\uFEFF]*[=@+-]/u.test(s) ? "'"+s : s;
};
// Parse untrusted source CSV strictly as text. Spreadsheet import routines
// can evaluate leading "=" before we have the opportunity to escape it.
const parseCsv = source=>{
    const rows=[];
    let quoted=false,field='',fields=[];
    for(let i=0;i<source.length;i++){
        const ch=source[i];
        if(ch==='"'&&(quoted||field==='')){
            if(quoted&&source[i+1]==='"'){field+='"';i++;}
            else quoted=!quoted;
        } else if(!quoted&&(ch===','||ch==='\n'||ch==='\r')){
            fields.push(field);field='';
            if(ch!==','){
                rows.push(fields);fields=[];
                if(ch==='\r'&&source[i+1]==='\n')i++;
            }
        } else field+=ch;
    }
    assert.ok(!quoted,'unclosed quoted CSV field');
    if(fields.length||field.length)rows.push([...fields,field]);
    return rows.filter(row=>row.some(x=>x.length));
};
assert.deepEqual(parseCsv('a,"b,c"\r\n"=2+3","a""b"\n'),[['a','b,c'],['=2+3','a"b']]);
assert.equal(clean('=2+3'),"'=2+3");
const csv = async filename=>{
    const source=(await fs.readFile(path.join(dir,filename),'utf8')).replace(/^\uFEFF/,'');
    let [heads,...matrix]=parseCsv(source);
    heads=heads.map(v=>clean(v.trim()));
    assert.equal(new Set(heads).size,heads.length,'duplicate CSV header in '+filename);
    assert.ok(matrix.every(row=>row.length===heads.length),'CSV field count mismatch '+filename);
    return matrix.map(row=>Object.fromEntries(heads.map((key,j)=>[key,clean(row[j])])
        .filter(([key])=>['地址数','地址集合SHA256'].includes(key)||!/(?:地址|凭据|口令|密钥|password|secret|token|url|cookie|authorization|auth_key)/iu.test(key))));
};
const records=await csv('resources.csv'),lines=await csv('lines.csv'),extras=await csv('extras.csv');
const settings=await csv('settings.csv'),channels=await csv('channels.csv');
const order=(preferred,rows)=>[...new Set([...preferred.filter(k=>Object.hasOwn(rows[0]??{},k)),...Object.keys(rows[0]??{})])];
for (const [rows,keys] of [[settings,['线路','字段','序号']],[channels,['直播条目ID','序号']]]) {
    assert.ok(rows.length&&keys.every(key=>rows.every(r=>r[key])),'Empty settings or channel key');
    assert.equal(rows.length,new Set(rows.map(r=>keys.map(k=>r[k]).join('/'))).size,'Duplicate settings or channel key');
}
for(const [rows,required] of [
    [records,['条目ID','线路','名称','内容标签','声明画质','检测状态','运行终态','元数据检查','本轮模拟器','本轮播放','核验结论','发布判定']],
    [lines,['线路','线路名称','获取结果','站点','直播','解析','配置指纹']],
    [extras,['条目ID','线路','名称','资源类型','本轮模拟器','本轮播放','发布判定']]]){
    assert.ok(rows.length>0,'required input is empty');
    for(const name of required) assert.ok(Object.hasOwn(rows[0],name),'missing column '+name);
    const id=rows===lines?'线路':'条目ID';
    assert.equal(rows.length,new Set(rows.map(r=>r[id])).size,'duplicate '+id);
    assert.ok(rows.every(r=>r[id]!==''),'blank '+id);
}
const wb=Workbook.create();
const summary=wb.worksheets.add('核验总览');
const route=wb.worksheets.add('线路统计');
const main=wb.worksheets.add('上游站点');
const aux=wb.worksheets.add('直播解析与自采');
const settingSheet=wb.worksheets.add('线路设置');
const channelSheet=wb.worksheets.add('频道清单');
const guide=wb.worksheets.add('核验说明');
const navy='#183952',ink='#223A4B',muted='#576C7D',blue='#2468A4',accent='#096B67',warm='#9D4A12';
const font='Arial';
for(const s of [summary,route,main,aux,settingSheet,channelSheet,guide])s.showGridLines=false;
summary.tabColor=navy;route.tabColor=blue;guide.tabColor='#8297A5';
const col=n=>n>=26?col(Math.floor(n/26)-1)+String.fromCharCode(65+n%26):String.fromCharCode(65+n);
const len=s=>[...String(s??'')].reduce((n,c)=>n+(/[\x00-\x7f]/.test(c)?7.8:15),0);
const unique=(rows,key)=>[...new Set(rows.map(r=>r[key]).filter(Boolean))];
const cnt=(rows,k,v)=>rows.filter(r=>r[k]===v).length;
const h=(s,r,height)=>s.getRange('A'+r).format.rowHeightPx=height;
const widths=(s,a)=>a.forEach((w,j)=>{s.getRange(col(j)+'1').format.columnWidthPx=w;});
const base=(r)=>{r.format.font={name:font,size:10,color:ink};r.format.verticalAlignment='center';};
const set=(s,a,v)=>{s.getRange(a).values=[[v]]};
const formula=(s,a,fx)=>{s.getRange(a).formulas=[['='+fx]]};
const title=(s,heading,last,caption)=>{
    h(s,1,10);h(s,2,37);h(s,3,30);h(s,4,8);
    set(s,'A2',heading);
    const titlebar=s.getRange('A2:'+last+'2');
    titlebar.format.font={name:font,size:15,bold:true,color:navy};
    titlebar.format.verticalAlignment='center';
    titlebar.format.borders={bottom:{style:'thin',color:blue}};
    set(s,'A3',caption);
    const r=s.getRange('A3:'+last+'3');
    r.format.font={name:font,size:10,color:muted,italic:true};r.format.verticalAlignment='center';
};
const header=(s,range,shade=navy)=>{
    let q=s.getRange(range);
    q.format.fill=shade;
    q.format.horizontalAlignment='center';q.format.verticalAlignment='center';
    q.format.font={name:font,size:10,bold:true,color:'#FFFFFF'};
    q.format.borders={insideVertical:{color:'#FFFFFF',style:'thin'}};
};
const specs={
   '字段':172,'序号':96,'类型':127,'内容SHA256':305,'直播条目ID':140,'分组':205,'频道名':275,'地址数':105,'地址集合SHA256':305,'播放核验':140,'记录来源':270,
   '条目ID':116,'线路':85,'名称':239,'线路名称':246,'内容标签':186,'声明画质':168,'实测画质':145,'配置播放器':180,
   '资源类型':132,'本轮模拟器':175,'本轮首页':180,'本轮搜索':180,'本轮接口':159,'本轮播放':145,
   '核验结论':193,'发布判定':118,'下一步':279,'检测状态':226,'隔离初始化':187,'隔离首页':140,'隔离搜索':185,
   '运行终态':300,'元数据检查':287,'隐私安全':194,'真实在线播放':158,'发布状态':260,'资源指纹':295,'依赖指纹':295,'依赖结果':226
};
const styles={warn:{fill:'#FFF0D8',font:{bold:true,color:warm}},bad:{fill:'#FBE7E5',font:{color:'#A23C2A',bold:true}}};
const toCell=(key,val)=>['线路','站点','直播','解析','序号','地址数','本轮耗时毫秒'].includes(key)&&/^\d{1,9}$/.test(val)?Number(val):val||null;
const columns=new Map();
function makeTable(sheet, rows, keys, note, id, nFixed=3){
    columns.set(sheet,keys);
    const last=rows.length+2,lastcol=col(keys.length-1);
    let widthsUsed=keys.map(k=>Math.max(specs[k]||185,Math.min(370,len(k)+57)));
    widths(sheet,widthsUsed);
    h(sheet,1,32);h(sheet,2,34);
    set(sheet,'A1',note);
    sheet.getRange('A1').format.font={name:font,size:10,italic:true,color:muted};
    sheet.getRange('A1').format.verticalAlignment='center';
    const body=sheet.getRange('A3:'+lastcol+last);
    const data=rows.map(row=>keys.map(key=>toCell(key,row[key])));
    body.values=data;
    sheet.getRange('A2:'+lastcol+'2').values=[keys];
    const table=sheet.tables.add('A2:'+lastcol+last,true,id);
    table.style='TableStyleLight9';table.showFilterButton=true;
    base(body); body.format.wrapText=true;body.format.rowHeightPx=31;
    header(sheet,'A2:'+lastcol+'2');
    for(let j=0;j<keys.length;j++){
        let a=col(j),key=keys[j],r=sheet.getRange(a+'3:'+a+last);
        if(key==='条目ID'||key==='直播条目ID'){r.format.font={bold:true,size:10,name:font,color:blue};}
        if(key==='线路') {r.setNumberFormat('00');r.format.horizontalAlignment='center';}
        if(['本轮播放','本轮模拟器','发布判定','下一步','核验结论'].includes(key))header(sheet,a+'2',accent);
        if(key==='发布判定'){
            r.conditionalFormats.add('cellIs',{operator:'equal',formula:'"待复核"',format:styles.warn});
        }
        if(key==='本轮播放'){
            for(const t of ['未出帧','播放失败'])r.conditionalFormats.add('cellIs',{operator:'equal',formula:'"'+t+'"',format:styles.bad});
        }
        if(key==='依赖指纹'||key==='资源指纹'||key.endsWith('SHA256')){r.format.font={name:font,size:10,color:muted};r.setNumberFormat('@');}
        if(key==='序号'||key==='地址数'){r.format.horizontalAlignment='center';}
    }
    // Fit long names and hashes without widening the normal review area.
    const heights=data.map(row=>Math.max(1,...row.map((val,j)=>Math.ceil(len(val)/(widthsUsed[j]-22)))));
    for(let k=0;k<data.length;){
        let end=k+1;while(end<data.length&&heights[k]===heights[end])end++;
        if(heights[k]>1)sheet.getRange('A'+(k+3)+':A'+(end+2)).format.rowHeightPx=heights[k]*21+7;
        k=end;
    }
    sheet.freezePanes.freezeRows(2);sheet.freezePanes.freezeColumns(nFixed);
}
makeTable(main,records,order(['条目ID','线路','名称','资源类型','本轮模拟器','本轮接口','本轮播放','核验结论','发布判定','下一步',
    '目录预览','内容标签','声明画质','实测画质','本轮首页','本轮搜索','依赖结果','本轮异常','本轮耗时毫秒','运行证据','配置解析','脚本状态','依赖声明校验','线路名称','配置播放器',
    '检测状态','隔离初始化','隔离首页','隔离搜索','运行终态','元数据检查','隐私安全','真实在线播放','发布状态','资源指纹','依赖指纹'],records),
    '来源为上游分类矩阵及 resources.csv。按条目 ID 追溯原记录，筛选「发布判定」查看本轮入选情况。','X3Upstream');
makeTable(aux,extras,order(['条目ID','线路','名称','资源类型','本轮接口','本轮模拟器','本轮播放','发布判定','下一步','目录预览','资源指纹'],extras),
    '来源为 extras.csv。直播、解析及自采视频单列核验，沿用各自编号。','X3Extras');
makeTable(settingSheet,settings,['线路','字段','序号','名称','类型','内容SHA256'],
    '来源为 settings.csv。每个配置字段或数组元素单独记录，指纹用于比对版本。','X3Settings',3);
makeTable(channelSheet,channels,['直播条目ID','序号','分组','频道名','地址数','播放核验','地址集合SHA256','记录来源'],
    '按 X3 的分组规则离线重建。每份清单的组数、频道数和地址计次已与模拟器核对。播放情况见「播放核验」。','X3Channels',2);
const size=s=>s===main?records.length:s===settingSheet?settings.length:s===channelSheet?channels.length:extras.length;
const ref=(sheet,key)=>{let j=columns.get(sheet).indexOf(key);assert.ok(j>=0,'missing column '+key);
    const c=col(j);return "'"+sheet.name+"'!$"+c+"$3:$"+c+'$'+(size(sheet)+2);};
const count=(s,k,criterion)=>'COUNTIFS('+ref(s,k)+','+criterion+')';
const countLines=(line,key,criterion)=>'COUNTIFS('+ref(main,'线路')+',$A'+line+','+ref(main,key)+','+criterion+')';
const lineKeys=['线路','线路名称','获取结果','站点','直播','解析','矩阵条目','历史隔离尝试','出帧且进度通过','纳入站点','待复核站点','配置指纹'];
const lineLast=5+lines.length;
const routeData=route.getRange('A6:L'+lineLast);
base(routeData);routeData.format.wrapText=true;routeData.format.rowHeightPx=38;
widths(route,[92,269,193,76,77,77,107,131,152,113,123,318]);
title(route,'各线路的配置和站点核验','L','配置数量与指纹取自 lines.csv。矩阵记录按线路统计，空白数量表示该线路未提供数据。');
route.getRange('A5:L5').values=[lineKeys];h(route,5,34);
routeData.values=lines.map(o=>lineKeys.map(k=>toCell(k,o[k]??'')));
const routeTable=route.tables.add('A5:L'+lineLast,true,'X3Routes');
routeTable.style='TableStyleLight9';routeTable.showFilterButton=true;
header(route,'A5:L5');header(route,'G5:K5',accent);
route.getRange('A6:A'+lineLast).setNumberFormat('00');
route.getRange('A6:A'+lineLast).format.horizontalAlignment='center';
route.getRange('D6:K'+lineLast).setNumberFormat('#,##0');
route.getRange('D6:K'+lineLast).format.horizontalAlignment='center';
route.getRange('L6:L'+lineLast).format.font={name:font,size:10,color:muted};
route.getRange('L6:L'+lineLast).setNumberFormat('@');
route.getRange('G6:K'+lineLast).formulas=lines.map((o,i)=>{
    let n=6+i;
    return [count(main,'线路','$A'+n),countLines(n,'检测状态','"已完成隔离运行尝试"'),countLines(n,'本轮播放','"首帧与进度通过"'),
        countLines(n,'发布判定','"纳入"'),countLines(n,'发布判定','"待复核"')].map(f=>'='+f);
});
lines.forEach((o,i)=>h(route,i+6,Math.max(36,Math.ceil(len(o.线路名称)/245)*21+9,Math.ceil(len(o.配置指纹)/290)*21+9,Math.ceil(len(o.获取结果)/165)*21+9)));
route.freezePanes.freezeRows(5);route.freezePanes.freezeColumns(2);

const formulaTests=[];
const routeRows=lines.map(row=>records.filter(r=>String(toCell('线路',r.线路))===String(toCell('线路',row.线路))));
for(let j=0;j<routeRows.length;j++){
    const rr=routeRows[j];
    formulaTests.push([route,'G'+(j+6),rr.length],[route,'H'+(j+6),cnt(rr,'检测状态','已完成隔离运行尝试')],
        [route,'I'+(j+6),cnt(rr,'本轮播放','首帧与进度通过')],[route,'J'+(j+6),cnt(rr,'发布判定','纳入')],[route,'K'+(j+6),cnt(rr,'发布判定','待复核')]);
}

const groups=[['A','B','C'],['E','F','G'],['I','J','K']];
const groupWidth=[228,248,201];
const stage=unique(records,'本轮模拟器'),conclusion=unique(records,'核验结论'),types=unique(extras,'资源类型');
const gates=[...new Set(['纳入','待复核','不纳入',...unique(records,'发布判定'),...unique(extras,'发布判定')])];
const playback=[...new Set(['首帧与进度通过','未出帧','播放失败','未验证',...unique(records,'本轮播放'),...unique(extras,'本轮播放')])];
const content=[...new Set(records.flatMap(r=>r.内容标签.split(/[；;]/)).filter(Boolean))];
const quality=[...new Set(records.flatMap(r=>r.声明画质.split(/[；;]/)).filter(Boolean))];
const terminal=unique(records,'运行终态');
const first=5,second=first+Math.max(5,types.length+1,gates.length+1)+2,
    third=second+Math.max(stage.length,conclusion.length,playback.length)+2,
    fourth=third+Math.max(content.length,quality.length,terminal.length)+2,
    last=fourth+Math.max(3,unique(channels,'播放核验').length);
base(summary.getRange('A1:K'+last));
summary.getRange('A1:K'+last).format.rowHeightPx=27;
widths(summary,[groupWidth[0],84,86,22,groupWidth[1],84,86,22,groupWidth[2],94,94]);
title(summary,'X3 多仓资源核验','K','按配置条目计数，同名资源保留各自的来源。实际播放、发布判定和历史隔离记录分别统计。');
const head=(i,row,arr)=>{
    const [a,,c]=groups[i];let range=a+row+':'+c+row;
    summary.getRange(range).values=[arr];
    h(summary,row,34);
    header(summary,range,i===2&&row===first?accent:navy);
};
const bodyHeights={};
function body(i,r,label,f1,e1,f2,e2,isPct=true,strong=false){
    const [a,b,c]=groups[i];
    const range=summary.getRange(a+r+':'+c+r);
    if(strong) {range.format.fill='#E2EFF5';range.format.font={name:font,size:10,color:navy,bold:true};}
    else if(r%2===0)range.format.fill='#F2F6F9';
    set(summary,a+r,label);
    summary.getRange(a+r).format.wrapText=true;
    bodyHeights[r]=Math.max(bodyHeights[r]??27,Math.ceil(len(label)/(groupWidth[i]-16))*20+7);
    formula(summary,b+r,f1);formulaTests.push([summary,b+r,e1]);
    summary.getRange(b+r+':'+c+r).format.horizontalAlignment='right';
    summary.getRange(b+r).setNumberFormat('#,##0');
    if(f2!==null){
        formula(summary,c+r,f2);formulaTests.push([summary,c+r,e2]);
        summary.getRange(c+r).setNumberFormat(isPct?'0.0%':'#,##0');
    }
}
const literal=v=>'"'+v.replace(/["]/g,'""').replace(/[?*~]/g,x=>'~'+x)+'"';
head(0,first,['上游站点','条目数','站点占比']);
body(0,6,'上游站点总数','COUNTA('+ref(main,'条目ID')+')',records.length,null,null,false,true);
for(const [r,label,k,v] of [[7,'上轮隔离尝试','检测状态','已完成隔离运行尝试'],[8,'上轮接口结构符合','元数据检查','METADATA_SCHEMA_MATCH'],[9,'本轮出帧且进度通过','本轮播放','首帧与进度通过'],[10,'本轮纳入','发布判定','纳入']]){
    const n=cnt(records,k,v);
    body(0,r,label,count(main,k,literal(v)),n,'B'+r+'/$B$6',n/records.length);
}
head(1,first,['直播、解析与自采','条目数','分类占比']);
body(1,6,'补充资源总数','COUNTA('+ref(aux,'条目ID')+')',extras.length,null,null,false,true);
types.forEach((v,i)=>{const n=cnt(extras,'资源类型',v);body(1,7+i,v,count(aux,'资源类型','E'+(7+i)),n,'F'+(7+i)+'/$F$6',n/extras.length)});
head(2,first,['本轮发布判定','上游站点','补充资源']);
body(2,6,'按来源计数','B6',records.length,'F6',extras.length,false,true);
function split(r,key,labels){
    labels.forEach((v,i)=>{let row=r+i;body(2,row,v,count(main,key,'I'+row),cnt(records,key,v),count(aux,key,'I'+row),cnt(extras,key,v),false)});
}
split(7,'发布判定',gates);
const translations={
    'INIT_FAILED':'初始化失败',
    'RESTART_REQUIRED':'需重启进程',
    'LOCAL_METHODS_RETURNED':'本地调用已返回',
    'HOST_WATCHDOG_OR_PROCESS_EXIT':'监测超时或进程退出'
};
function status(i,r,key,title,groupsList,contains=false){
    head(i,r,[title,'条目数','站点占比']);
    const [a,b]=groups[i];
    const items=groupsList.map(v=>[v,records.filter(row=>contains?row[key].split(/[；;]/).includes(v):row[key]===v).length]).sort((x,y)=>y[1]-x[1]);
    for(const [j,[v,n]] of items.entries()){
        const row=r+1+j;
        const translated=key==='运行终态'&&Object.hasOwn(translations,v);
        const calc=contains?'SUMPRODUCT(--ISNUMBER(SEARCH('+a+row+','+ref(main,key)+')))':count(main,key,translated?literal(v):a+row);
        body(i,row,translated?translations[v]:v,calc,n,b+row+'/$B$6',n/records.length);
    }
}
status(0,second,'本轮模拟器','站点模拟器结果',stage);
status(1,second,'核验结论','站点核验结论',conclusion);
head(2,second,['本轮播放','上游站点','补充资源']);
split(second+1,'本轮播放',playback);
status(0,third,'内容标签','站点内容标签（可多选）',content,true);
status(1,third,'声明画质','声明画质（可多选）',quality,true);
status(2,third,'运行终态','上轮运行终态',terminal);
head(0,fourth,['配置明细','条目数','']);
body(0,fourth+1,'线路设置','COUNTA('+ref(settingSheet,'线路')+')',settings.length,null,null);
body(0,fourth+2,'直播频道记录','COUNTA('+ref(channelSheet,'直播条目ID')+')',channels.length,null,null);
body(0,fourth+3,'频道内去重地址数合计','SUM('+ref(channelSheet,'地址数')+')',channels.reduce((s,r)=>s+Number(r.地址数),0),null,null);
head(1,fourth,['频道播放核验','条目数','频道占比']);
unique(channels,'播放核验').forEach((v,i)=>{
    const n=cnt(channels,'播放核验',v),row=fourth+1+i;
    body(1,row,v,count(channelSheet,'播放核验','E'+row),n,'F'+row+'/$B$'+(fourth+2),n/channels.length);
});
head(2,fourth,['线路清单','条目数','']);
body(2,fourth+1,'上游线路','COUNTA(\'线路统计\'!$A$6:$A$'+lineLast+')',lines.length,null,null);
for(const [i,k] of [[2,'直播'],[3,'解析']]){
    let c=k==='直播'?'E':'F';
    body(2,fourth+i,'配置中的'+k+'项','SUM(\'线路统计\'!$'+c+'$6:$'+c+'$'+lineLast+')',lines.reduce((n,l)=>n+(Number(l[k])||0),0),null,null);
}
for(const [r,height] of Object.entries(bodyHeights))h(summary,Number(r),height);
for(const r of [second-1,third-1,fourth-1])h(summary,r,16);
const notes=[
    ['条目编号','按条目 ID 与原始记录对应。相同名称在不同线路中可能指向不同站点，核验时同时查看来源、资源指纹与依赖指纹。'],
    ['来源范围','线路统计保留上游线路的获取结果与各类资源数量。上游站点和补充资源分开统计，发布前仍需按实际资源去重。'],
    ['频道清单','频道明细按 X3 分组规则离线重建。每份清单的组数、频道数和地址计次均与模拟器一致。频道能否播放仍需逐个验证。'],
    ['线路设置','记录设置字段名、序号、类型及内容指纹。数组按元素拆分，部分设置没有显示名称。配置原值未随表附出。'],
    ['历史记录','站点表中的检测状态、隔离初始化、隔离首页、隔离搜索、运行终态和元数据检查来自前一阶段的分类矩阵。'],
    ['隔离尝试','上轮尝试有完整起止记录。初始化失败、超时或进程退出也会留下终态，仅有记录无法证明站点可播放。'],
    ['本轮模拟器','请结合本轮首页、搜索、接口与播放字段判断。资源能被载入或接口有返回时，播放能力仍需另行确认。'],
    ['脚本状态','JS 只在无网络的 Android 6 环境编译入口模块。导入请求未提供依赖。Python 仅在主机解析语法树。两种检查均未执行脚本。'],
    ['目录预览','预览记录候选条目及合并关系。确认本轮纳入范围时请查阅“发布判定”，发布结果以最终配置为准。'],
    ['本轮播放','只有取得视频首帧并通过进度检查的资源才记作“首帧与进度通过”。“未验证”保留为待核验，不计入实播成功数。'],
    ['画质和标签','内容和声明画质均可多选，比例按上游站点总数计算，合计可能超过 100%。实测画质单列，不能从名称推断实际输出。'],
    ['发布判定','“发布状态”保留上轮结论。“目录预览”仅表示可供试用。“发布判定”记录是否纳入正式订阅。上游条目尚未核实播放。'],
    ['实测范围','云端模拟器结果只反映本轮环境与时间。投影仪硬件解码、网络稳定性和画质仍需在真机验收。'],
    ['复核方式','先按线路与资源类型缩小范围，再按发布判定或播放结果筛选。用条目 ID 定位证据，更新配置工程数据后重新生成本表。'],
    ['数据处理','仅展示核验记录中的标识与结果。遇到名称中的完整地址或认证信息时，表内用文字替换。'],
];
widths(guide,[181,870]);title(guide,'核验口径与复核方法','B','逐条复核时保留来源和稳定编号，记录证据对应的测试阶段。');
const guideBlock=guide.getRange('A5:B'+(5+notes.length));
base(guideBlock);guideBlock.values=[['字段','核验口径'],...notes];guideBlock.format.wrapText=true;
header(guide,'A5:B5');h(guide,5,34);
for(let i=0;i<notes.length;i++){
    if(i%2===0)guide.getRange('A'+(i+6)+':B'+(i+6)).format.fill='#F1F6F9';
    guide.getRange('A'+(i+6)).format.font={name:font,color:blue,bold:true,size:10};
    h(guide,6+i,Math.max(44,20*Math.ceil(len(notes[i][1])/805)+15));
}
// Verify that the linked summary responds to the publication field, restoring
// the source before final calculation. This is never written to input files.
const probe=records.findIndex(r=>r.发布判定!=='纳入');
if(probe>=0){
    const cell=main.getRange(col(columns.get(main).indexOf('发布判定'))+(probe+3));
    const previous=cell.values[0][0];
    cell.values=[['纳入']];wb.recalculate();
    assert.equal(summary.getRange('B10').values[0][0],cnt(records,'发布判定','纳入')+1);
    cell.values=[[previous]];
}
wb.recalculate();
for(const [sheet,addr,expected] of formulaTests){
    const actual=sheet.getRange(addr).values[0][0];
    assert.ok(typeof actual==='number'&&Math.abs(actual-expected)<1e-9,
        [sheet.name,addr,'expected',expected,'actual',actual].join(' '));
}
for(const [sheet,rows] of [[main,records],[aux,extras]]){
    for(const i of [0,Math.floor(rows.length/2),rows.length-1]){
        assert.equal(sheet.getRange('A'+(3+i)).values[0][0],rows[i].条目ID);
        assert.equal(sheet.getRange('C'+(3+i)).values[0][0],rows[i].名称||null);
    }
}
const checks=await wb.inspect({kind:"table",range:"核验总览!A5:K10",include:"values,formulas",tableMaxRows:6,tableMaxCols:11,maxChars:1200});
console.log(checks.ndjson.slice(0,800));
const scan=await wb.inspect({kind:"match",searchTerm:"#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A|#NUM!|#NULL!|#SPILL!|#CALC!",options:{useRegex:true,maxResults:40},maxChars:800,summary:"final scan"});
console.log(scan.ndjson);
for(const [s,range,tag] of [[summary,'A1:K'+last,'overview'],[route,'A1:L'+Math.min(32,lineLast),'routes'],[main,'A1:J11','records'],[aux,'A1:J11','extras'],[settingSheet,'A1:F11','settings'],[channelSheet,'A1:G11','channels'],[guide,'A1:B'+(5+notes.length),'guide']]){
    const img=await wb.render({sheetName:s.name,range,scale:1,format:'png'});
    await fs.writeFile(path.join(work,tag+'.png'),new Uint8Array(await img.arrayBuffer()));
}
await fs.mkdir(path.dirname(dest),{recursive:true});
const xlsx=await SpreadsheetFile.exportXlsx(wb);
const staged=path.join(work,'review.xlsx');
await xlsx.save(staged);
await fs.copyFile(staged,dest);
console.log(JSON.stringify({dest,stations:records.length,lines:lines.length,extras:extras.length,settings:settings.length,channels:channels.length,assertions:formulaTests.length,bytes:(await fs.stat(dest)).size}));
