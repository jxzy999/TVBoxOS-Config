"""Optional parser contract test, using a trusted local JMGO-X3 checkout and its Gson JAR.

Only the app's configuration readers and the small harness below are compiled.
No code, classes, URLs or media supplied by upstream configurations are executed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .ledger import read_lines

PACKAGE = "com.github.tvbox.osc.api"
JAVA = r"""
package com.github.tvbox.osc.api;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.zip.GZIPInputStream;
import com.google.gson.*;

public class ReaderTest {
    final Gson gson=new Gson();
    static class TextUtils {
        static boolean isEmpty(CharSequence v) {return v==null||v.length()==0;}
    }
    static class DefaultConfig {
        /*SAFE*/
    }
    static class HistoryHelper {
        /*SPLIT*/
        /*LINES*/
    }
    /*PARSE*/
    void check(String action,String input) {
        if(action.equals("index")){
            JsonArray entries=JsonParser.parseString(input).getAsJsonObject().getAsJsonArray("urls");
            ArrayList<String> lines=parseApiCollection(input);
            if(entries.size()!=lines.size())throw new IllegalStateException("unreadable list");
            for (int i=0;i<lines.size();i++){
                JsonObject entry=entries.get(i).getAsJsonObject();
                if(!HistoryHelper.getApiLineName(lines.get(i)).equals(entry.get("name").getAsString())
                    || !HistoryHelper.getApiLineUrl(lines.get(i)).equals(entry.get("url").getAsString()))
                    throw new IllegalStateException("round-trip mismatch");
            }
        }else if(action.equals("live")){
            JsonObject obj=JsonParser.parseString(input).getAsJsonObject();
            for(int i=0;i<obj.getAsJsonArray("lives").size();i++)
                if(ConfigDocument.liveIndex(obj,i)!=i) throw new IllegalStateException("unreadable live group");
        }else{
            JsonObject obj=ConfigDocument.parse(input);
            if(obj.has("lives"))ConfigDocument.liveIndex(obj,0);
        }
    }
    public static void main(String[] args) throws Exception {
        ReaderTest parser=new ReaderTest();
        BufferedReader jobs=new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        int failed=0;
        String job;
        while((job=jobs.readLine())!=null){
            String[] pair=job.split("\t",3);
            try(InputStream f=Files.newInputStream(Path.of(pair[2]));
                InputStream input=pair[0].equals("upstream")?new GZIPInputStream(f):f){
                byte[] data=input.readNBytes(3145729);
                if(data.length>3145728) throw new IllegalArgumentException();
                parser.check(pair[0],new String(data,StandardCharsets.UTF_8));
            }catch(Exception | StackOverflowError problem){
                if(++failed<4) System.err.println(pair[0]+" "+pair[1]+" "+problem.getClass().getSimpleName());
            }
        }
        if(failed>0)throw new IllegalArgumentException("configuration parser failures: "+failed);
    }
}
"""


def excerpt(text, begin, end):
    i = text.index(begin)
    return text[i : text.index(end, i + len(begin))]


def compile_reader(app, gson, build, revision):
    def source(file):
        return subprocess.check_output(
            ["git", "-C", app, "show", revision + ":app/src/main/java/com/github/tvbox/osc/" + file],
            text=True,
        )

    history = source("util/HistoryHelper.java")
    api = source("api/ApiConfig.java")
    default = source("util/DefaultConfig.java")
    contents = {
        "SAFE": excerpt(default, "public static String safeJsonString(", "public static int safeJsonInt("),
        "SPLIT": excerpt(
            history, "private static final String API_LINE_SPLIT", "public static String getHistoryNumName"
        ),
        "LINES": excerpt(history, "public static String buildApiLine", "public static boolean isApiLineUrl"),
        "PARSE": excerpt(api, "private ArrayList<String> parseApiCollection", "private void resetConfigData"),
    }
    harness = JAVA
    for mark, body in contents.items():
        harness = harness.replace("/*" + mark + "*/", body)
    files = [build / "ConfigDocument.java", build / "ReaderTest.java"]
    files[0].write_text(source("api/ConfigDocument.java"), encoding="utf8")
    files[1].write_text(harness, encoding="utf8")
    subprocess.run(
        [
            "java",
            "-m",
            "jdk.compiler/com.sun.tools.javac.Main",
            "-proc:none",
            "-encoding",
            "UTF-8",
            "-cp",
            gson,
            "-d",
            build,
            *files,
        ],
        check=True,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app", type=Path, required=True)
    p.add_argument("--gson", type=Path, required=True)
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--feed", type=Path, default=Path("feed"))
    p.add_argument("--archive", type=Path, help="optional private document archive from the same acquisition")
    args = p.parse_args()
    revision = subprocess.check_output(
        ["git", "-C", args.app, "rev-parse", "--verify", "--end-of-options", args.rev + "^{commit}"],
        text=True,
    ).strip()
    feed = args.feed
    jobs = []
    counts = {}

    def add(kind, id_, file):
        if not file.is_file() or file.is_symlink() or any(c in str(file) for c in "\n\t\r"):
            raise ValueError("missing or invalid input file")
        jobs.append(kind + "\t" + id_ + "\t" + str(file) + "\n")
        counts[kind] = counts.get(kind, 0) + 1

    for name in ("duo", "all", "original", "drive", "proxy"):
        add("index", name, feed / (name + ".json"))
    for file in sorted((feed / "pages").glob("*.json")):
        add("index", file.stem, file)
    for file in sorted((feed / "lines").glob("*.json")):
        add("sites", file.stem, file)
    add("live", "live", feed / "live.json")
    add("live", "live-lite", feed / "live-lite.json")
    if args.archive:
        identifiers = set()
        for row in read_lines(feed / "ledger/sources.jsonl"):
            if row["x3"] and not row["retained"] and row["sha"] not in identifiers:
                sha = row["sha"]
                if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                    raise ValueError("invalid ID")
                identifiers.add(sha)
                add("upstream", row["id"], args.archive / "docs" / (sha + ".gz"))
    with tempfile.TemporaryDirectory() as tmp:
        compile_reader(args.app, args.gson, Path(tmp), revision)
        subprocess.run(
            ["java", "-Xmx96m", "-cp", os.pathsep.join([tmp, str(args.gson)]), PACKAGE + ".ReaderTest"],
            text=True,
            input="".join(jobs),
            check=True,
        )
    print(json.dumps(dict(jmgo_revision=revision, **counts), sort_keys=True))


if __name__ == "__main__":
    main()
