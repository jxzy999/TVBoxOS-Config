package android.os;

import java.util.HashMap;
import java.util.Map;

/** In-memory values only, no parcel or class loading support. */
public final class Bundle {
    private final Map<String, Object> values = new HashMap<>();

    public void putString(String key, String value) { values.put(key, value); }
    public String getString(String key) { return (String) values.get(key); }
    public void putInt(String key, int value) { values.put(key, value); }
    public int getInt(String key) { return (Integer) values.getOrDefault(key, 0); }
    public boolean containsKey(String key) { return values.containsKey(key); }
    public boolean isEmpty() { return values.isEmpty(); }
}
