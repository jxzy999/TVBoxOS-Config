package android.os;

/** No message queue: every enqueue attempt explicitly returns false. */
public class Handler {
    public interface Callback { boolean handleMessage(Message message); }

    private final Looper looper;
    public Handler() { this(Looper.getMainLooper(), null); }
    public Handler(Callback callback) { this(Looper.getMainLooper(), callback); }
    public Handler(Looper looper) { this(looper, null); }
    public Handler(Looper looper, Callback callback) { this.looper = looper; }
    public final Looper getLooper() { return looper; }
    public void handleMessage(Message message) {}
    public final boolean post(Runnable action) { return false; }
    public final boolean postDelayed(Runnable action, long delay) { return false; }
    public final boolean sendMessage(Message msg) { return false; }
    public final boolean sendEmptyMessage(int what) { return false; }
    public final boolean sendEmptyMessageDelayed(int what, long delay) { return false; }
    public final void removeCallbacks(Runnable action) {}
    public final void removeMessages(int what) {}
    public final void removeCallbacksAndMessages(Object token) {}
}
