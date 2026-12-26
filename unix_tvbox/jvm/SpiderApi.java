package com.github.catvod.crawler;
public class SpiderApi {
    // Format-only placeholder. Nothing listens here and no networking is allowed.
    public String getAddress(boolean local){return "http://127.0.0.1:9978/";}
    public String getPort(){return "9978";}
    public void log(String s){}
    public String webParse(String url,String flag){throw new UnsupportedOperationException();}
    public int getScreenOrientation(){return 0;}
}
