package org.x3.scriptcheck;

import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.os.SystemClock;
import com.whl.quickjs.android.QuickJSLoader;
import com.whl.quickjs.wrapper.QuickJSContext;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.json.JSONObject;

/** Offline, opt-in, temporary emulator only. No application objects or network bindings in JS. */
public final class Offline extends Service {
    private static final class Modules extends QuickJSContext.DefaultModuleLoader {
        final Map<String, String> text = new HashMap<>();
        boolean denied;
        @Override public String moduleNormalizeName(String base, String name) { return name; }
        @Override public String getModuleStringCode(String name) {
            if (!text.containsKey(name)) denied = true;
            return text.get(name);
        }
    }

    private final Map<String, String> verified = new HashMap<>();
    private synchronized String read(String digest) throws Exception {
        if (verified.containsKey(digest)) return verified.get(digest);
        if (!digest.equals("graph") && !digest.matches("[0-9a-f]{64}")) throw new IOException();
        try (InputStream in = getAssets().open(digest)) {
            ByteArrayOutputStream buf = new ByteArrayOutputStream();
            int n;
            byte[] block = new byte[8192];
            while ((n = in.read(block)) > 0) {
                buf.write(block, 0, n);
                if (buf.size() > 2097152) throw new IOException();
            }
            byte[] bytes = buf.toByteArray();
            if (!digest.equals("graph")) {
                StringBuilder hex = new StringBuilder();
                for (byte b : MessageDigest.getInstance("SHA-256").digest(bytes))
                    hex.append(String.format(Locale.US, "%02x", b & 255));
                if (!digest.equals(hex.toString())) throw new IOException();
            }
            String src = new String(bytes, StandardCharsets.UTF_8);
            verified.put(digest, src);
            return src;
        }
    }

    private JSONObject check(String sid, JSONObject graph, boolean diagnostic) throws Exception {
        long start = SystemClock.elapsedRealtime();
        String digest = graph.getString("digest");
        JSONObject row = new JSONObject().put("id", sid).put("digest", digest)
                .put("api", Build.VERSION.SDK_INT).put("engine", "QuickJS Android 2.1.0");
        Modules modules = new Modules();
        modules.text.put("entry", read(digest));
        JSONObject imports = graph.getJSONObject("imports");
        for (Iterator<String> it = imports.keys(); it.hasNext();) {
            String name = it.next();
            modules.text.put(name, read(imports.getString(name)));
        }
        String ext = graph.getString("rule");
        long loaded = SystemClock.elapsedRealtime();
        row.put("assetMs", loaded - start);
        String phase = "LOAD";
        try (QuickJSContext ctx = QuickJSContext.create()) {
            ctx.setMemoryLimit(32 * 1024 * 1024);
            ctx.setModuleLoader(modules);
            // No browser, HTTP, storage, filesystem, Java or Android API.
            ctx.evaluate("globalThis.console={log(){},warn(){},error(){}}");
            if (diagnostic) {
                row.put("mode", "PARSER_DENIAL_DIAGNOSTIC");
                ctx.evaluate("globalThis.__x3Blocked=0; for (const k of ['pdfh','pdfa','pd'])"
                        + "Object.defineProperty(globalThis,k,{value:()=>{globalThis.__x3Blocked++;throw new Error('unavailable');}})");
            }
            ctx.evaluateModule("import site from 'entry'; globalThis.site=site;", "main.js");
            row.put("loaded", true).put("loadMs", SystemClock.elapsedRealtime() - loaded);
            phase = "INIT";
            ctx.setProperty(ctx.getGlobalObject(), "ruleText", ext.isEmpty() ? "" : read(ext));
            ctx.evaluate("globalThis.ok=false; Promise.resolve(site.init(ruleText)).then(()=>ok=true,()=>ok=false)");
            if (!Boolean.TRUE.equals(ctx.evaluate("ok"))) return row.put("status", diagnostic ? "DIAG_INIT_NOT_CONFIRMED" : "INIT_NOT_CONFIRMED");
            row.put("initReturned", true);
            phase = "HOME";
            ctx.evaluate("globalThis.count=-1; Promise.resolve(site.home(false)).then(x=>{"
                    + "const obj=typeof x==='string'?JSON.parse(x):x;"
                    + "count=Array.isArray(obj.class)?obj.class.filter(a=>a&&a.type_name&&a.type_id!=null).length:0;})");
            int count = ((Number)ctx.evaluate("count")).intValue();
            row.put("homeClasses", count);
            if (diagnostic) {
                row.put("deniedCalls", ctx.evaluate("__x3Blocked")).put("status", "DIAGNOSTIC_ONLY");
            } else row.put("status", count > 0 ? "OFFLINE_CLASSES" : count == 0 ? "HOME_EMPTY" : "HOME_NOT_CONFIRMED");
        } catch (Exception error) {
            row.put("status", (diagnostic ? "DIAG_" : "") + phase + "_ERROR").put("errorClass", error.getClass().getSimpleName());
            String msg = String.valueOf(error.getMessage());
            for (String k : new String[]{"out of memory", "stack overflow", "could not load", "could not find", "not defined", "not a function", "is undefined", "unsupported"})
                if (msg.toLowerCase(Locale.ROOT).contains(k)) row.put("errorReason", k);
            for (String k : new String[]{"ReferenceError", "SyntaxError", "TypeError", "RangeError", "InternalError"})
                if (msg.contains(k)) row.put("exception", k);
            for (String k : new String[]{"pd","pdfh","pdfa","req", "local", "pdfl", "log", "urljoin", "cheerio", "console", "window", "storage", "crypto", "atob", "btoa", "TextDecoder", "TextEncoder", "Error", "global", "document", "setTimeout", "navigator"})
                if (msg.contains("'" + k + "' is not defined")) row.put("missing", k);
        }
        return row.put("unlistedImport", modules.denied).put("elapsedMs", SystemClock.elapsedRealtime() - start);
    }

    @Override public IBinder onBind(Intent intent) { return null; }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String run = intent.getStringExtra("runId");
        if (run == null || !run.matches("[a-f0-9]{16}")) {
            stopSelf(startId);
            return START_NOT_STICKY;
        }
        boolean diagnostic = intent.getBooleanExtra("diagnostic", false);
        boolean reverse = intent.getBooleanExtra("reverse", false);
        new Thread(() -> {
            try (PrintWriter out = new PrintWriter(openFileOutput(run, MODE_PRIVATE))) {
                QuickJSLoader.init();
                JSONObject graph = new JSONObject(read("graph"));
                List<String> ids = new ArrayList<>();
                for (Iterator<String> it = graph.keys(); it.hasNext();) ids.add(it.next());
                if (reverse) Collections.reverse(ids);
                for (String id : ids) {
                    JSONObject entry = graph.getJSONObject(id);
                    if (diagnostic && entry.getString("rule").isEmpty()) continue;
                    out.println(check(id, entry, diagnostic).toString());
                    out.flush();
                }
            } catch (Exception error) {
                android.util.Log.e("OfflineCheck", error.getClass().getSimpleName());
            }
            stopSelf(startId);
        }).start();
        return START_NOT_STICKY;
    }
}
