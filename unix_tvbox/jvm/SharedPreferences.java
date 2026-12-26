package android.content;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

public interface SharedPreferences {
    Map<String, ?> getAll();
    boolean contains(String key);
    String getString(String key, String fallback);
    Set<String> getStringSet(String key, Set<String> fallback);
    int getInt(String key, int fallback);
    long getLong(String key, long fallback);
    float getFloat(String key, float fallback);
    boolean getBoolean(String key, boolean fallback);
    Editor edit();
    void registerOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener listener);
    void unregisterOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener listener);

    interface OnSharedPreferenceChangeListener {
        void onSharedPreferenceChanged(SharedPreferences store, String key);
    }

    interface Editor {
        Editor putString(String key, String value);
        Editor putStringSet(String key, Set<String> value);
        Editor putInt(String key, int value);
        Editor putLong(String key, long value);
        Editor putFloat(String key, float value);
        Editor putBoolean(String key, boolean value);
        Editor remove(String key);
        Editor clear();
        boolean commit();
        void apply();
    }
}

/** A new, empty map for every store and application instance. No backing file. */
final class MemoryPreferences implements SharedPreferences {
    private final Map<String, Object> values = new HashMap<>();
    private final Set<OnSharedPreferenceChangeListener> listeners = new HashSet<>();

    public synchronized Map<String, ?> getAll() { return new HashMap<>(values); }
    public synchronized boolean contains(String key) { return values.containsKey(key); }
    public synchronized String getString(String key, String fallback) {
        return (String) values.getOrDefault(key, fallback);
    }
    @SuppressWarnings("unchecked")
    public synchronized Set<String> getStringSet(String key, Set<String> fallback) {
        return (Set<String>) values.getOrDefault(key, fallback);
    }
    public synchronized int getInt(String key, int fallback) {
        return (Integer) values.getOrDefault(key, fallback);
    }
    public synchronized long getLong(String key, long fallback) {
        return (Long) values.getOrDefault(key, fallback);
    }
    public synchronized float getFloat(String key, float fallback) {
        return (Float) values.getOrDefault(key, fallback);
    }
    public synchronized boolean getBoolean(String key, boolean fallback) {
        return (Boolean) values.getOrDefault(key, fallback);
    }
    public synchronized void registerOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener fn) {
        listeners.add(fn);
    }
    public synchronized void unregisterOnSharedPreferenceChangeListener(OnSharedPreferenceChangeListener fn) {
        listeners.remove(fn);
    }
    public Editor edit() { return new Changes(); }

    private final class Changes implements Editor {
        private final Map<String, Object> pending = new HashMap<>();
        private boolean clear;
        private Editor set(String key, Object value) { pending.put(key, value); return this; }
        public Editor putString(String key, String value) { return set(key, value); }
        public Editor putStringSet(String key, Set<String> value) {
            return set(key, value == null ? null : Set.copyOf(value));
        }
        public Editor putInt(String key, int value) { return set(key, value); }
        public Editor putLong(String key, long value) { return set(key, value); }
        public Editor putFloat(String key, float value) { return set(key, value); }
        public Editor putBoolean(String key, boolean value) { return set(key, value); }
        public Editor remove(String key) { return set(key, null); }
        public Editor clear() { clear = true; return this; }
        public void apply() { commit(); }
        public boolean commit() {
            Set<String> changed = new HashSet<>();
            Set<OnSharedPreferenceChangeListener> observers;
            synchronized (MemoryPreferences.this) {
                if (clear) {
                    changed.addAll(values.keySet());
                    values.clear();
                    clear = false;
                }
                pending.forEach((key, value) -> {
                    if (value == null) values.remove(key);
                    else values.put(key, value);
                    changed.add(key);
                });
                pending.clear();
                observers = new HashSet<>(listeners);
            }
            for (var observer : observers)
                for (String key : changed) observer.onSharedPreferenceChanged(MemoryPreferences.this, key);
            return true;
        }
    }
}
