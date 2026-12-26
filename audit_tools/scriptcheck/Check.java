package org.x3.scriptcheck;

import android.app.Activity;
import android.os.Bundle;
import android.os.Build;
import com.whl.quickjs.android.QuickJSLoader;
import com.whl.quickjs.wrapper.QuickJSContext;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;
import org.json.JSONObject;

/** Offline compilation only. No evaluation or network-backed module resolution. */
public class Check extends Activity {
    private static class DenyImports extends QuickJSContext.BytecodeModuleLoader {
        boolean requested;
        @Override public byte[] getModuleBytecode(String name) {
            requested = true;
            return null;
        }
        @Override public String moduleNormalizeName(String base, String name) {
            requested = true;
            return "unavailable.js";
        }
    }

    private byte[] read(String asset) throws Exception {
        try (InputStream in = getAssets().open(asset)) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) != -1) out.write(buf, 0, n);
            return out.toByteArray();
        }
    }

    private JSONObject check(String id, String digest) throws Exception {
        byte[] raw = read(digest);
        StringBuilder hex = new StringBuilder();
        for (byte b : MessageDigest.getInstance("SHA-256").digest(raw))
            hex.append(String.format(Locale.US, "%02x", b & 255));
        if (!hex.toString().equals(digest)) throw new IOException("Asset mismatch");
        JSONObject record = new JSONObject().put("id", id).put("digest", digest)
            .put("api", Build.VERSION.SDK_INT).put("engine", "QuickJS Android 2.1.0");
        String src = new String(raw, StandardCharsets.UTF_8);
        if (!java.util.Arrays.equals(raw, src.getBytes(StandardCharsets.UTF_8)))
            return record.put("status", "INVALID_UTF8");
        DenyImports loader = new DenyImports();
        try (QuickJSContext ctx = QuickJSContext.create()) {
            ctx.setMemoryLimit(32 * 1024 * 1024);
            ctx.setModuleLoader(loader);
            byte[] compiled = ctx.compileModule(src, id + ".js");
            boolean ok = compiled != null && compiled.length > 0;
            record.put("status", loader.requested ? "IMPORT_UNRESOLVED" :
                ok ? "MODULE_COMPILED" : "NO_BYTECODE");
        } catch (Exception e) {
            String msg = String.valueOf(e.getMessage()).toLowerCase(Locale.ROOT);
            record.put("status", loader.requested ? "IMPORT_UNRESOLVED" :
                msg.contains("syntaxerror") ? "SYNTAX_ERROR" : "COMPILER_ERROR");
            record.put("exception", e.getClass().getSimpleName());
        }
        return record.put("importRequested", loader.requested);
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        new Thread(() -> {
            try (PrintWriter out = new PrintWriter(openFileOutput("results", MODE_PRIVATE))) {
                QuickJSLoader.init();
                for (String line : new String(read("items"), StandardCharsets.UTF_8).split("\n")) {
                    String[] row = line.split(" ");
                    out.println(check(row[0], row[1]).toString());
                    out.flush();
                }
            } catch (Exception e) {
                android.util.Log.e("ScriptCheck", e.getClass().getSimpleName());
            }
            runOnUiThread(this::finish);
        }).start();
    }
}
