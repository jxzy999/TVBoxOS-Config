package android.content.pm;

/** Report the Linux fixture only. No permissions granted or trust decisions simulated. */
public class PackageManager {
    public static final int PERMISSION_DENIED = -1;
    public static final int PERMISSION_GRANTED = 0;
    public static class NameNotFoundException extends Exception {}
    private final String fixture;

    public PackageManager(String name) { fixture = name; }
    public ApplicationInfo getApplicationInfo(String name, int flags) throws NameNotFoundException {
        if (!fixture.equals(name)) throw new NameNotFoundException();
        return new ApplicationInfo(fixture);
    }
    public PackageInfo getPackageInfo(String name, int flags) throws NameNotFoundException {
        if (!fixture.equals(name)) throw new NameNotFoundException();
        // A signing certificate is not available. Do not simulate a trusted host.
        if ((flags & (0x40 | 0x08000000)) != 0) throw new UnsupportedOperationException();
        return new PackageInfo(fixture);
    }
    public CharSequence getApplicationLabel(ApplicationInfo info) { return "Linux fixture"; }
}
