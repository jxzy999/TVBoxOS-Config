package android.content;

import java.util.Objects;

/** Value type only, no component lookup or launching. */
public final class ComponentName {
    private final String packageName;
    private final String className;

    public ComponentName(String pkg, String cls) {
        packageName = Objects.requireNonNull(pkg);
        className = Objects.requireNonNull(cls);
    }
    public ComponentName(Context context, Class<?> cls) { this(context, cls.getName()); }
    public ComponentName(Context context, String cls) { this(context.getPackageName(), cls); }
    public String getPackageName() { return packageName; }
    public String getClassName() { return className; }
    public String flattenToString() { return packageName + "/" + className; }
    @Override public int hashCode() { return Objects.hash(packageName, className); }
    @Override public boolean equals(Object obj) {
        return obj instanceof ComponentName other && packageName.equals(other.packageName)
                && className.equals(other.className);
    }
}
