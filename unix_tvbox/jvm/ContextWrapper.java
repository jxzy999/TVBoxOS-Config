package android.content;

import java.io.File;

public class ContextWrapper extends Context {
    private Context base;

    public ContextWrapper(Context base) { this.base = base; }
    public Context getBaseContext() { return base; }
    protected void attachBaseContext(Context context) {
        if (base != null) throw new IllegalStateException("Already attached");
        base = context;
    }

    @Override public Context getApplicationContext() {
        return base == null ? this : base.getApplicationContext();
    }
    @Override public SharedPreferences getSharedPreferences(String name, int mode) {
        return base == null ? super.getSharedPreferences(name, mode) : base.getSharedPreferences(name, mode);
    }
    @Override public File getCacheDir() {
        return base == null ? super.getCacheDir() : base.getCacheDir();
    }
    @Override public File getFilesDir() {
        return base == null ? super.getFilesDir() : base.getFilesDir();
    }
}
