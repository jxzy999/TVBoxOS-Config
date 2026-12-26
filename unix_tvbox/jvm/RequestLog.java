package com.github.catvod.crawler;

import java.io.IOException;
import java.net.*;
import java.util.*;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Private diagnostics inside the test namespace only. The guest never gets an
 * outbound connection. Record only the host on a request attempt, never the
 * URL, user info, headers, request body, DNS responses or exception messages.
 * This is not a packet capture. A request may fail before reaching this layer.
 */
public final class RequestLog extends ProxySelector {
    private static final Pattern DOMAIN = Pattern.compile(
            "(?:[a-z0-9](?:[a-z0-9-]{0,22}[a-z0-9])?\\.){1,6}[a-z]{2,16}");
    private static final Set<String> phases = Set.of("package", "entry", "init", "home", "recent",
            "category", "search", "detail", "resolve", "background");
    private static final Map<String, JSONObject> records = new LinkedHashMap<>();
    private static volatile Thread owner;
    private static String phase = "package";
    private final ProxySelector delegate;

    private RequestLog(ProxySelector original) { this.delegate = original; }
    public static void start() {
        owner = Thread.currentThread();
        ProxySelector.setDefault(new RequestLog(ProxySelector.getDefault()));
    }
    public static synchronized void stage(String name) {
        if (Thread.currentThread() == owner && phases.contains(name)) phase = name;
    }
    public static synchronized void attempt(String host, String via) {
        if (owner == null || host == null || host.length() > 150) return;
        host = host.toLowerCase(Locale.ROOT);
        if (!DOMAIN.matcher(host).matches() ||
                host.matches(".*\\.(?:local|invalid|home|lan|localhost|internal|private|onion)$")) return;
        if (!Set.of("http","https","dns","client","browser").contains(via)) return;
        String when = Thread.currentThread() == owner ? phase : "background";
        String key = when + "/" + via + "/" + host;
        if (!records.containsKey(key) && records.size() >= 48) return;
        JSONObject entry = records.computeIfAbsent(key, k -> new JSONObject());
        entry.put("stage", when).put("via", via).put("host", host).put("count", Math.min(999, entry.optInt("count")+1));
    }
    public static void browser(String url) {
        try { URI uri = URI.create(url);
            if (uri.getRawUserInfo() == null && ("https".equals(uri.getScheme()) || "http".equals(uri.getScheme())))
                attempt(uri.getHost(), "browser");
        } catch (IllegalArgumentException | NullPointerException ignored) {}
    }
    public static synchronized JSONArray entries() {
        return new JSONArray(new ArrayList<>(records.values()));
    }
    @Override public List<Proxy> select(URI uri) {
        if (uri != null && uri.getRawUserInfo() == null &&
                ("http".equals(uri.getScheme()) || "https".equals(uri.getScheme()))) {
            attempt(uri.getHost(), uri.getScheme());
        }
        return delegate != null ? delegate.select(uri) : Collections.singletonList(Proxy.NO_PROXY);
    }
    @Override public void connectFailed(URI uri, SocketAddress address, IOException error) {
        if (delegate != null) delegate.connectFailed(uri, address, error);
    }
}
