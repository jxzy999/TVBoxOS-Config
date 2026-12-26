package com.github.tvbox.osc.api;

import android.app.Activity;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Xml;
import android.widget.TextView;
import dalvik.system.DexClassLoader;
import dalvik.system.PathClassLoader;
import org.json.*;
import org.xmlpull.v1.XmlPullParser;
import java.io.*;
import java.lang.reflect.InvocationTargetException;
import java.util.*;
import java.util.concurrent.*;

/** No permissions, no accounts, disposable offline emulator only. */
public class Check extends Activity {
    TextView view;
    int budgetMs;
    ClassLoader host;
    final ExecutorService pool = Executors.newCachedThreadPool();
    private void status(String text) { runOnUiThread(() -> view.setText("X3    ·    API 23    /    Offline QA\n\n" + text)); }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        view = new TextView(this);
        view.setTextSize(22);
        view.setPadding(30,40,20,10);
        setContentView(view);
        getWindow().addFlags(128);
        new Thread(() -> {
            try { run(); }
            catch (Throwable e) { status("Stopped  " + reason(e)); }
        }).start();
    }

    String read(String name) throws Exception {
        try (BufferedReader input = new BufferedReader(new InputStreamReader(getAssets().open(name), "UTF-8"))) {
            StringBuilder s = new StringBuilder();
            String v;
            while ((v = input.readLine()) != null) s.append(v).append('\n');
            return s.toString().replace("\ufeff", "");
        }
    }

    // A cancelled task can still return. Snapshot and mutate its JSON under the
    // same lock, without holding it while an untrusted invocation is running.
    static void field(JSONObject obj,String k,Object v) throws JSONException {
        synchronized (obj) { obj.put(k,v); }
    }

    void record(JSONObject obj) throws Exception {
        try (OutputStream stream = openFileOutput("events", MODE_APPEND)) {
            synchronized (obj) { obj.put("atMs", System.currentTimeMillis()); stream.write((obj.toString()+"\n").getBytes("UTF-8")); }
        }
    }

    static String reason(Throwable e) {
        while ((e instanceof InvocationTargetException || e instanceof ExecutionException) && e.getCause()!=null)
            e = e.getCause();
        return e.getClass().getSimpleName().replaceAll("[^a-zA-Z0-9_]", "");
    }

    int count(JSONObject row, String suffix) throws Exception {
        String s = read(row.getString("id") + suffix + ".body");
        int count = 0;
        if ("xml".equals(row.getString("fmt"+suffix))) {
            XmlPullParser p = Xml.newPullParser();
            p.setInput(new StringReader(s));
            boolean id=false, name=false, url=false;
            int type;
            while ((type=p.next())!=XmlPullParser.END_DOCUMENT) {
                if (type == XmlPullParser.START_TAG) {
                    String tag=p.getName();
                    if (tag.equals("video")) {id=false;name=false;url=false;}
                    if (tag.equals("id")) id=!p.nextText().trim().isEmpty();
                    if (tag.equals("name")) name=!p.nextText().trim().isEmpty();
                    if (tag.equals("dd") && !p.nextText().trim().isEmpty()) url=true;
                } else if (type == XmlPullParser.END_TAG && p.getName().equals("video")
                    && id && name && (suffix.isEmpty() || url)) count++;
            }
        } else {
            JSONArray arr=new JSONObject(s).getJSONArray("list");
            for (int i=0;i<arr.length();i++) {
                JSONObject x=arr.getJSONObject(i);
                if (!x.optString("vod_id").isEmpty() && !x.optString("vod_name").isEmpty()
                        && (suffix.isEmpty() || !x.optString("vod_play_url").isEmpty())) count++;
            }
        }
        return count;
    }

    void check(JSONObject row, JSONObject result) throws Exception {
        String section=row.getString("section");
        JSONObject doc=new JSONObject().put("sites",new JSONArray());
        if (section.equals("parses")) doc.put("lives",new JSONArray().put(new JSONObject().put("url","fixture")));
        doc.put(section,new JSONArray().put(row.getJSONObject("data")));
        com.google.gson.JsonObject parsed = ConfigDocument.parse(doc.toString());
        if (section.equals("lives")) ConfigDocument.liveIndex(parsed, 0);
        result.put("config", "OK");
        if (row.has("fmt")) result.put("homeRows",count(row,""));
        if (row.has("fmt.detail")) result.put("detailRows",count(row,".detail"));
        if ("SCRIPT".equals(row.optString("state"))) {
            String s = read(row.getString("dep")+".txt");
            result.put("script", s.trim().isEmpty()?"EMPTY":"READ_ONLY");
        }
    }

    ClassLoader load(String key, JSONObject result) throws Exception {
        File jar = new File(getCacheDir(), key+".jar");
        try (InputStream in=getAssets().open(key+".jar"); OutputStream out=new FileOutputStream(jar)) {
            byte[] buf=new byte[32768];
            int n;
            while ((n=in.read(buf))!=-1) out.write(buf,0,n);
        }
        ClassLoader cl = new DexClassLoader(jar.getPath(), getDir("dex",0).getPath(), null, host);
        try {
            cl.loadClass("com.github.catvod.spider.Init").getMethod("init",Context.class).invoke(null,getApplicationContext());
            result.put("packageInit","OK");
        } catch (Throwable e) { result.put("packageInit",reason(e)); }
        return cl;
    }

    static String data(Object s) {
        if (s==null || s.toString().trim().isEmpty()) return "EMPTY";
        try {
            JSONObject o=new JSONObject(s.toString());
            for(String k:new String[]{"class","list"}) {
                JSONArray a=o.optJSONArray(k);
                if (a!=null && a.length()>0) return "ROWS";
            }
            return "NO_ROWS";
        } catch (Throwable e) {return "INVALID";}
    }

    void runSite(ClassLoader loader, JSONObject site, JSONObject result) throws Exception {
        Class<?> base=host.loadClass("com.github.catvod.crawler.Spider");
        String api=site.getString("api").substring(4);
        Object spider=base.cast(loader.loadClass("com.github.catvod.spider."+api).newInstance());
        field(result,"entry","OK");
        try {base.getField("siteKey").set(spider,site.optString("key"));} catch(NoSuchFieldException ignored) {}
        Class<?> apiClass=host.loadClass("com.github.catvod.crawler.SpiderApi");
        try { base.getMethod("initApi",apiClass).invoke(spider,apiClass.newInstance()); }
        catch (NoSuchMethodException ignored) {}
        base.getMethod("init",Context.class,String.class).invoke(spider,getApplicationContext(),site.optString("ext"));
        field(result,"init","OK");
        try {
            JSONObject home=query(base,spider,result,"home","homeContent",new Class[]{boolean.class},true);
            JSONObject recent=query(base,spider,result,"recent","homeVideoContent",new Class[]{});
            JSONObject search=null;
            if (!"0".equals(site.optString("searchable","1")) && !"false".equals(site.optString("searchable"))) {
                search=query(base,spider,result,"search","searchContent",new Class[]{String.class,boolean.class},"自然",false);
            } else field(result,"search","DISABLED");
            String category=first(home,"class","type_id");
            JSONObject page=null;
            if (!category.isEmpty()) {
                page=query(base,spider,result,"category","categoryContent",
                        new Class[]{String.class,String.class,boolean.class,HashMap.class},category,"1",false,new HashMap<String,String>());
            }
            for (JSONObject source:new JSONObject[]{page,search,recent,home}) {
                String id=first(source,"list","vod_id");
                if (id.isEmpty()) continue;
                JSONObject detail=query(base,spider,result,"detail","detailContent",new Class[]{List.class},Collections.singletonList(id));
                String playlist=first(detail,"list","vod_play_url");
                field(result,"hasEpisodes",!playlist.isEmpty());
                if(!playlist.isEmpty() && playlist.length()<=1024*1024) {
                    String flag=first(detail,"list","vod_play_from").split("[$]{3}",2)[0];
                    String part=playlist.split("[$]{3}|#",2)[0];
                    String value=part.substring(part.indexOf('$')+1);
                    if(!value.isEmpty() && value.length()<=4096) {
                        // Never fetch the returned player URL. Only classify this sample.
                        query(base,spider,result,"resolve","playerContent",
                            new Class[]{String.class,String.class,List.class},flag,value,Collections.emptyList());
                    }
                }
                break;
            }
        } finally {
            try {base.getMethod("destroy").invoke(spider);} catch(Throwable ignored) {}
        }
    }

    // Pass only real returned IDs to the next stage. Never export titles, ids or media URLs.
    static String first(JSONObject doc,String array,String field) {
        JSONArray rows=doc==null?null:doc.optJSONArray(array);
        JSONObject row=rows==null?null:rows.optJSONObject(0);
        return row==null||row.isNull(field)?"":row.optString(field,"").trim();
    }

    static JSONObject query(Class<?> base,Object spider,JSONObject result,String key,String method,
                            Class<?>[] types,Object... args) throws Exception {
        try {
            Object raw=base.getMethod(method,types).invoke(spider,args);
            String value=raw==null ? "" : raw.toString().trim();
            if(value.length()>1024*1024) {
                field(result,key,"TOO_LARGE");
                return null;
            }
            String status=data(value);
            if("resolve".equals(key) && !value.isEmpty() && !"INVALID".equals(status)) {
                JSONObject obj=new JSONObject(value);
                String url=obj.optString("url","").toLowerCase(Locale.ROOT);
                if(url.isEmpty()) status="EMPTY";
                else if(url.startsWith("proxy://") ||
                        url.matches("https?://(?:localhost|127[.]0[.]0[.]1)(?::[0-9]+)?/proxy(?:[/?].*|$)"))
                    status="LOCAL_PROXY";
                else if(obj.optInt("parse",0)>0 || obj.optInt("jx",0)>0)status="NEEDS_PARSE";
                else status="CANDIDATE";
            }
            field(result,key,status);
            if ("ROWS".equals(status)) {
                JSONObject doc=new JSONObject(value);
                JSONArray groups=doc.optJSONArray("class"), list=doc.optJSONArray("list");
                int ids=0, menus=0;
                if(list!=null) for(int i=0;i<list.length();i++) {
                    JSONObject row=list.optJSONObject(i);
                    if(row!=null && !row.optString("vod_id","").isEmpty() &&
                            !row.optString("vod_name","").isEmpty())ids++;
                }
                if(groups!=null) for(int i=0;i<groups.length();i++) {
                    JSONObject row=groups.optJSONObject(i);
                    if(row!=null && !row.optString("type_id","").isEmpty() &&
                            !row.optString("type_name","").isEmpty())menus++;
                }
                field(result,key+"Count",ids);
                field(result,key+"Groups",menus);
                return doc;
            }
        } catch (Throwable e) {
            field(result,key,reason(e));
        }
        return null;
    }

    // Keep a small, bounded set of independent spiders in flight. No media or network calls.
    void batch(ClassLoader loader, List<JSONObject> rows, long firstStart, JSONObject loaded) throws Exception {
        List<Future<?>> tasks=new ArrayList<>();
        List<JSONObject> results=new ArrayList<>();
        long now=SystemClock.elapsedRealtime();
        for (JSONObject row:rows) {
            String id=row.getString("id");
            JSONObject r=new JSONObject().put("id",id).put("phase","runtime").put("budgetMs",budgetMs)
                    .put("hash",row.getString("hash")).put("dep",row.getString("dep"));
            if (results.isEmpty() && loaded.has("packageInit"))
                r.put("packageInit",loaded.getString("packageInit"));
            else record(new JSONObject().put("id",id).put("phase","start"));
            results.add(r);
            tasks.add(pool.submit(() -> {
                try {runSite(loader,row.getJSONObject("data"),r);}
                catch(Throwable e){try {field(r,"error",reason(e));} catch(Exception ignored) {}}
            }));
        }
        for (int i=0;i<tasks.size();i++) {
            Future<?> task=tasks.get(i);
            JSONObject r=results.get(i);
            try {task.get(Math.max(1,budgetMs+now-SystemClock.elapsedRealtime()),TimeUnit.MILLISECONDS);}
            catch (TimeoutException e) {
                task.cancel(true);
                synchronized(r) {
                    r.put("error","TIMEOUT");
                    record(r.put("ms",SystemClock.elapsedRealtime()-(i==0?firstStart:now)));
                }
                continue;
            }
            record(r.put("ms",SystemClock.elapsedRealtime()-(i==0?firstStart:now)));
        }
    }

    void run() throws Exception {
        String group=getIntent().getStringExtra("group");
        boolean runtime=group!=null;
        int offset=getIntent().getIntExtra("offset",0), ix=0;
        budgetMs=Math.min(30000,Math.max(1000,getIntent().getIntExtra("budget",3000)));
        String filter=getIntent().getStringExtra("only");
        Set<String> only=new HashSet<>();
        if (filter!=null) only.addAll(Arrays.asList(filter.split(",")));
        int width=Math.min(8,Math.max(1,getIntent().getIntExtra("batch",1)));
        List<JSONObject> pending=new ArrayList<>();
        JSONObject loaded=new JSONObject();
        long began=0;
        ClassLoader loader=null;
        if (runtime) {
            ApplicationInfo info=getPackageManager().getApplicationInfo("com.github.tvbox.osc.jun.x3",0);
            host=new PathClassLoader(info.sourceDir, info.nativeLibraryDir, getClassLoader());
        }
        for (String line:read("items").split("\n")) {
            JSONObject row=new JSONObject(line);
            if (runtime && (!"DEX".equals(row.optString("state")) || !group.equals(row.optString("dep")))) continue;
            if (runtime && !only.isEmpty() && !only.contains(row.getString("id"))) continue;
            if (ix++ < offset) continue;
            String id=row.getString("id");
            if(runtime && width>1) {
                if(pending.isEmpty()) began=SystemClock.elapsedRealtime();
                if(loader==null) {
                    record(new JSONObject().put("id",id).put("phase","start"));
                    loader=load(group,loaded);
                }
                pending.add(row);
                if(pending.size()==width) {
                    status("Plugin   "+ix+"     "+id);
                    batch(loader,pending,began,loaded);
                    pending.clear();
                    loaded=new JSONObject();
                }
                continue;
            }
            JSONObject result=new JSONObject().put("id",id).put("hash",row.getString("hash"));
            long start=SystemClock.elapsedRealtime();
            if (!runtime) {
                if (ix%25==1) status("Config   "+ix+"     "+id);
                try {check(row,result);} catch (Throwable e) {result.put("error",reason(e));}
                result.put("phase","config");
            } else {
                status("Plugin   "+ix+"     "+id);
                record(new JSONObject().put("id",id).put("phase","start"));
                result.put("phase","runtime").put("budgetMs",budgetMs).put("dep",group);
                if (loader==null) loader=load(group,result);
                final ClassLoader cl=loader;
                Future<?> f=pool.submit(() -> {
                    try {runSite(cl,row.getJSONObject("data"),result);}
                    catch(Throwable e){try {field(result,"error",reason(e));} catch (Exception ignored) {}}
                });
                try {f.get(budgetMs,TimeUnit.MILLISECONDS);}
                catch (TimeoutException e) {
                    f.cancel(true);
                    synchronized(result) { record(result.put("error","TIMEOUT").put("ms",SystemClock.elapsedRealtime()-start)); }
                    status("TIMEOUT   "+id);
                    return;
                }
            }
            record(result.put("ms",SystemClock.elapsedRealtime()-start));
        }
        if(!pending.isEmpty()) batch(loader,pending,began,loaded);
        record(new JSONObject().put("phase","done").put("group",runtime?group:"config").put("n",ix));
        status("Completed    "+ix);
    }
}
