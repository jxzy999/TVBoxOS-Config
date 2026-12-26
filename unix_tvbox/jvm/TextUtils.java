package android.text;
public final class TextUtils {
    public static boolean isEmpty(CharSequence s){return s==null || s.length()==0;}
    public static boolean equals(CharSequence a,CharSequence b){return java.util.Objects.equals(a,b);}
    public static String join(CharSequence sep, Iterable<?> xs){
        java.util.StringJoiner result=new java.util.StringJoiner(sep);
        for(Object x:xs) result.add(String.valueOf(x));
        return result.toString();
    }
}
