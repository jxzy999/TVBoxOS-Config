import com.github.catvod.crawler.*;
import org.json.*;
import java.io.*;
import java.util.*;
import java.util.function.Supplier;

public final class Probe {
    static final JSONObject result=new JSONObject();

    static String error(Throwable e) {
        for(int i=0;i<5 && e.getCause()!=null;i++) e=e.getCause();
        return e.getClass().getSimpleName();
    }

    static JSONObject stage(String name,Supplier<String> op) {
        long t=System.nanoTime();
        JSONObject m=new JSONObject();
        result.put(name,m);
        try {
            String text=op.get();
            if(text==null || text.trim().isEmpty()){m.put("status","EMPTY");return null;}
            JSONObject doc=new JSONObject(text);
            JSONArray types=doc.optJSONArray("class"), list=doc.optJSONArray("list");
            int groups=types==null?0:types.length();
            int count=0;
            if(list!=null) for(int i=0;i<list.length();i++){
                JSONObject v=list.optJSONObject(i);
                if(v!=null && !v.optString("vod_id").isBlank() && !v.optString("vod_name").isBlank())count++;
            }
            m.put("count",count).put("groups",groups);
            if (name.equals("resolve")) {
                String url = doc.optString("url").trim().toLowerCase(Locale.ROOT);
                m.put("status", url.isBlank() ? "EMPTY" : "CANDIDATE");
                if (url.startsWith("proxy://") ||
                    url.matches("https?://(?:localhost|127[.]0[.]0[.]1)(?::[0-9]+)?/proxy(?:[/?].*|$)"))
                    m.put("proxy", 1);
            }
            else m.put("status",count>0?"ROWS":groups>0?"CATEGORIES_ONLY":"EMPTY");
            return doc;
        } catch(Throwable e){m.put("status",error(e)); return null;}
        finally {m.put("ms",(System.nanoTime()-t)/1000000);}
    }

    static String first(JSONObject doc,String array,String field) {
        JSONArray rows=doc==null ? null:doc.optJSONArray(array);
        JSONObject v=rows==null ? null:rows.optJSONObject(0);
        return v==null?"":v.optString(field,"");
    }

    static void run(JSONObject input) throws Exception {
        android.app.Application app=new android.app.Application();
        try {
            Class.forName("com.github.catvod.spider.Init").getMethod("init",android.content.Context.class).invoke(null,app);
            result.put("package","OK");
        } catch(Throwable t){result.put("package",error(t));}
        Spider s=(Spider)Class.forName("com.github.catvod.spider."+input.getString("api")).getDeclaredConstructor().newInstance();
        result.put("entry","OK");
        s.siteKey=input.optString("key");
        s.initApi(new SpiderApi());
        s.init(app,input.optString("ext"));
        result.put("init","OK");
        try {
            JSONObject h=stage("home",()->s.homeContent(true));
            JSONObject recent=stage("recent",s::homeVideoContent);
            JSONObject search=input.optBoolean("searchable")?stage("search",()->s.searchContent(input.getString("keyword"),false)):null;
            String cat=first(h,"class","type_id");
            JSONObject page=cat.isBlank()?null:stage("category",()->s.categoryContent(cat,"1",true,new HashMap<>()));
            for(JSONObject d:new JSONObject[]{page,search,recent,h}){
                String id=first(d,"list","vod_id");
                if(id.isBlank())continue;
                JSONObject detail=stage("detail",()->s.detailContent(List.of(id)));
                String episode=first(detail,"list","vod_play_url");
                if(!episode.isBlank()){
                    String flag=first(detail,"list","vod_play_from").split("[$]{3}",-1)[0];
                    String token=episode.split("[$]{3}|#",-1)[0];
                    String value=token.substring(token.indexOf('$')+1);
                    if(!value.isBlank())stage("resolve",()->s.playerContent(flag,value,List.of()));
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
        catch(Throwable e){result.put("error",error(e));}
        out.println(result);
        out.flush();
        System.exit(0);
    }
}
