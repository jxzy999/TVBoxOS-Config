package android.content.pm;

/** Metadata about the Linux fixture itself, never an installed Android app. */
public final class ApplicationInfo {
    public final String packageName;
    public final int targetSdkVersion = 23;
    ApplicationInfo(String name) { this.packageName = name; }
}
