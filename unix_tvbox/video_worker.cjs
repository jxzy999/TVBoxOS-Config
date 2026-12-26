// Test worker for a disposable offline Chromium inside the network namespace.
// Discovery observes only DOM video URLs from the supplied page. Playback uses
// an independent, fixed player. Never trust a page to report its own success.
"use strict";
const fs = require("fs");
const {chromium} = require("/pw");
const req = JSON.parse(fs.readFileSync(0, "utf8"));
const playback = req.media !== undefined;
const entry = playback ? "https://local.example.org/view" : req.url;
const mp4 = playback ? Buffer.from(req.media, "base64") : null;
const doc = playback
  ? '<!doctype html><meta charset="utf-8"><body style="margin:0;background:black"><video preload="auto" playsinline muted controls src="/pattern.mp4" style="width:100%;height:100vh"></video></body>'
  : Buffer.from(req.html, "base64");
const limit = req.seconds || 2;

async function measure(video, seconds) {
  video.muted = true;
  const canvas = document.createElement("canvas");
  canvas.width = 40;
  canvas.height = 24;
  const ctx = canvas.getContext("2d", {willReadFrequently: true});
  const stamps = [];
  let light = 0, movement = 0, prev = null, first = 0, rendered = 0;
  const start = performance.now();
  const stats = await new Promise(resolve => {
    let closed = false;
    const stop = () => {
      if (closed) return;
      closed = true;
      video.pause();
      const quality = video.getVideoPlaybackQuality();
      resolve({positionMs: Math.floor(1000 * video.currentTime), firstFrameMs: first,
        rendered, dropped: quality.droppedVideoFrames, frames: stamps.length,
        light, movement, width: video.videoWidth, height: video.videoHeight,
        advanced: stamps.length > 1 && stamps.at(-1) - stamps[0] >= 0.55});
    };
    const sample = (_, meta) => {
      if (closed) return;
      if (!stamps.length) first = Math.floor(performance.now() - start);
      stamps.push(meta.mediaTime);
      rendered = meta.presentedFrames;
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      let bright = 0, changed = 0;
      for (let n=0; n<pixels.length; n+=4) {
        if (pixels[n] + pixels[n+1] + pixels[n+2] > 48) bright++;
        if (prev && Math.abs(pixels[n]-prev[n]) + Math.abs(pixels[n+1]-prev[n+1])
          + Math.abs(pixels[n+2]-prev[n+2]) >= 10) changed++;
      }
      if (bright >= 10) light++;
      if (changed >= 3) movement++;
      prev = pixels;
      if (video.currentTime >= seconds) stop();
      else video.requestVideoFrameCallback(sample);
    };
    video.addEventListener("error", stop, {once:true});
    video.addEventListener("ended", stop, {once:true});
    setTimeout(stop, seconds * 1000 + 2400);
    video.requestVideoFrameCallback(sample);
    video.play().catch(stop);
  });
  return stats;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: "/usr/lib/chromium/chromium", headless:true,
    args:["--disable-gpu","--no-zygote","--disable-breakpad","--renderer-process-limit=2"],
    timeout:8000
  });
  try {
    const ctx = await browser.newContext({viewport:{width:720,height:404},serviceWorkers:"block",
      acceptDownloads:false, permissions:[]});
    let blocked = 0;
    const page = await ctx.newPage();
    await ctx.route("**/*", async route => {
      const request = route.request();
      if (request.url() === entry && request.method() === "GET" && request.isNavigationRequest()) {
        const headers = {"Content-Security-Policy":
          "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'self'; base-uri 'none'; form-action 'none'"};
        await route.fulfill({contentType:"text/html; charset=utf-8",headers,body:doc});
      } else if (playback && request.url()==="https://local.example.org/pattern.mp4" && request.method() === "GET") {
        const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers()["range"] || "");
        const begin = range ? Number(range[1]) : 0;
        const last = range && range[2] ? Math.min(Number(range[2]),mp4.length-1) : mp4.length-1;
        if (begin > last) return route.fulfill({status:416});
        const data = mp4.subarray(begin, last+1);
        const headers = {"accept-ranges":"bytes", "content-length":String(data.length)};
        if (range) headers["content-range"]="bytes "+begin+"-"+last+"/"+mp4.length;
        await route.fulfill({status:range?206:200,contentType:"video/mp4",headers,body:data});
      } else {
        blocked++;
        await route.abort();
      }
    });
    await page.goto(entry,{waitUntil:"domcontentloaded",timeout:5000});
    if (playback) {
      return await page.locator("video").evaluate(measure, limit);
    }
    try {
      await page.locator("video[src],video source[src]").first().waitFor({state:"attached",timeout:1800});
    } catch {}
    const result = await page.locator("video,video source").evaluateAll(items =>
      items.slice(0,8).map(v => String(v.currentSrc || v.src || "").slice(0,1025)));
    return {sources: result, blocked};
  } finally {
    await browser.close();
  }
})().then(data=>process.stdout.write(JSON.stringify(data))).catch(err=>{
  console.error(String(err.message).slice(0,1400));
  process.exitCode=1;
});
