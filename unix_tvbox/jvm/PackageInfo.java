package android.content.pm;

/** No Android package file, certificates or signing data exist here. */
public final class PackageInfo {
    public final String packageName;
    public final int versionCode = 1;
    public final String versionName = "1.0";
    public final ApplicationInfo applicationInfo;
    PackageInfo(String name) {
        this.packageName = name;
        this.applicationInfo = new ApplicationInfo(name);
    }
}
