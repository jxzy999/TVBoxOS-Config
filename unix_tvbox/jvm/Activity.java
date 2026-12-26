package android.app;

import android.content.ComponentName;
import android.content.ContextWrapper;
import android.view.WindowManager;

/** Type support only. The host creates no activities, windows or UI thread. */
public class Activity extends ContextWrapper {
    public Activity() { super(null); }
    public Application getApplication() { return null; }
    public WindowManager getWindowManager() { return null; }
    public ComponentName getComponentName() { return new ComponentName(this, getClass()); }
}
