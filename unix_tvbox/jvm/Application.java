package android.app;

import android.content.Context;
import android.content.ContextWrapper;
import android.os.Bundle;

public class Application extends ContextWrapper {
    public Application() { super(new Context()); }
    @Override public Context getApplicationContext() { return this; }
    public void onCreate() {}

    // In a headless process there are no Activity lifecycle events to dispatch.
    public void registerActivityLifecycleCallbacks(ActivityLifecycleCallbacks listener) {}
    public void unregisterActivityLifecycleCallbacks(ActivityLifecycleCallbacks listener) {}

    public interface ActivityLifecycleCallbacks {
        void onActivityCreated(Activity activity, Bundle state);
        void onActivityStarted(Activity activity);
        void onActivityResumed(Activity activity);
        void onActivityPaused(Activity activity);
        void onActivityStopped(Activity activity);
        void onActivitySaveInstanceState(Activity activity, Bundle state);
        void onActivityDestroyed(Activity activity);
    }
}
