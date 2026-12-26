package android.content;

import android.os.Looper;
import java.io.File;
import java.util.HashMap;
import java.util.Map;

/** One isolated fixture context. No system services, user data or persistent storage. */
public class Context {
    public static final int MODE_PRIVATE = 0;
    public static final String WINDOW_SERVICE = "window";
    private final Map<String, SharedPreferences> stores = new HashMap<>();

    public Context getApplicationContext() { return this; }
    public String getPackageName() { return "unix.tvbox.test"; }
    public ClassLoader getClassLoader() { return getClass().getClassLoader(); }
    public File getCacheDir() { return new File("/tmp"); }
    public File getFilesDir() { return new File("/tmp"); }
    public File getExternalCacheDir() { return null; }
    public File getExternalFilesDir(String type) { return null; }
    public android.content.pm.PackageManager getPackageManager() { return null; }
    public ContentResolver getContentResolver() { return null; }
    public Object getSystemService(String name) { return null; }
    public Looper getMainLooper() { return Looper.getMainLooper(); }

    public synchronized SharedPreferences getSharedPreferences(String name, int mode) {
        return stores.computeIfAbsent(name, ignored -> new MemoryPreferences());
    }
}
