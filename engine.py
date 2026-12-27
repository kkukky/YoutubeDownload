"""일반 영상·음성 다운로드 엔진.

빠른 방법부터 차례로 시도하고, 오류가 나면 멈추고 다음 방법으로 자동 전환한다.
  1) 영상·음성 동시 + 다중 연결 (직접 구간 받기)
  2) 영상·음성 동시 (yt-dlp 기본 다운로더)
  3) 순차 (yt-dlp 기본 방식)
  4) 단일 파일 (화질이 낮을 수 있음)
"""
import os
import queue
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import yt_dlp

from live import NO_WINDOW, unique_path


class Cancelled(Exception):
    pass


class EngineError(Exception):
    pass


class QuietLogger:
    def debug(self, msg):
        pass

    info = warning = error = debug


# ---------------------------------------------------------------- 진행률
class Progress:
    """여러 스트림의 받은 용량을 합쳐 속도, 남은 시간을 계산한다."""

    def __init__(self, total, cb):
        self.total = total or 0
        self.cb = cb
        self.done = {}
        self.totals = {}
        self.samples = []
        self.last_emit = 0.0
        self.lock = threading.Lock()

    def set_bytes(self, key, downloaded, total=None, force=False):
        with self.lock:
            self.done[key] = downloaded
            if total:
                self.totals[key] = total
            self._emit(force)

    def add_bytes(self, key, n):
        with self.lock:
            self.done[key] = self.done.get(key, 0) + n
            self._emit(False)

    def _emit(self, force):
        now = time.time()
        got = sum(self.done.values())
        self.samples.append((now, got))
        while len(self.samples) > 2 and now - self.samples[0][0] > 8:
            self.samples.pop(0)
        if not force and now - self.last_emit < 0.5:
            return
        self.last_emit = now
        speed = 0.0
        t0, b0 = self.samples[0]
        if now - t0 > 1.0:
            speed = max(0.0, (got - b0) / (now - t0))
        total = self.total or sum(self.totals.values())
        pct = remain = None
        if total:
            pct = min(99.9, got / total * 100)
            if speed > 0:
                remain = max(0.0, (total - got) / speed)
        self.cb({"pct": pct, "remain": remain, "speed": speed, "done": got, "total": total})


def make_hook(progress, cancel, key=None):
    def hook(d):
        if cancel.is_set() and d.get("status") == "downloading":
            raise yt_dlp.utils.DownloadCancelled("멈춤")
        k = key or d.get("filename") or "x"
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d.get("status") == "downloading":
            progress.set_bytes(k, d.get("downloaded_bytes") or 0, total)
        elif d.get("status") == "finished":
            progress.set_bytes(k, d.get("downloaded_bytes") or total or 0, total, force=True)
    return hook


# ---------------------------------------------------------------- 다중 연결 받기
def ranged_download(url, headers, dest, cancel, add_bytes, conns=8, chunk=4 << 20, retries=5):
    hdr = dict(headers or {})
    req = urllib.request.Request(url, headers={**hdr, "Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        status = r.status
        cr = r.headers.get("Content-Range")
        total = int(cr.split("/")[-1]) if cr and cr.split("/")[-1].isdigit() else 0
    if status != 206 or not total:
        raise EngineError("서버가 구간 받기를 지원하지 않습니다")
    with open(dest, "wb") as f:
        f.truncate(total)
    jobs = queue.Queue()
    for s in range(0, total, chunk):
        jobs.put((s, min(s + chunk, total) - 1))
    errors = []

    def worker():
        with open(dest, "r+b") as f:
            while not cancel.is_set() and not errors:
                try:
                    a, b = jobs.get_nowait()
                except queue.Empty:
                    return
                last = None
                for attempt in range(retries):
                    counted = 0
                    try:
                        rq = urllib.request.Request(url, headers={**hdr, "Range": f"bytes={a}-{b}"})
                        with urllib.request.urlopen(rq, timeout=30) as r:
                            if r.status != 206:
                                raise EngineError(f"HTTP {r.status}")
                            pos = a
                            while True:
                                if cancel.is_set():
                                    return
                                buf = r.read(256 * 1024)
                                if not buf:
                                    break
                                f.seek(pos)
                                f.write(buf)
                                pos += len(buf)
                                counted += len(buf)
                                add_bytes(len(buf))
                            if pos != b + 1:
                                raise EngineError("받은 구간이 짧습니다")
                        last = None
                        break
                    except urllib.error.HTTPError as e:
                        add_bytes(-counted)
                        if e.code in (401, 403, 404, 410):
                            errors.append(EngineError(f"HTTP {e.code}"))
                            return
                        last = e
                    except Exception as e:  # noqa: BLE001
                        add_bytes(-counted)
                        last = e
                    time.sleep(1 + attempt)
                if last is not None:
                    errors.append(last)
                    return

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(conns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if cancel.is_set():
        raise Cancelled()
    if errors:
        raise EngineError(str(errors[0]))


# ---------------------------------------------------------------- ffmpeg
def _run_ffmpeg(exe, args):
    r = subprocess.run([exe, "-y", "-hide_banner", "-loglevel", "error", *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise EngineError("ffmpeg 오류: " + ((r.stderr or "").strip().splitlines() or ["?"])[-1])


def merge_av(exe, video, audio, out):
    extra = ["-movflags", "+faststart"] if out.endswith(".mp4") else []
    _run_ffmpeg(exe, ["-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", *extra, out])


def to_mp3(exe, src, out, kbps):
    _run_ffmpeg(exe, ["-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", f"{kbps}k", out])


def av_container(v, a):
    ve, ae = os.path.splitext(v)[1].lower(), os.path.splitext(a)[1].lower()
    return "mp4" if ve == ".mp4" and ae in (".m4a", ".mp4") else "mkv"


# ---------------------------------------------------------------- 방법들
def _ydl_opts(ffmpeg_dir, **extra):
    o = {"quiet": True, "no_warnings": True, "noplaylist": True, "logger": QuietLogger(),
         "retries": 5, "fragment_retries": 5}
    if ffmpeg_dir:
        o["ffmpeg_location"] = ffmpeg_dir
    o.update(extra)
    return o


def _filepath(info, workdir, stem):
    for rd in info.get("requested_downloads") or []:
        fp = rd.get("filepath")
        if fp and os.path.exists(fp):
            return fp
    for n in os.listdir(workdir):
        if n.startswith(stem + ".") and not n.endswith((".part", ".ytdl")):
            return os.path.join(workdir, n)
    raise EngineError("받은 파일을 찾지 못했습니다")


def _parallel(funcs):
    """함수들을 동시에 실행하고, 하나라도 실패하면 예외를 올린다."""
    results, errors = {}, []

    def run(k, fn):
        try:
            results[k] = fn()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=run, args=(k, fn), daemon=True) for k, fn in funcs.items()]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    if errors:
        raise errors[0]
    return results


def build_methods(ctx):
    """ctx: url, info, requested, fmt, h, kbps, workdir, ffmpeg_dir, ffmpeg, cancel, prog(factory)"""
    req = ctx["requested"]
    two = len(req) == 2
    wd = ctx["workdir"]
    cancel = ctx["cancel"]
    url = ctx["url"]
    info = ctx["info"]
    exe = ctx["ffmpeg"]
    methods = []

    def direct_ok():
        return all(str(f.get("protocol", "")).startswith("http") and not str(f.get("protocol", "")).startswith("http_dash")
                   and f.get("url") for f in req)

    def finish_av(paths):
        if len(paths) == 1:
            return paths["v"]
        out = os.path.join(wd, "out." + av_container(paths["v"], paths["a"]))
        merge_av(exe, paths["v"], paths["a"], out)
        return out

    # ---- mp3
    if ctx["fmt"] == "mp3":
        def mp3_direct(prog):
            f = req[0]
            src = os.path.join(wd, "src." + (f.get("ext") or "m4a"))
            ranged_download(f["url"], f.get("http_headers") or info.get("http_headers"), src, cancel,
                            lambda n: prog.add_bytes("a", n), conns=12)
            out = os.path.join(wd, "out.mp3")
            to_mp3(exe, src, out, ctx["kbps"])
            return out

        def mp3_ydlp(prog):
            o = _ydl_opts(ctx["ffmpeg_dir"], format="bestaudio/best",
                          outtmpl=os.path.join(wd, "out.%(ext)s"),
                          progress_hooks=[make_hook(prog, cancel)],
                          postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                           "preferredquality": str(ctx["kbps"])}])
            with yt_dlp.YoutubeDL(o) as ydl:
                ydl.extract_info(url, download=True)
            return os.path.join(wd, "out.mp3")

        if direct_ok():
            methods.append(("다중 연결로 음성 받기", mp3_direct))
        methods.append(("기본 방식으로 음성 받기", mp3_ydlp))
        return methods

    # ---- mp4
    keys = ["v", "a"] if two else ["v"]

    def m_direct(prog):
        paths = {}

        def one(k, f):
            def go():
                p = os.path.join(wd, f"{k}." + (f.get("ext") or "mp4"))
                ranged_download(f["url"], f.get("http_headers") or info.get("http_headers"), p, cancel,
                                lambda n: prog.add_bytes(k, n), conns=8 if two else 12)
                paths[k] = p
            return go

        _parallel({k: one(k, f) for k, f in zip(keys, req)})
        return finish_av(paths)

    def m_ydlp_parallel(prog):
        paths = {}

        def one(k, f):
            def go():
                o = _ydl_opts(ctx["ffmpeg_dir"], format=f["format_id"], outtmpl=os.path.join(wd, k + ".%(ext)s"),
                              progress_hooks=[make_hook(prog, cancel, k)])
                with yt_dlp.YoutubeDL(o) as ydl:
                    inf = ydl.extract_info(url, download=True)
                paths[k] = _filepath(inf, wd, k)
            return go

        _parallel({k: one(k, f) for k, f in zip(keys, req)})
        return finish_av(paths)

    def m_ydlp_seq(prog):
        o = _ydl_opts(ctx["ffmpeg_dir"], format=ctx["spec"], merge_output_format="mp4/mkv",
                      outtmpl=os.path.join(wd, "out.%(ext)s"), progress_hooks=[make_hook(prog, cancel)])
        with yt_dlp.YoutubeDL(o) as ydl:
            inf = ydl.extract_info(url, download=True)
        return _filepath(inf, wd, "out")

    def m_single(prog):
        o = _ydl_opts(ctx["ffmpeg_dir"], format=f"b[height<={ctx['h']}]/b", outtmpl=os.path.join(wd, "out.%(ext)s"),
                      progress_hooks=[make_hook(prog, cancel)])
        with yt_dlp.YoutubeDL(o) as ydl:
            inf = ydl.extract_info(url, download=True)
        return _filepath(inf, wd, "out")

    if direct_ok():
        methods.append(("영상·음성 동시 + 다중 연결" if two else "다중 연결", m_direct))
    if two:
        methods.append(("영상·음성 동시 (기본 다운로더)", m_ydlp_parallel))
    methods.append(("순차 받기 (기본 방식)", m_ydlp_seq))
    methods.append(("단일 파일 (화질이 낮을 수 있음)", m_single))
    return methods


# ---------------------------------------------------------------- 실행
def run_chain(methods, workdir, total, cancel, on_status, on_progress, start_idx=0):
    """빠른 방법부터 시도하고, 오류가 나면 다음 방법으로 넘어간다. (결과 경로, 방법 번호)"""
    n = len(methods)
    last_err = "알 수 없는 오류"
    for i in range(start_idx, n):
        name, fn = methods[i]
        if i > start_idx or start_idx == 0:
            shutil.rmtree(workdir, ignore_errors=True)
        os.makedirs(workdir, exist_ok=True)
        on_status(f"방법 {i + 1}/{n}: {name}")
        prog = Progress(total, on_progress)
        try:
            return fn(prog), i
        except (Cancelled, yt_dlp.utils.DownloadCancelled) as e:
            raise Cancelled(i) from e
        except BaseException as e:  # noqa: BLE001
            if cancel.is_set():
                raise Cancelled(i) from e
            text = (str(e).replace("ERROR: ", "").strip().splitlines() or ["오류"])[0][:120]
            last_err = text
            if i + 1 < n:
                on_status(f"방법 {i + 1} 실패 ({text}) → 방법 {i + 2}로 전환")
                time.sleep(1.5)
    raise EngineError(last_err)


def run_download(url, folder, fmt, quality, ffmpeg_dir, cancel, on_status, on_progress, start_idx=0):
    """반환: dict(path, title, method). 취소하면 Cancelled(방법 번호)."""
    h = int(quality.split("p")[0]) if fmt == "mp4" else 0
    kbps = int(quality.split("kbps")[0]) if fmt == "mp3" else 0
    spec = (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]/b"
            if fmt == "mp4" else "bestaudio/best")
    on_status("영상 정보를 가져오는 중")
    with yt_dlp.YoutubeDL(_ydl_opts(ffmpeg_dir, format=spec)) as ydl:
        info = ydl.extract_info(url, download=False)
    req = info.get("requested_formats") or [info]
    if fmt == "mp3":
        req = req[-1:] if len(req) > 1 else req
    total = sum((f.get("filesize") or f.get("filesize_approx") or 0) for f in req)
    workdir = os.path.join(folder, f".yd_{info.get('id', 'tmp')}_{h or kbps}")
    exe = os.path.join(ffmpeg_dir, "ffmpeg.exe") if ffmpeg_dir else "ffmpeg"
    ctx = dict(url=url, info=info, requested=req, fmt=fmt, h=h, kbps=kbps, spec=spec, workdir=workdir,
               ffmpeg_dir=ffmpeg_dir, ffmpeg=exe, cancel=cancel)
    methods = build_methods(ctx)
    try:
        path, idx = run_chain(methods, workdir, total, cancel, on_status, on_progress, start_idx)
    except EngineError:
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    title = yt_dlp.utils.sanitize_filename(info.get("title") or "video")
    ext = os.path.splitext(path)[1].lstrip(".") or "mp4"
    final = unique_path(folder, title, ext)
    shutil.move(path, final)
    shutil.rmtree(workdir, ignore_errors=True)
    return {"path": final, "title": info.get("title") or title, "method": idx + 1}
