import com.googlecode.d2j.dex.Dex2jar;
import java.nio.file.*;
import java.io.*;
class Convert {
    public static void main(String[] args) throws Exception {
        Path target=Path.of("/tmp/converted.jar");
        Dex2jar.from(new File("/plugin.jar")).skipDebug().to(target);
        Files.copy(target,System.out);
    }
}
