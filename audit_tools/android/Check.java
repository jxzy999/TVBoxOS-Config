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

    void record(JSONObject obj) throws Exception {
        try (OutputStream stream = openFileOutput("events", MODE_APPEND)) {
            stream.write((obj.toString()+"\n").getBytes("UTF-8"));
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
        result.put("entry","OK");
        try {base.getField("siteKey").set(spider,site.optString("key"));} catch(NoSuchFieldException ignored) {}
        Class<?> apiClass=host.loadClass("com.github.catvod.crawler.SpiderApi");
        try { base.getMethod("initApi",apiClass).invoke(spider,apiClass.newInstance()); }
        catch (NoSuchMethodException ignored) {}
        base.getMethod("init",Context.class,String.class).invoke(spider,getApplicationContext(),site.optString("ext"));
        result.put("init","OK");
        try {result.put("home",data(base.getMethod("homeContent",boolean.class).invoke(spider,true)));}
        catch(Throwable e){ result.put("home",reason(e)); }
        try {result.put("search",data(base.getMethod("searchContent",String.class,boolean.class).invoke(spider,"自然",false)));}
        catch(Throwable e){ result.put("search",reason(e)); }
        try {base.getMethod("destroy").invoke(spider);} catch(Throwable ignored) {}
    }

    // Keep a small, bounded set of independent spiders in flight. No media or network calls.
    void batch(ClassLoader loader, List<JSONObject> rows, long firstStart, JSONObject loaded) throws Exception {
        List<Future<?>> tasks=new ArrayList<>();
        List<JSONObject> results=new ArrayList<>();
        long now=SystemClock.elapsedRealtime();
        for (JSONObject row:rows) {
            String id=row.getString("id");
            JSONObject r=new JSONObject().put("id",id).put("phase","runtime")
                    .put("hash",row.getString("hash")).put("dep",row.getString("dep"));
            if (results.isEmpty() && loaded.has("packageInit"))
                r.put("packageInit",loaded.getString("packageInit"));
            else record(new JSONObject().put("id",id).put("phase","start"));
            results.add(r);
            tasks.add(pool.submit(() -> {
                try {runSite(loader,row.getJSONObject("data"),r);}
                catch(Throwable e){try {r.put("error",reason(e));} catch(Exception ignored) {}}
            }));
        }
        for (int i=0;i<tasks.size();i++) {
            Future<?> task=tasks.get(i);
            JSONObject r=results.get(i);
            try {task.get(Math.max(1,3000+now-SystemClock.elapsedRealtime()),TimeUnit.MILLISECONDS);}
            catch (TimeoutException e) {
                task.cancel(true);
                r.put("error","TIMEOUT");
            }
            record(r.put("ms",SystemClock.elapsedRealtime()-(i==0?firstStart:now)));
        }
    }

    void run() throws Exception {
        String group=getIntent().getStringExtra("group");
        boolean runtime=group!=null;
        int offset=getIntent().getIntExtra("offset",0), ix=0;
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
            if (runtime && !group.equals(row.optString("dep"))) continue;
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
                result.put("phase","runtime").put("dep",group);
                if (loader==null) loader=load(group,result);
                final ClassLoader cl=loader;
                Future<?> f=pool.submit(() -> {
                    try {runSite(cl,row.getJSONObject("data"),result);}
                    catch(Throwable e){try {result.put("error",reason(e));} catch (Exception ignored) {}}
                });
                try {f.get(3,TimeUnit.SECONDS);}
                catch (TimeoutException e) {
                    f.cancel(true);
                    record(result.put("error","TIMEOUT").put("ms",SystemClock.elapsedRealtime()-start));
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
