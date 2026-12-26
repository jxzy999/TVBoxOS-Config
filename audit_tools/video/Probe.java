package dev.x3.offlinevideo;

import android.app.Activity;
import android.content.res.AssetFileDescriptor;
import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.WindowManager;
import org.json.JSONObject;
import java.util.concurrent.atomic.AtomicInteger;

/** Only APK assets. No INTERNET permission or external files. */
public final class Probe extends Activity implements SurfaceHolder.Callback {
    private volatile boolean active;
    private boolean started;
    private static long now() { return SystemClock.elapsedRealtime(); }
    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        SurfaceView screen = new SurfaceView(this);
        screen.getHolder().addCallback(this);
        setContentView(screen);
    }
    @Override public void surfaceCreated(SurfaceHolder holder) {
        if (started) return;
        started = active = true;
        new Thread(() -> {
            try {
                for (int i=0; i<2 && active; i++) probe(holder, i);
            } catch (Exception e) { Log.e("X3Offline", e.toString()); }
            Log.i("X3Offline","END");
        }).start();
    }
    @Override public void surfaceDestroyed(SurfaceHolder holder) { active = false; }
    @Override public void surfaceChanged(SurfaceHolder h, int fmt, int w, int ht) {}
    private void probe(SurfaceHolder holder, int index) throws Exception {
        JSONObject r = new JSONObject().put("index", index);
        MediaExtractor ex = new MediaExtractor();
        MediaCodec codec = null;
        long start = now(), firstPts = -1, lastPts = -1, firstTime = -1;
        int shown = 0;
        AtomicInteger callbacks = new AtomicInteger();
        Log.i("X3Offline","BEGIN " + index);
        try (AssetFileDescriptor fd = getAssets().openFd(index + ".mp4")) {
            ex.setDataSource(fd.getFileDescriptor(), fd.getStartOffset(), fd.getLength());
            MediaFormat f = ex.getTrackFormat(0);
            String mime = f.getString(MediaFormat.KEY_MIME);
            long duration = f.getLong(MediaFormat.KEY_DURATION);
            r.put("width",f.getInteger(MediaFormat.KEY_WIDTH)).put("height",f.getInteger(MediaFormat.KEY_HEIGHT))
                .put("durationUs",duration).put("mime",mime);
            ex.selectTrack(0);
            codec = MediaCodec.createDecoderByType(mime);
            r.put("decoder",codec.getName());
            codec.configure(f, holder.getSurface(), null, 0);
            codec.setOnFrameRenderedListener((c,us,ns) -> callbacks.incrementAndGet(), new Handler(Looper.getMainLooper()));
            codec.start();
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            boolean eof=false, done=false;
            while (active && !done && now()-start<55000) {
                int in = eof ? -1 : codec.dequeueInputBuffer(5000);
                if (in>=0) {
                    int n=ex.readSampleData(codec.getInputBuffer(in),0);
                    eof=n<0;
                    codec.queueInputBuffer(in,0,eof?0:n,eof?0:ex.getSampleTime(),eof?MediaCodec.BUFFER_FLAG_END_OF_STREAM:0);
                    if (!eof) ex.advance();
                }
                int out=codec.dequeueOutputBuffer(info,10000);
                if (out<0) continue;
                done=(info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM)!=0;
                boolean render=info.size>0;
                if (render) {
                    if (shown==0) { firstPts=info.presentationTimeUs; firstTime=now(); }
                    lastPts=info.presentationTimeUs;
                    long delay=firstTime+(lastPts-firstPts)/1000-now();
                    if (delay>0) SystemClock.sleep(Math.min(delay,300));
                    shown++;
                }
                codec.releaseOutputBuffer(out,render);
            }
            SystemClock.sleep(600);
            r.put("eos",done).put("status",!done?"incomplete":
                (shown>=2 && lastPts-firstPts>=duration*9/10 ?
                  (callbacks.get()>1?"rendered":"submitted_only"):"insufficient_frames"));
        } catch(Exception e) {r.put("status","error").put("reason",e.getClass().getSimpleName());}
        finally {
            r.put("elapsedMs",now()-start).put("firstOutputMs",firstTime<0?-1:firstTime-start)
             .put("framesSubmitted",shown).put("renderCallbacks",callbacks.get())
             .put("firstPtsUs",firstPts).put("lastPtsUs",lastPts);
            Log.i("X3Offline",r.toString());
            if (codec!=null) codec.release();
            ex.release();
        }
    }
}
