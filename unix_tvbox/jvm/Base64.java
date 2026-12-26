package android.util;
public final class Base64 {
    public static byte[] decode(String s,int flags){
        return ((flags&8)==0 ? java.util.Base64.getMimeDecoder() : java.util.Base64.getUrlDecoder()).decode(s);
    }
    public static byte[] decode(byte[] data,int flags){return decode(new String(data,java.nio.charset.StandardCharsets.US_ASCII),flags);}
    public static String encodeToString(byte[] data,int flags){
        java.util.Base64.Encoder e=(flags&8)==0 ? java.util.Base64.getEncoder() : java.util.Base64.getUrlEncoder();
        return ((flags&1)==0 ? e:e.withoutPadding()).encodeToString(data);
    }
    public static byte[] encode(byte[] data,int flags){return encodeToString(data,flags).getBytes(java.nio.charset.StandardCharsets.US_ASCII);}
}
