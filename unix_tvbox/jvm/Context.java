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
    private final android.content.pm.PackageManager packages =
            new android.content.pm.PackageManager("unix.tvbox.test");
    public android.content.pm.PackageManager getPackageManager() { return packages; }
    public int checkCallingOrSelfPermission(String permission) {
        return android.content.pm.PackageManager.PERMISSION_DENIED;
    }
    public int checkSelfPermission(String permission) { return checkCallingOrSelfPermission(permission); }
    public android.content.pm.ApplicationInfo getApplicationInfo() {
        try { return packages.getApplicationInfo(getPackageName(), 0); }
        catch (android.content.pm.PackageManager.NameNotFoundException e) { throw new IllegalStateException(); }
    }
    public ContentResolver getContentResolver() { return null; }
    public Object getSystemService(String name) { return null; }
    public Looper getMainLooper() { return Looper.getMainLooper(); }

    public synchronized SharedPreferences getSharedPreferences(String name, int mode) {
        return stores.computeIfAbsent(name, ignored -> new MemoryPreferences());
    }
}
