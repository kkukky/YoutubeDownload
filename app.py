import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import yt_dlp

import live
import util

BG = "#0f1420"
PANEL = "#182032"
LINE = "#2a3550"
TEXT = "#eef1f8"
SUB = "#93a0bd"
ACCENT = "#ff5a4d"
ACCENT_INK = "#2a0905"
OK = "#3ecf8e"
FONT = ("Malgun Gothic", 10)

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
def res(name):
    return os.path.join(BASE, name)


FFMPEG_DIR = BASE if os.path.exists(os.path.join(BASE, "ffmpeg.exe")) else None

QUALITY = {
    "mp4": ["1080p (고화질)", "720p (보통)", "480p (용량 절약)"],
    "mp3": ["192kbps (표준)", "128kbps (용량 절약)"],
}


class LogLogger:
    """yt-dlp가 내놓는 메시지를 화면 로그로 보낸다. 퍼센트 진행 줄은 버린다."""

    def __init__(self, app):
        self.app = app

    def debug(self, msg):
        msg = str(msg)
        if msg.startswith("[debug] "):
            if self.app.verbose.get():
                self.app.log("[상세] " + msg[8:])
            return
        self.info(msg)

    def info(self, msg):
        msg = str(msg).strip()
        if not msg or msg.startswith("[download]") and "%" in msg and " of " in msg:
            return
        self.app.log("[yt-dlp] " + msg)

    def warning(self, msg):
        self.app.log("[경고] " + str(msg).strip())

    def error(self, msg):
        self.app.log("[오류] " + str(msg).strip())


def fmt_duration(sec):
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.fmt = tk.StringVar(value="mp4")
        self.url = tk.StringVar()
        self.folder = tk.StringVar(
            value=os.path.join(os.path.expanduser("~"), "Downloads", "YoutubeDownload")
        )
        self.quality = tk.StringVar()
        self.busy = False
        self.cancel = threading.Event()
        self.is_live = False
        self.proc = None
        self.title = ""
        self.verbose = tk.BooleanVar(value=False)
        self.log_lock = threading.Lock()
        self.log_path = os.path.join(os.path.expanduser("~"), "Downloads", "YoutubeDownload", "다운로더_로그.txt")
        self.t_start = 0.0
        self._prep_logfile()

        root.title("유튜브 다운로더")
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("kkukky.YoutubeDownload")
            root.iconbitmap(res("app.ico"))
        except Exception:  # noqa: BLE001
            pass
        root.configure(bg=BG)
        root.geometry("580x900")
        root.minsize(540, 760)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Red.Horizontal.TProgressbar",
            troughcolor=PANEL,
            background=ACCENT,
            bordercolor=LINE,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
        )
        style.configure(
            "TCombobox",
            fieldbackground=PANEL,
            background=PANEL,
            foreground=TEXT,
            arrowcolor=TEXT,
        )

        pad = {"padx": 22}
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", pady=(20, 0), **pad)
        try:
            self.logo = tk.PhotoImage(file=res("logo.png")).subsample(5, 5)
            tk.Label(head, image=self.logo, bg=BG).pack(side="left", padx=(0, 12))
        except tk.TclError:
            pass
        tk.Label(head, text="유튜브 다운로더", bg=BG, fg=TEXT, font=("Malgun Gothic", 18, "bold")).pack(
            side="left"
        )
        tk.Label(
            root,
            text="주소를 붙여넣고 영상 또는 음성으로 저장하세요.",
            bg=BG,
            fg=SUB,
            font=FONT,
        ).pack(anchor="w", pady=(2, 14), **pad)

        tk.Label(root, text="유튜브 주소", bg=BG, fg=SUB, font=FONT).pack(anchor="w", **pad)
        row = tk.Frame(root, bg=BG)
        row.pack(fill="x", pady=(4, 0), **pad)
        self.entry = tk.Entry(
            row,
            textvariable=self.url,
            bg=PANEL,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=FONT,
            highlightthickness=1,
            highlightbackground=LINE,
            highlightcolor=ACCENT,
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.btn(row, "붙여넣기", self.paste, PANEL, TEXT).pack(side="left", padx=(8, 0))

        self.err = tk.Label(root, text="", bg=BG, fg="#ff8f86", font=FONT, anchor="w", justify="left", wraplength=500)
        self.err.pack(fill="x", pady=(4, 8), **pad)

        self.check_btn = self.btn(root, "영상 정보 확인", self.check, ACCENT, ACCENT_INK, bold=True)
        self.check_btn.pack(fill="x", ipady=6, **pad)

        self.info = tk.Frame(root, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.vt = tk.Label(self.info, text="", bg=PANEL, fg=TEXT, font=("Malgun Gothic", 11, "bold"),
                           wraplength=490, justify="left", anchor="w")
        self.vt.pack(fill="x", padx=14, pady=(12, 2))
        self.vc = tk.Label(self.info, text="", bg=PANEL, fg=SUB, font=FONT, anchor="w")
        self.vc.pack(fill="x", padx=14, pady=(0, 12))

        self.opts = tk.Frame(root, bg=BG)
        seg = tk.Frame(self.opts, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        seg.pack(fill="x")
        self.b_mp4 = self.btn(seg, "영상 MP4", lambda: self.set_fmt("mp4"), ACCENT, ACCENT_INK, bold=True)
        self.b_mp3 = self.btn(seg, "음성 MP3", lambda: self.set_fmt("mp3"), PANEL, SUB)
        self.b_mp4.pack(side="left", fill="x", expand=True, padx=3, pady=3, ipady=4)
        self.b_mp3.pack(side="left", fill="x", expand=True, padx=3, pady=3, ipady=4)

        tk.Label(self.opts, text="화질 / 음질", bg=BG, fg=SUB, font=FONT).pack(anchor="w", pady=(12, 4))
        self.combo = ttk.Combobox(self.opts, textvariable=self.quality, state="readonly", font=FONT)
        self.combo.pack(fill="x", ipady=4)

        tk.Label(self.opts, text="저장 폴더", bg=BG, fg=SUB, font=FONT).pack(anchor="w", pady=(12, 4))
        frow = tk.Frame(self.opts, bg=BG)
        frow.pack(fill="x")
        tk.Entry(frow, textvariable=self.folder, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                 font=FONT, highlightthickness=1, highlightbackground=LINE).pack(
            side="left", fill="x", expand=True, ipady=6)
        self.btn(frow, "변경", self.pick_folder, PANEL, TEXT).pack(side="left", padx=(8, 0))
        self.btn(frow, "폴더 열기", self.open_folder, PANEL, TEXT).pack(side="left", padx=(8, 0))

        btnrow = tk.Frame(self.opts, bg=BG)
        btnrow.pack(fill="x", pady=(16, 0))
        self.dl_btn = self.btn(btnrow, "다운로드", self.download, ACCENT, ACCENT_INK, bold=True)
        self.dl_btn.pack(side="left", fill="x", expand=True, ipady=8)
        self.start_btn = self.btn(btnrow, "처음부터 녹화", lambda: self.download("start"),
                                  ACCENT, ACCENT_INK, bold=True)
        self.stop_btn = self.btn(btnrow, "멈추기", self.stop, PANEL, TEXT, bold=True)
        self.fs_ok = False

        self.prog = ttk.Progressbar(self.opts, style="Red.Horizontal.TProgressbar", maximum=100)
        self.stat = tk.Frame(self.opts, bg=BG)
        self.st = tk.Label(self.stat, text="", bg=BG, fg=SUB, font=FONT)
        self.st.pack(side="left")
        self.pc = tk.Label(self.stat, text="", bg=BG, fg=SUB, font=FONT)
        self.pc.pack(side="right")
        self.eta = tk.Label(self.opts, text="", bg=BG, fg=TEXT, font=("Malgun Gothic", 10, "bold"),
                            anchor="w", justify="left")

        self.hist_label = tk.Label(root, text="저장 기록", bg=BG, fg=SUB, font=FONT)
        self.hist = tk.Listbox(root, bg=PANEL, fg=TEXT, relief="flat", font=FONT, height=4,
                               highlightthickness=1, highlightbackground=LINE, selectbackground=LINE)
        self.hist_label.pack_forget()

        self.logbox = tk.Frame(root, bg=BG)
        lhead = tk.Frame(self.logbox, bg=BG)
        lhead.pack(fill="x", pady=(0, 4))
        tk.Label(lhead, text="진행 로그", bg=BG, fg=SUB, font=FONT).pack(side="left")
        tk.Checkbutton(lhead, text="상세 로그", variable=self.verbose, bg=BG, fg=SUB, selectcolor=PANEL,
                       activebackground=BG, activeforeground=TEXT, font=FONT, bd=0,
                       highlightthickness=0).pack(side="left", padx=(10, 0))
        self.btn(lhead, "로그 파일 열기", self.open_log, PANEL, TEXT).pack(side="right")
        self.btn(lhead, "지우기", self.clear_log, PANEL, TEXT).pack(side="right", padx=(0, 6))
        self.btn(lhead, "로그 복사", self.copy_log, ACCENT, ACCENT_INK, bold=True).pack(side="right", padx=(0, 6))
        lwrap = tk.Frame(self.logbox, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        lwrap.pack(fill="both", expand=True)
        sb = tk.Scrollbar(lwrap)
        sb.pack(side="right", fill="y")
        self.logtext = tk.Text(lwrap, height=9, bg=PANEL, fg=SUB, relief="flat", font=("Consolas", 9),
                               wrap="word", yscrollcommand=sb.set, state="disabled",
                               highlightthickness=0, insertbackground=TEXT)
        self.logtext.pack(side="left", fill="both", expand=True)
        sb.config(command=self.logtext.yview)
        self.logbox.pack(fill="both", expand=True, padx=22, pady=(0, 14), side="bottom")

        self.set_fmt("mp4")
        self.log_start()
        self.root.after(100, self.poll)

    # ---------- log ----------
    def _prep_logfile(self):
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > 1024 * 1024:
                os.replace(self.log_path, self.log_path + ".old")
        except OSError:
            pass

    def log(self, msg):
        """어느 스레드에서든 부를 수 있다. 주소의 인증 정보는 가려서 기록한다."""
        line = f"{time.strftime('%H:%M:%S')} {util.mask(msg)}"
        with self.log_lock:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d ") + line + "\n")
            except OSError:
                pass
        self.q.put(("log", line))

    def _on_log(self, line):
        self.logtext.configure(state="normal")
        self.logtext.insert("end", line + "\n")
        n = int(self.logtext.index("end-1c").split(".")[0])
        if n > 2000:
            self.logtext.delete("1.0", f"{n - 2000}.0")
        self.logtext.see("end")
        self.logtext.configure(state="disabled")

    def copy_log(self):
        text = self.logtext.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.err.config(text="로그를 복사했습니다. 채팅창에 붙여넣으세요.")

    def clear_log(self):
        self.logtext.configure(state="normal")
        self.logtext.delete("1.0", "end")
        self.logtext.configure(state="disabled")

    def open_log(self):
        try:
            os.startfile(self.log_path)
        except (AttributeError, OSError):
            messagebox.showinfo("로그 파일", self.log_path)

    def log_start(self):
        self.log(f"프로그램 시작 · yt-dlp {yt_dlp.version.__version__} · "
                 f"ffmpeg {'포함' if FFMPEG_DIR else '없음'} · 로그 파일: {self.log_path}")

    def log_error(self, e, where):
        tb = "".join(traceback.format_exception(type(e), e, e.__traceback__))
        lines = [l for l in tb.strip().splitlines() if l.strip()][-12:]
        self.log(f"[오류] {where}: {type(e).__name__}: {e}")
        self.log("[오류 상세]\n" + "\n".join(lines))

    # ---------- widgets ----------
    def btn(self, parent, text, cmd, bg, fg, bold=False):
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg=fg, activebackground=bg, activeforeground=fg,
            relief="flat", bd=0, cursor="hand2",
            font=("Malgun Gothic", 10, "bold") if bold else FONT, padx=14,
        )

    def set_fmt(self, f):
        self.fmt.set(f)
        self.b_mp4.configure(bg=ACCENT if f == "mp4" else PANEL, fg=ACCENT_INK if f == "mp4" else SUB,
                             activebackground=ACCENT if f == "mp4" else PANEL)
        self.b_mp3.configure(bg=ACCENT if f == "mp3" else PANEL, fg=ACCENT_INK if f == "mp3" else SUB,
                             activebackground=ACCENT if f == "mp3" else PANEL)
        self.combo["values"] = QUALITY[f]
        self.quality.set(QUALITY[f][0])

    def paste(self):
        try:
            self.url.set(self.root.clipboard_get().strip())
            self.err.config(text="")
        except tk.TclError:
            self.err.config(text="클립보드에 붙여넣을 내용이 없습니다.")

    def pick_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder.get() if os.path.isdir(self.folder.get()) else None)
        if d:
            self.folder.set(d)

    def open_folder(self):
        d = self.folder.get()
        os.makedirs(d, exist_ok=True)
        try:
            os.startfile(d)
        except AttributeError:
            messagebox.showinfo("저장 폴더", d)

    # ---------- actions ----------
    def check(self):
        u = self.url.get().strip()
        if not u:
            self.err.config(text="유튜브 주소를 넣어 주세요.")
            return
        if self.busy:
            return
        self.err.config(text="")
        self.busy = True
        self.check_btn.configure(text="확인 중...", state="disabled")
        threading.Thread(target=self._info_worker, args=(u,), daemon=True).start()

    def _base_opts(self):
        o = {"quiet": True, "noplaylist": True, "logger": LogLogger(self)}
        if self.verbose.get():
            o["verbose"] = True
        if FFMPEG_DIR:
            o["ffmpeg_location"] = FFMPEG_DIR
        return o

    def _info_worker(self, u):
        self.log(f"[확인] 영상 정보 확인 시작 · {u}")
        try:
            with yt_dlp.YoutubeDL(self._base_opts()) as ydl:
                info = ydl.extract_info(u, download=False)
            self.log(f"[확인] 성공 · 제목: {info.get('title')} · 라이브: {bool(info.get('is_live'))} · "
                     f"형식 {len(info.get('formats') or [])}개")
            info["_fs_ok"] = False
            if info.get("is_live") or info.get("live_status") == "is_live":
                try:
                    o = self._base_opts()
                    o["live_from_start"] = True
                    with yt_dlp.YoutubeDL(o) as ydl2:
                        info2 = ydl2.extract_info(u, download=False)
                    info["_fs_ok"] = any(f.get("is_from_start") for f in info2.get("formats") or [])
                    self.log(f"[확인] 처음부터 녹화 가능: {info['_fs_ok']}")
                except Exception as e:  # noqa: BLE001
                    self.log(f"[확인] 처음부터 녹화 확인 실패: {e}")
            self.q.put(("info", info))
        except Exception as e:  # noqa: BLE001
            self.log_error(e, "영상 정보 확인")
            self.q.put(("error", self._msg(e)))

    def download(self, mode="now"):
        if self.busy:
            return
        u = self.url.get().strip()
        folder = self.folder.get().strip()
        if not u or not folder:
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            self.err.config(text="저장 폴더를 만들 수 없습니다. 다른 폴더를 선택해 주세요.")
            return
        self.busy = True
        self.cancel.clear()
        self.dl_btn.configure(text="다운로드 중...", state="disabled")
        self.stop_btn.configure(text="멈추기", state="normal")
        self.stop_btn.pack(side="left", padx=(8, 0), ipady=8)
        self.prog.pack(fill="x", pady=(14, 0))
        self.stat.pack(fill="x", pady=(6, 0))
        self.prog["value"] = 0
        self.st.config(text="서버에서 가져오는 중", fg=SUB)
        self.pc.config(text="0%")
        self.eta.config(text="")
        self.eta.pack(fill="x", pady=(4, 0), after=self.stat)
        self.t_start = time.time()
        kind = "라이브 처음부터 녹화" if (self.is_live and mode == "start") else (
            "라이브 지금부터 녹화" if self.is_live else self.fmt.get().upper() + " 다운로드")
        self.log(f"[시작] {kind} · 화질 {self.quality.get()} · 폴더 {folder} · {u}")
        if self.is_live:
            self.start_btn.configure(state="disabled")
            self.dl_btn.configure(text="녹화 중...")
            self.stop_btn.configure(text="녹화 중지 및 저장")
            self.st.config(text="라이브에 연결하는 중")
            self.pc.config(text="")
            self.prog.configure(mode="indeterminate")
            self.prog.start(12)
            worker = self._live_start_worker if mode == "start" else self._live_worker
            threading.Thread(target=worker, args=(u, folder, self.quality.get()), daemon=True).start()
            return
        threading.Thread(target=self._dl_worker, args=(u, folder, self.fmt.get(), self.quality.get()),
                         daemon=True).start()

    def _monitor(self, tracker, done, show_eta=True, label="받는 중"):
        """1초마다 화면의 남은 시간을 갱신하고, 10초마다 로그에 진행 상황을 남긴다."""
        def run():
            n = 0
            warned = 0
            while not done.wait(1.0):
                n += 1
                s = tracker.snapshot()
                if show_eta:
                    self.q.put(("progress", s))
                if s["stalled"] >= 20 and time.time() - warned >= 20:
                    warned = time.time()
                    self.log(f"[주의] {int(s['stalled'])}초째 받은 용량이 늘지 않습니다 ({util.fmt_size(s['got'])})")
                if n % 10 == 0:
                    eta = util.fmt_eta(s["eta"]) if s["eta"] is not None else "계산 중"
                    tot = f" / {util.fmt_size(s['expected'])} ({s['pct']:.0f}%)" if s["expected"] else ""
                    self.log(f"[진행] {label} {util.fmt_size(s['got'])}{tot} · 속도 {util.fmt_size(s['speed'])}/s · 남은 시간 {eta}")

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def _dl_worker(self, u, folder, fmt, quality):
        tracker = util.Tracker()
        done = threading.Event()

        def hook(d):
            if self.cancel.is_set():
                raise yt_dlp.utils.DownloadCancelled("멈춤")
            if d["status"] == "downloading":
                tracker.update(d)
            elif d["status"] == "finished":
                tracker.update({**d, "downloaded_bytes": d.get("total_bytes") or d.get("downloaded_bytes")})
                self.log(f"[완료] 파일 하나를 받았습니다 · {util.fmt_size(d.get('total_bytes') or d.get('downloaded_bytes'))}")
                self.q.put(("convert", None))

        o = self._base_opts()
        o["outtmpl"] = os.path.join(folder, "%(title)s.%(ext)s")
        o["progress_hooks"] = [hook]
        if fmt == "mp4":
            h = int(quality.split("p")[0])
            o["format"] = (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/bv*[height<={h}]+ba/"
                           f"b[height<={h}]/b")
            o["merge_output_format"] = "mp4"
        else:
            kbps = quality.split("kbps")[0]
            o["format"] = "bestaudio/best"
            o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                    "preferredquality": kbps}]
        self.log(f"[방법] yt-dlp 기본 다운로드 · 형식 {o['format']}")
        self._monitor(tracker, done)
        try:
            with yt_dlp.YoutubeDL(o) as ydl:
                info = ydl.extract_info(u, download=True)
            label = f"{info.get('title', '')} · {fmt.upper()} {quality.split(' ')[0]}"
            self.q.put(("done", label))
        except Exception as e:  # noqa: BLE001
            if self.cancel.is_set():
                self.log("[멈춤] 사용자가 멈춰서 중단되었습니다.")
                self.q.put(("cancelled", None))
            else:
                self.log_error(e, "다운로드")
                self.q.put(("error", self._msg(e)))
        finally:
            done.set()

    def _live_worker(self, u, folder, quality):
        live.keep_awake(True)
        done = threading.Event()
        try:
            h = int(quality.split("p")[0])
            o = self._base_opts()
            o["format"] = f"best[height<={h}]/bv*[height<={h}]+ba/best"
            with yt_dlp.YoutubeDL(o) as ydl:
                info = ydl.extract_info(u, download=False)
            fmts = info.get("requested_formats") or [info]
            title = yt_dlp.utils.sanitize_filename(info.get("title") or "live")
            path = live.unique_path(folder, title)
            exe = os.path.join(FFMPEG_DIR, "ffmpeg.exe") if FFMPEG_DIR else "ffmpeg"
            cmd = live.build_cmd(exe, fmts, info.get("http_headers"), path)
            if self.cancel.is_set():
                self.q.put(("cancelled", None))
                return
            live.start_watchdog(
                folder, lambda: os.path.getsize(path) if os.path.exists(path) else 0,
                lambda why: (self.log("[자동 중지] " + why), self.q.put(("autostop", why))), done)
            self.log(f"[방법] ffmpeg 직접 녹화(인코딩 없음) · 출력 {path}")
            lastlog = [0.0]

            def on_status(t):
                self.q.put(("livestat", t))
                if time.time() - lastlog[0] >= 10:
                    lastlog[0] = time.time()
                    self.log("[진행] " + t)

            rc, tail = live.run_recording(cmd, lambda p: setattr(self, "proc", p), on_status)
            self.log(f"[종료] ffmpeg 반환코드 {rc}" + (" · 마지막 메시지: " + " | ".join(tail) if tail else ""))
            has_file = os.path.exists(path) and os.path.getsize(path) > 1024
            if has_file:
                note = "" if (rc == 0 or self.cancel.is_set()) else " (중간에 끊겨 받은 만큼만 저장)"
                self.q.put(("done", f"{info.get('title', '')} · 라이브 녹화{note}"))
            else:
                self.q.put(("error", "녹화하지 못했습니다. " + (tail[-1] if tail else "연결을 확인해 주세요.")))
        except Exception as e:  # noqa: BLE001
            self.log_error(e, "라이브 녹화")
            self.q.put(("error", self._msg(e)))
        finally:
            done.set()
            self.proc = None
            live.keep_awake(False)

    def _live_start_worker(self, u, folder, quality):
        """yt-dlp의 기본 방식 그대로 받는다. 멈추면 yt-dlp가 스스로 마무리하고 영상·음성을 합친다."""
        live.keep_awake(True)
        tracker = util.Tracker()
        sizes = tracker.sizes
        last = [0.0]
        done = threading.Event()

        def hook(d):
            if d.get("status") != "downloading":
                return
            if self.cancel.is_set():
                raise KeyboardInterrupt()  # yt-dlp는 라이브에서 이 신호를 '정상 종료'로 처리한다
            fn = d.get("filename")
            if fn and d.get("downloaded_bytes") is not None:
                sizes[fn] = d["downloaded_bytes"]
                if time.time() - last[0] > 0.5:
                    last[0] = time.time()
                    mb = sum(sizes.values()) / 1048576
                    self.q.put(("livestat", f"처음부터 녹화 중  {mb:.1f}MB"))

        live.start_watchdog(folder, lambda: sum(sizes.values()),
                            lambda why: (self.log("[자동 중지] " + why), self.q.put(("autostop", why))), done)
        self._monitor(tracker, done, show_eta=False, label="처음부터 녹화")
        self.log("[방법] yt-dlp live_from_start(기본 방식) · 멈추면 영상·음성을 합쳐 저장")
        try:
            h = int(quality.split("p")[0])
            o = self._base_opts()
            o.update({
                "live_from_start": True,
                "format": f"bv*[height<={h}]+ba/b[height<={h}]/b",
                "merge_output_format": "mkv",
                "outtmpl": os.path.join(folder, "%(title)s.%(ext)s"),
                "progress_hooks": [hook],
                "retries": 10,
                "fragment_retries": 10,
            })
            with yt_dlp.YoutubeDL(o) as ydl:
                info = ydl.extract_info(u, download=True)
            path = None
            for rd in info.get("requested_downloads") or []:
                fp = rd.get("filepath")
                if fp and os.path.exists(fp):
                    path = fp
            if path:
                note = " (중지)" if self.cancel.is_set() else ""
                self.q.put(("done", f"{info.get('title', '')} · 라이브 처음부터 녹화{note}"))
            elif self.cancel.is_set():
                self.q.put(("cancelled", None))
            else:
                self.q.put(("error", "저장된 파일을 찾지 못했습니다. 저장 폴더를 확인해 주세요."))
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
            self.log_error(e, "처음부터 녹화")
            if self.cancel.is_set():
                self.q.put(("error", "중지했지만 파일을 마무리하지 못했습니다. 저장 폴더에 .part 파일이 남아 있습니다."))
            else:
                self.q.put(("error", self._msg(e)))
        finally:
            done.set()
            live.keep_awake(False)

    def stop(self):
        if self.busy:
            self.log("[멈춤] 멈추기 버튼이 눌렸습니다.")
            self.cancel.set()
            if self.is_live:
                self.stop_btn.configure(text="저장하는 중...", state="disabled")
                live.stop_recording(self.proc)
                self.root.after(90000, lambda: self.busy and self.err.config(
                    text="마무리가 오래 걸리고 있습니다. 영상을 합치는 중일 수 있으니 조금 더 기다려 주세요."))
                self.root.after(20000, lambda: self.proc and self.proc.poll() is None and self.proc.terminate())
            else:
                self.stop_btn.configure(text="멈추는 중...", state="disabled")

    @staticmethod
    def _msg(e):
        lines = [l.strip() for l in str(e).replace("ERROR: ", "").splitlines() if l.strip()]
        text = " ".join(lines)[:200] or "알 수 없는 오류"
        if "will begin" in text or "Premieres in" in text or "upcoming" in text.lower():
            return "아직 시작하지 않은 방송입니다. 시작된 뒤에 다시 확인해 주세요."
        return "처리하지 못했습니다. " + text[:160]

    # ---------- UI updates from worker threads ----------
    def poll(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                getattr(self, "_on_" + kind)(val)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def _on_info(self, info):
        self.busy = False
        self.check_btn.configure(text="영상 정보 확인", state="normal")
        self.title = info.get("title", "")
        self.vt.config(text=self.title)
        self.is_live = bool(info.get("is_live")) or info.get("live_status") == "is_live"
        dur = "🔴 라이브 방송" if self.is_live else fmt_duration(info.get("duration"))
        self.vc.config(text=f"{info.get('uploader', '')} · {dur}")
        if self.is_live:
            self.set_fmt("mp4")
            self.b_mp3.configure(state="disabled")
            self.dl_btn.configure(text="지금부터 녹화", state="normal")
            self.fs_ok = bool(info.get("_fs_ok"))
            self.start_btn.pack(side="left", padx=(8, 0), ipady=8, after=self.dl_btn)
            self._refresh_start()
        else:
            self.start_btn.pack_forget()
            self.b_mp3.configure(state="normal")
            self.dl_btn.configure(text="다운로드", state="normal")
        self.info.pack(fill="x", padx=22, pady=(14, 0), after=self.check_btn)
        self.opts.pack(fill="x", padx=22, pady=(14, 0), after=self.info)
        self.hist_label.pack(anchor="w", padx=22, pady=(14, 4))
        self.hist.pack(fill="x", padx=22, pady=(0, 16))

    def _on_progress(self, s):
        if not self.busy:
            return
        self.prog["value"] = s["pct"]
        self.pc.config(text=f"{int(s['pct'])}%" if s["expected"] else "")
        if s["stalled"] >= 20:
            self.st.config(text=f"서버 응답 대기 중 ({int(s['stalled'])}초째 늘지 않음)", fg="#ffb347")
        else:
            self.st.config(text="멈추는 중" if self.cancel.is_set() else "다운로드 중", fg=SUB)
        if s["eta"] is not None:
            self.eta.config(text=f"남은 시간 {util.fmt_eta(s['eta'])}  ·  끝나는 시간 {util.finish_clock(s['eta'])}"
                                 f"  ·  속도 {util.fmt_size(s['speed'])}/s")
        elif s["got"]:
            self.eta.config(text=f"받은 용량 {util.fmt_size(s['got'])}  ·  남은 시간 계산 중…")

    def _on_autostop(self, why):
        if self.busy and not self.cancel.is_set():
            self.err.config(text="자동으로 중지하고 저장합니다. " + why)
            self.stop()

    def _on_livestat(self, text):
        self.st.config(text=text, fg=SUB)

    def _refresh_start(self):
        if self.fs_ok:
            self.start_btn.configure(text="처음부터 녹화", state="normal", bg=ACCENT, fg=ACCENT_INK)
        else:
            self.start_btn.configure(text="처음부터 (불가)", state="disabled", bg=PANEL, fg=SUB)

    def _prog_reset(self, value=0):
        self.prog.stop()
        self.prog.configure(mode="determinate")
        self.prog["value"] = value

    def _on_convert(self, _):
        self.st.config(text="파일로 변환하는 중")

    def _on_cancelled(self, _):
        self.busy = False
        self.stop_btn.pack_forget()
        self._prog_reset()
        self.dl_btn.configure(text="지금부터 녹화" if self.is_live else "이어받기", state="normal")
        if self.is_live:
            self._refresh_start()
        self.st.config(text="멈춤 · 같은 설정으로 다시 누르면 이어받습니다", fg=SUB)
        self.eta.config(text="")
        self.log("[멈춤] 중단 처리 끝")

    def _on_done(self, label):
        self.busy = False
        self.stop_btn.pack_forget()
        self._prog_reset(100)
        self.pc.config(text="" if self.is_live else "100%")
        if self.is_live:
            self._refresh_start()
        self.st.config(text="저장 완료", fg=OK)
        took = util.fmt_eta(time.time() - self.t_start)
        self.eta.config(text=f"완료 시각 {time.strftime('%H:%M')}  ·  걸린 시간 {took}")
        self.log(f"[완료] 저장 완료 · {label} · 걸린 시간 {took}")
        self.dl_btn.configure(text="다시 녹화" if self.is_live else "다시 다운로드", state="normal")
        self.hist.insert(0, label + "   ✔ 저장됨")

    def _on_error(self, msg):
        self.busy = False
        self.stop_btn.pack_forget()
        self._prog_reset()
        self.err.config(text=msg)
        if self.is_live:
            self._refresh_start()
        self.check_btn.configure(text="영상 정보 확인", state="normal")
        self.dl_btn.configure(text="지금부터 녹화" if self.is_live else "다운로드", state="normal")
        self.st.config(text="실패", fg="#ff8f86")
        self.eta.config(text="")
        self.log("[실패] " + msg)


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
