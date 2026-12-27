import glob
import os
import shutil
import subprocess
import threading
import time

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def unique_path(folder, title, ext="mkv"):
    base = os.path.join(folder, f"{title}.{ext}")
    path, n = base, 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{title} ({n}).{ext}")
        n += 1
    return path


def build_cmd(ffmpeg_exe, fmts, fallback_headers, path):
    """fmts: yt-dlp 형식 목록(주소 포함). 인코딩 없이 그대로 복사해 MKV로 저장."""
    cmd = [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
    for f in fmts:
        hdr = f.get("http_headers") or fallback_headers or {}
        ua = hdr.get("User-Agent")
        if ua:
            cmd += ["-user_agent", ua]
        other = "".join(f"{k}: {v}\r\n" for k, v in hdr.items() if k.lower() != "user-agent")
        if other:
            cmd += ["-headers", other]
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "10",
                "-i", f["url"]]
    if len(fmts) > 1:
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-c", "copy", "-f", "matroska", path]
    return cmd


def run_recording(cmd, set_proc, on_status):
    """ffmpeg를 실행하고 끝날 때까지 기다린다. (반환코드, 마지막 오류 줄들)"""
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="replace",
    )
    set_proc(proc)
    t, size, tail = "00:00:00", 0, []
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("out_time="):
            t = line[9:17]
        elif line.startswith("total_size="):
            try:
                size = int(line[11:])
            except ValueError:
                pass
        elif line.startswith("progress="):
            on_status(f"녹화 중  {t}  ·  {size / 1024 / 1024:.1f}MB")
        elif "=" not in line and line:
            tail.append(line)
            tail = tail[-4:]
    rc = proc.wait()
    return rc, tail


def stop_recording(proc):
    """ffmpeg에 q를 보내 지금까지 받은 만큼 정상 파일로 마무리하게 한다."""
    try:
        if proc and proc.poll() is None:
            proc.stdin.write("q\n")
            proc.stdin.flush()
    except OSError:
        pass


def keep_awake(on):
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
    except Exception:  # noqa: BLE001
        pass


def merge_parts(ffmpeg_exe, parts, path):
    """처음부터 녹화를 중간에 멈췄을 때 남은 영상·음성 조각을 하나의 MKV로 합친다."""
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error"]
    for p in parts:
        cmd += ["-i", p]
    if len(parts) > 1:
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-c", "copy", "-f", "matroska", path]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, timeout=1800)
    ok = r.returncode == 0 and os.path.exists(path) and os.path.getsize(path) > 1024
    return ok, (r.stderr or "").strip().splitlines()[-1:] 


def remove_parts(parts):
    for p in parts:
        for f in [p, p + ".ytdl"] + glob.glob(glob.escape(p) + "-Frag*"):
            try:
                os.remove(f)
            except OSError:
                pass


def start_watchdog(folder, get_size, on_trip, done, min_free=2 * 1024 ** 3,
                   frag_limit=300, stall_sec=300, interval=5):
    """녹화 중 이상 징후(저장 공간 부족, 조각 파일 쌓임, 5분간 용량 정체)를 감시한다."""
    def run():
        last, last_t = get_size(), time.time()
        while not done.wait(interval):
            try:
                if shutil.disk_usage(folder).free < min_free:
                    on_trip("저장 공간이 2GB 아래로 줄었습니다.")
                    return
                n = sum(1 for e in os.scandir(folder) if "-Frag" in e.name)
                if n > frag_limit:
                    on_trip(f"임시 조각 파일이 {n}개 넘게 쌓였습니다.")
                    return
                size = get_size()
                if size != last:
                    last, last_t = size, time.time()
                elif time.time() - last_t > stall_sec:
                    on_trip(f"{stall_sec // 60}분 넘게 받은 데이터가 늘지 않았습니다.")
                    return
            except OSError:
                pass

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t
