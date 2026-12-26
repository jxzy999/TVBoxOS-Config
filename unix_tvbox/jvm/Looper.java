package android.os;

/** Thread identity only. No dispatcher runs on the host. */
public final class Looper {
    private static final Looper MAIN = new Looper();
    private final Thread owner = Thread.currentThread();
    private Looper() {}
    public static Looper getMainLooper() { return MAIN; }
    public static Looper myLooper() { return Thread.currentThread() == MAIN.owner ? MAIN : null; }
    public Thread getThread() { return owner; }
}
