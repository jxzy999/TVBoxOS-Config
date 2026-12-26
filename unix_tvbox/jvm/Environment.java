package android.os;

import java.io.File;

/** The only writable scratch location is the sandbox's disposable tmpfs. */
public final class Environment {
    private Environment() {}
    public static final String MEDIA_UNMOUNTED = "unmounted";
    public static final String MEDIA_MOUNTED = "mounted";
    public static File getDataDirectory() { return new File("/tmp"); }
    public static File getExternalStorageDirectory() { return new File("/tmp"); }
    public static File getExternalStoragePublicDirectory(String type) { return new File("/tmp"); }
    public static String getExternalStorageState() { return MEDIA_UNMOUNTED; }
    public static String getExternalStorageState(File path) { return MEDIA_UNMOUNTED; }
}
