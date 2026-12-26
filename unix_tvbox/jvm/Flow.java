import org.json.*;
import org.objectweb.asm.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.jar.*;

/**
 * Analyse the public Spider contract without loading any provider classes.
 * Output is limited to operation names, call categories and counters.
 * A static call can be conditional and is never itself a successful test.
 */
public final class Flow {
    static final String ENTRY = "com/github/catvod/spider/";
    static final String ROOT = "com/github/catvod/crawler/Spider";
    static final List<String> API = List.of("init","homeContent","homeVideoContent",
        "categoryContent","searchContent","detailContent","playerContent","proxyLocal");
    record Key(String owner,String name,String desc) {}
    record Work(Key key,int depth) {}
    static final Map<Key, Method> methods = new HashMap<>();
    static final Map<String, String> parents = new HashMap<>();
    static final Map<String, List<Key>> api = new HashMap<>();

    static class Method extends MethodVisitor {
        final Set<String> evidence = new TreeSet<>();
        final Set<Key> calls = new LinkedHashSet<>();
        int instructions;
        Method(int access) {
            super(Opcodes.ASM9);
            if ((access & Opcodes.ACC_NATIVE)!=0) evidence.add("NATIVE");
            if ((access & Opcodes.ACC_ABSTRACT)!=0) evidence.add("ABSTRACT");
        }

        void reference(String owner,String name) {
            if(owner.startsWith("android/webkit/") || name.equals("webParse")) evidence.add("BROWSER");
            if(owner.startsWith("dalvik/system/")) evidence.add("DEX_HOST");
            if(owner.equals("java/lang/System") || owner.equals("java/lang/Runtime")) {
                if(name.equals("loadLibrary") || name.equals("load")) evidence.add("NATIVE_LOAD");
            }
            if(owner.startsWith("java/lang/reflect/") || name.equals("loadClass") ||
               (owner.equals("java/lang/Class") && name.equals("forName"))) evidence.add("DYNAMIC");
            if(owner.equals(ROOT) && API.contains(name)) evidence.add("SPIDER_CALL");
            if(owner.startsWith("android/content/SharedPreferences") || name.equals("getSharedPreferences"))
                evidence.add("PREFERENCES");
            if(owner.startsWith("android/app/") || owner.startsWith("android/os/") ||
               owner.startsWith("android/content/")) evidence.add("ANDROID");
            if(owner.startsWith("org/jsoup/")) evidence.add("HTML");
            if(owner.startsWith("org/json/") || owner.startsWith("com/google/gson/") ||
                owner.startsWith("com/alibaba/fastjson/")) evidence.add("JSON");
            if(owner.startsWith("java/util/regex/")) evidence.add("REGEX");
            if(owner.startsWith("okhttp3/") || owner.startsWith("java/net/HttpURLConnection")
                || owner.startsWith("javax/net/ssl/HttpsURLConnection") || owner.endsWith("/OkHttpUtil")
                || (owner.equals("java/net/URL") && name.startsWith("open"))) evidence.add("HTTP");
            if(owner.startsWith("android/database/") || owner.startsWith("java/sql/")) evidence.add("DB");
            if(owner.startsWith("javax/xml/") || owner.startsWith("org/xml/") ||
                owner.startsWith("org/xmlpull/")) evidence.add("XML");
            if(owner.startsWith("android/view/") || owner.startsWith("android/widget/")) evidence.add("ANDROID_UI");
            if(owner.equals("javax/script/ScriptEngine") || owner.contains("/quickjs/") ||
                owner.contains("/mozilla/javascript/")) evidence.add("JS");
        }
        @Override public void visitMethodInsn(int opcode,String owner,String name,String desc,boolean itf) {
            instructions++;
            reference(owner,name);
            calls.add(new Key(owner,name,desc));
        }
        @Override public void visitFieldInsn(int op,String owner,String name,String desc) {
            instructions++;
            reference(owner,name);
            if (op==Opcodes.GETSTATIC || op==Opcodes.PUTSTATIC)
                calls.add(new Key(owner,"<clinit>","()V"));
        }
        @Override public void visitInsn(int opcode) {instructions++;}
        @Override public void visitVarInsn(int opcode,int variable) {instructions++;}
        @Override public void visitLdcInsn(Object value) {
            instructions++;
            if(!(value instanceof String s) || s.length()>1024) return;
            if(s.startsWith("https://") || s.startsWith("http://")) evidence.add("HTTP_LITERAL");
            if(s.startsWith("proxy://") || s.startsWith("http://127.0.0.1:9978/proxy")) evidence.add("PROXY_LITERAL");
            switch(s) {
                case "vod_play_url","vod_play_from": evidence.add("EPISODES");break;
                case "vod_id","vod_name","vod_pic": evidence.add("ITEMS");break;
                case "type_id","type_name","filters": evidence.add("MENU");break;
                case "parse","jx","playUrl": evidence.add("PLAY_MODE");break;
                case "cookie","Cookie","Authorization","token","access_token": evidence.add("ACCOUNT_FIELD");break;
            }
        }
    }

    static class Scanner extends ClassVisitor {
        String owner;
        Scanner(){super(Opcodes.ASM9);}
        @Override public void visit(int ver,int access,String name,String sig,String parent,String[] interfaces){
            owner=name;
            parents.put(name,parent);
        }
        @Override public MethodVisitor visitMethod(int access,String name,String desc,String sig,String[] exc){
            Key key=new Key(owner,name,desc);
            Method impl=new Method(access);
            methods.put(key,impl);
            if(API.contains(name)||name.equals("<init>")||name.equals("<clinit>"))
                Flow.api.computeIfAbsent(owner,unused->new ArrayList<>()).add(key);
            return impl;
        }
    }

    static void scan()throws IOException{
        try(JarInputStream in=new JarInputStream(new FileInputStream("/source.jar"))){
            long total=0;
            for(JarEntry it;(it=in.getNextJarEntry())!=null;){
                if(!it.getName().endsWith(".class")) continue;
                byte[] data=in.readNBytes(4*1024*1024);
                total+=data.length;
                if(total>90L*1024*1024 || data.length==4*1024*1024) throw new IOException("Class size limit");
                new ClassReader(data).accept(new Scanner(),ClassReader.SKIP_DEBUG|ClassReader.SKIP_FRAMES);
            }
        }
    }
    static JSONObject trace(String root,String operation) {
        Set<String> seenTypes=new HashSet<>(),signatures=new HashSet<>();
        Set<Key> seen=new HashSet<>();
        Set<String> tags=new TreeSet<>();
        Queue<Work> queue=new ArrayDeque<>();
        int declared=0, inherited=0;
        for(String owner=root;owner!=null&&!ROOT.equals(owner)&&seenTypes.add(owner);owner=parents.get(owner)){
            for(Key key:api.getOrDefault(owner,List.of())){
                boolean ctor=operation.equals("construct") &&
                    (key.name.equals("<clinit>") || (key.name.equals("<init>")&&key.desc.equals("()V")));
                if(!ctor && (!key.name.equals(operation) || !signatures.add(key.desc))) continue;
                if(owner.equals(root)) declared++; else inherited++;
                queue.add(new Work(key,0));
            }
        }
        int directInstructions=0;
        boolean truncated=false;
        while(!queue.isEmpty()){
            Work w=queue.remove();
            if(!seen.add(w.key)) continue;
            Method method=methods.get(w.key);
            if(method==null) continue;
            if(w.depth==0)directInstructions+=method.instructions;
            tags.addAll(method.evidence);
            for(Key child:method.calls){
                if(child.owner.equals(ROOT) || seen.contains(child) || !methods.containsKey(child))continue;
                if(w.depth>=7 || seen.size()+queue.size()>=400) {
                    truncated=true;
                    continue;
                }
                queue.add(new Work(child,w.depth+1));
            }
        }
        return new JSONObject().put("own",declared).put("inherited",inherited).put("methods",seen.size())
            .put("directOps",directInstructions).put("partial",truncated).put("signals",new JSONArray(tags));
    }
    public static void main(String[] args)throws Exception{
        scan();
        JSONArray queries=new JSONArray(new String(System.in.readAllBytes(),StandardCharsets.UTF_8));
        JSONObject answer=new JSONObject();
        answer.put("init",trace(ENTRY+"Init","init"));
        JSONObject entries=new JSONObject();
        for(int i=0;i<queries.length();i++){
            String name=queries.getString(i);
            if(!name.matches("[A-Za-z0-9_]{1,100}"))throw new IllegalArgumentException();
            String root=ENTRY+name;
            JSONObject out=new JSONObject().put("found",parents.containsKey(root));
            out.put("construct",trace(root,"construct"));
            for(String method:API)out.put(method,trace(root,method));
            entries.put(name,out);
        }
        answer.put("entries",entries);
        System.out.println(answer);
    }
}
