import com.github.catvod.crawler.*;
import org.json.*;
import java.io.*;
import java.util.*;
import java.util.function.Supplier;

public final class Probe {
    static final JSONObject result=new JSONObject();

    static String keyword;

    // No exception messages or untrusted class names leave the namespace.
    static String component(Throwable e) {
        // Keep only standard API names for compatibility work. No guest messages.
        Throwable t=e;
        for (int j=0; t!=null && j<8; t=t.getCause(),j++) {
            String msg=String.valueOf(t.getMessage()).replace('/', '.');
            if ((t instanceof NoSuchMethodError || t instanceof NoClassDefFoundError ||
                 t instanceof ClassNotFoundException || t instanceof NoSuchFieldError)
                && msg.length()<=512) {
                java.util.regex.Matcher m=java.util.regex.Pattern.compile(
                  "(?:android[.]|dalvik[.]system[.]|org[.]jsoup[.]|okhttp3[.])[A-Za-z0-9_.$]{1,112}").matcher(msg);
                if (m.find() && !result.has("missingApi")) result.put("missingApi",m.group());
            }
            if (t.getCause()==t) break;
        }
        for (int i=0; i<8 && e!=null; i++, e=e.getCause()) {
            if (e instanceof RuntimeException && "Stub!".equals(e.getMessage())) return "SDK_DECLARATION_ONLY";
            if (e instanceof UnsatisfiedLinkError) return "NATIVE_LINK";
            if (e instanceof VerifyError) return "BYTECODE";
            if (e instanceof java.net.UnknownHostException || e instanceof java.net.ConnectException) return "OFFLINE";
            if (e instanceof ClassNotFoundException || e instanceof NoClassDefFoundError ||
                e instanceof NoSuchMethodError || e instanceof NoSuchFieldError) {
                String name=String.valueOf(e.getMessage()).replace('/', '.');
                if (name.contains("dalvik.system.")) return "DALVIK";
                if (name.contains("android.webkit.")) return "WEBVIEW";
                if (name.contains("android.")) return "ANDROID_API";
                if (name.contains("com.github.catvod.spider.")) return "PROVIDER_CLASS";
                if (name.contains("org.jsoup.")) return "HTML_API";
                if (name.contains("okhttp3.")) return "HTTP_API";
                return "OTHER_DEPENDENCY";
            }
        }
        return "UNRESOLVED";
    }

    static String error(Throwable e) {
        for(int i=0;i<5 && e.getCause()!=null;i++) e=e.getCause();
        return e.getClass().getSimpleName();
    }

    static JSONObject stage(String name,Supplier<String> op) {
        RequestLog.stage(name);
        long t=System.nanoTime();
        JSONObject m=new JSONObject();
        result.put(name,m);
        try {
            String text=op.get();
            if(text==null || text.trim().isEmpty()){m.put("status","EMPTY");return null;}
            if(text.length()>2*1024*1024) {m.put("status","TOO_LARGE");return null;}
            JSONObject doc=new JSONObject(text);
            JSONArray types=doc.optJSONArray("class"), list=doc.optJSONArray("list");
            int groups=0, matched=0, episodes=0;
            if(types!=null) for(int i=0;i<types.length();i++){
                JSONObject v=types.optJSONObject(i);
                if(v!=null && !v.optString("type_id").isBlank() && !v.optString("type_name").isBlank()) groups++;
            }
            int count=0;
            if(list!=null) for(int i=0;i<list.length();i++){
                JSONObject v=list.optJSONObject(i);
                if(v==null)continue;
                if(!v.optString("vod_id").isBlank() && !v.optString("vod_name").isBlank())count++;
                if(v.optString("vod_name").contains(keyword))matched++;
                if("detail".equals(name)){
                    String line=v.optString("vod_play_url");
                    if(!line.isBlank()) for(String part:line.split("[$]{3}|#",4096)) {
                        if(!part.substring(part.indexOf('$')+1).isBlank())episodes++;
                    }
                }
            }
            m.put("count",count).put("groups",groups);
            if(name.equals("search"))m.put("matched",matched);
            if(name.equals("detail"))m.put("episodes",episodes);
            if (name.equals("resolve")) {
                String url = doc.optString("url").trim().toLowerCase(Locale.ROOT);
                m.put("status", url.isBlank() ? "EMPTY" : "CANDIDATE");
                if (url.startsWith("proxy://") ||
                    url.matches("https?://(?:localhost|127[.]0[.]0[.]1)(?::[0-9]+)?/proxy(?:[/?].*|$)"))
                    m.put("proxy", 1);
                else if(doc.optInt("parse",0)>0 || doc.optInt("jx",0)>0)m.put("browser",1);
                else if(url.startsWith("https://") || url.startsWith("http://"))m.put("direct",1);
            }
            else m.put("status",count>0?"ROWS":groups>0?"CATEGORIES_ONLY":"EMPTY");
            return doc;
        } catch(Throwable e){m.put("status",error(e)).put("component",component(e)); return null;}
        finally {m.put("ms",(System.nanoTime()-t)/1000000);}
    }

    static String first(JSONObject doc,String array,String field) {
        JSONArray rows=doc==null ? null:doc.optJSONArray(array);
        if(rows==null)return "";
        for(int i=0;i<Math.min(256,rows.length());i++){
            JSONObject v=rows.optJSONObject(i);
            if(v==null)continue;
            String t=v.optString(field,"");
            if(!t.isBlank() && !t.equals("null") && t.length()<=1024*1024)return t;
        }
        return "";
    }

    static void run(JSONObject input) throws Exception {
        keyword=input.getString("keyword");
        if (input.optBoolean("observe")) RequestLog.start();
        android.app.Application app=new android.app.Application();
        try {
            Class.forName("com.github.catvod.spider.Init").getMethod("init",android.content.Context.class).invoke(null,app);
            result.put("package","OK");
        } catch(Throwable t){result.put("package",error(t)).put("packageComponent",component(t));}
        RequestLog.stage("entry");
        Spider s=(Spider)Class.forName("com.github.catvod.spider."+input.getString("api")).getDeclaredConstructor().newInstance();
        result.put("entry","OK");
        RequestLog.stage("init");
        s.siteKey=input.optString("key");
        s.initApi(new SpiderApi());
        s.init(app,input.optString("ext"));
        result.put("init","OK");
        try {
            JSONObject h=stage("home",()->s.homeContent(true));
            JSONObject recent=stage("recent",s::homeVideoContent);
            JSONObject search=input.optBoolean("searchable")?stage("search",()->s.searchContent(input.getString("keyword"),false)):null;
            if(!input.optBoolean("searchable"))result.put("search",new JSONObject().put("status","DISABLED"));
            String cat=first(h,"class","type_id");
            JSONObject page=cat.isBlank()?null:stage("category",()->s.categoryContent(cat,"1",false,new HashMap<>()));
            for(JSONObject d:new JSONObject[]{page,search,recent,h}){
                String id=first(d,"list","vod_id");
                if(id.isBlank())continue;
                JSONObject detail=stage("detail",()->s.detailContent(List.of(id)));
                String episode=first(detail,"list","vod_play_url");
                if(!episode.isBlank()){
                    String flag=first(detail,"list","vod_play_from").split("[$]{3}",-1)[0];
                    String token=episode.split("[$]{3}|#",-1)[0];
                    String value=token.substring(token.indexOf('$')+1);
                    if(!value.isBlank() && value.length()<=4096)stage("resolve",()->s.playerContent(flag,value,List.of()));
                }
                break;
            }
        } finally {s.destroy();}
    }

    public static void main(String[] args){
        PrintStream out=System.out;
        System.setOut(new PrintStream(OutputStream.nullOutputStream()));
        System.setErr(new PrintStream(OutputStream.nullOutputStream()));
        try {run(new JSONObject(new String(System.in.readAllBytes(),java.nio.charset.StandardCharsets.UTF_8)));}
        catch(Throwable e){result.put("error",error(e)).put("component",component(e));}
        JSONArray attempts=RequestLog.entries();
        if (attempts.length()>0) result.put("attempts", attempts);
        out.println(result);
        out.flush();
        System.exit(0);
    }
}
