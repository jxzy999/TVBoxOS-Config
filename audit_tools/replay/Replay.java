package org.x3.playlists;

import android.app.Activity;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;

import com.github.tvbox.osc.util.live.TxtSubscribe;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.math.BigInteger;
import java.security.MessageDigest;
import java.util.Locale;

/** No permissions. Parse local metadata only. Never open a channel. */
public final class Replay extends Activity {
    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        new Thread(() -> {
            try {
                String run = getIntent().getStringExtra("run");
                if (run == null || !run.matches("[0-9a-f]{16}")) return;
                for (String name : getAssets().list("")) {
                    if (name.matches("L[0-9]{2}-L[0-9]{3}\\.body")) parse(run, name);
                }
                Log.i("X3Replay", run + " done");
            } catch (Exception e) {
                Log.e("X3Replay", e.getClass().getSimpleName());
            }
            runOnUiThread(this::finish);
        }).start();
    }

    private void parse(String run, String name) {
        JsonObject result = new JsonObject();
        result.addProperty("id", name.substring(0, name.indexOf('.')));
        long start = SystemClock.elapsedRealtime();
        try (InputStream in = getAssets().open(name)) {
            ByteArrayOutputStream bytes = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            for (int n; (n = in.read(buffer)) != -1;) bytes.write(buffer, 0, n);
            byte[] raw = bytes.toByteArray();
            byte[] hash = MessageDigest.getInstance("SHA-256").digest(raw);
            result.addProperty("sha256", String.format(Locale.ROOT, "%064x", new BigInteger(1, hash)));
            JsonArray groups = TxtSubscribe.parseToJsonArray(new String(raw, "UTF-8"));
            int channels = 0, urls = 0;
            for (JsonElement group : groups) {
                for (JsonElement item : group.getAsJsonObject().getAsJsonArray("channels")) {
                    JsonArray sources = item.getAsJsonObject().getAsJsonArray("urls");
                    if (sources != null && sources.size() > 0) {
                        channels++;
                        urls += sources.size();
                    }
                }
            }
            result.addProperty("groups", groups.size());
            result.addProperty("channels", channels);
            result.addProperty("urls", urls);
            result.addProperty("status", channels > 0 ? "PARSED" : "EMPTY");
        } catch (Exception e) {
            result.addProperty("status", "ERROR");
            result.addProperty("reason", e.getClass().getSimpleName());
        }
        result.addProperty("elapsedMs", SystemClock.elapsedRealtime() - start);
        Log.i("X3Replay", run + " " + result);
    }
}
