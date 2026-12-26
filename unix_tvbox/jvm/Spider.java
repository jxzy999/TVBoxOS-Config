package com.github.catvod.crawler;
import android.content.Context;
import java.util.*;
import org.json.JSONObject;

// Signature-compatible subset of the X3 spider contract, no client sessions.
public class Spider {
    public static JSONObject empty=new JSONObject();
    public String siteKey;
    protected static Context mContext;
    public void init(Context c){mContext=c;}
    public void init(Context c,String ext){init(c);}
    public void initApi(SpiderApi api){}
    public String homeContent(boolean filter){return "";}
    public String homeVideoContent(){return "";}
    public String categoryContent(String id,String pg,boolean filter,HashMap<String,String> args){return "";}
    public String searchContent(String wd,boolean quick){return "";}
    public String searchContent(String wd,boolean quick,String pg){return searchContent(wd,quick);}
    public String detailContent(List<String> ids){return "";}
    public String playerContent(String flag,String id,List<String> flags){return "";}
    public boolean isVideoFormat(String url){return false;}
    public boolean manualVideoCheck(){return false;}
    public static okhttp3.Dns safeDns() {
        return host -> {
            RequestLog.attempt(host, "dns");
            throw new java.net.UnknownHostException("Offline guest");
        };
    }
    public static okhttp3.OkHttpClient client() {
        return new okhttp3.OkHttpClient.Builder().dns(safeDns()).addInterceptor(chain -> {
            okhttp3.HttpUrl url = chain.request().url();
            if (url.username().isEmpty() && url.password().isEmpty()) RequestLog.attempt(url.host(), "client");
            throw new java.net.UnknownHostException("Offline guest");
        }).build();
    }
    public String liveContent(String url){return "";}
    public void cancelByTag(){}
    public Object[] proxyLocal(Map<String, String> params){return null;}
    public Object[] proxy(Map<String, String> params){return proxyLocal(params);}
    public String action(String name){return "";}
    public void destroy(){}
}
