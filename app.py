import datetime
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import yt_dlp

import engine
import live

APP_VERSION = "1.0"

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


class QuietLogger:
    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def fmt_secs(sec):
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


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
        self.resume_idx = 0

        root.title(f"유튜브 다운로더 v{APP_VERSION}")
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("kkukky.YoutubeDownload")
            root.iconbitmap(res("app.ico"))
        except Exception:  # noqa: BLE001
            pass
        root.configure(bg=BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = 600, min(1000, sh - 90)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+10")
        root.minsize(560, min(860, h))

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
        hbox = tk.Frame(root, bg=BG)
        hbox.pack(side="bottom", fill="x", padx=22, pady=(0, 18))
        self.hist = tk.Listbox(hbox, bg=PANEL, fg=TEXT, relief="flat", font=FONT, height=9,
                               highlightthickness=1, highlightbackground=LINE, selectbackground=LINE)
        hs = tk.Scrollbar(hbox, command=self.hist.yview)
        self.hist.configure(yscrollcommand=hs.set)
        hs.pack(side="right", fill="y")
        self.hist.pack(side="left", fill="x", expand=True)
        self.hist_label = tk.Label(root, text="저장 기록", bg=BG, fg=SUB, font=FONT)
        self.hist_label.pack(side="bottom", anchor="w", padx=22, pady=(10, 4))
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
        tk.Label(head, text=f"v{APP_VERSION}", bg=BG, fg=SUB, font=FONT).pack(side="left", padx=(8, 0), pady=(8, 0))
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
        self.combo.bind("<<ComboboxSelected>>", lambda e: setattr(self, "resume_idx", 0))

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
        self.eta = tk.Label(self.opts, text="", bg=BG, fg=TEXT, font=FONT, anchor="w")

        self.set_fmt("mp4")
        self.root.after(100, self.poll)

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
        self.resume_idx = 0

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
        self.resume_idx = 0
        self.busy = True
        self.check_btn.configure(text="확인 중...", state="disabled")
        threading.Thread(target=self._info_worker, args=(u,), daemon=True).start()

    def _base_opts(self):
        o = {"quiet": True, "no_warnings": True, "noplaylist": True, "logger": QuietLogger()}
        if FFMPEG_DIR:
            o["ffmpeg_location"] = FFMPEG_DIR
        return o

    def _info_worker(self, u):
        try:
            with yt_dlp.YoutubeDL(self._base_opts()) as ydl:
                info = ydl.extract_info(u, download=False)
            info["_fs_ok"] = False
            if info.get("is_live") or info.get("live_status") == "is_live":
                try:
                    o = self._base_opts()
                    o["live_from_start"] = True
                    with yt_dlp.YoutubeDL(o) as ydl2:
                        info2 = ydl2.extract_info(u, download=False)
                    info["_fs_ok"] = any(f.get("is_from_start") for f in info2.get("formats") or [])
                except Exception:  # noqa: BLE001
                    pass
            self.q.put(("info", info))
        except Exception as e:  # noqa: BLE001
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
        self.eta.pack(fill="x", pady=(4, 0))
        self.eta.config(text="")
        self.prog["value"] = 0
        self.st.config(text="서버에서 가져오는 중", fg=SUB)
        self.pc.config(text="0%")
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

    def _dl_worker(self, u, folder, fmt, quality):
        """빠른 방법부터 시도하고, 오류가 나면 다음 방법으로 자동 전환한다."""
        try:
            r = engine.run_download(
                u, folder, fmt, quality, FFMPEG_DIR, self.cancel,
                lambda t: self.q.put(("method", t)), lambda d: self.q.put(("dlprog", d)),
                self.resume_idx,
            )
            self.resume_idx = 0
            self.q.put(("done", f"{r['title']} · {fmt.upper()} {quality.split(' ')[0]} (방법 {r['method']})"))
        except engine.Cancelled as e:
            idx = e.args[0] if e.args else 0
            self.resume_idx = idx if idx >= 1 else 0
            self.q.put(("cancelled", None))
        except Exception as e:  # noqa: BLE001
            self.resume_idx = 0
            self.q.put(("error", self._msg(e)))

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
                lambda why: self.q.put(("autostop", why)), done)
            rc, tail = live.run_recording(
                cmd, lambda p: setattr(self, "proc", p), lambda t: self.q.put(("livestat", t))
            )
            has_file = os.path.exists(path) and os.path.getsize(path) > 1024
            if has_file:
                note = "" if (rc == 0 or self.cancel.is_set()) else " (중간에 끊겨 받은 만큼만 저장)"
                self.q.put(("done", f"{info.get('title', '')} · 라이브 녹화{note}"))
            else:
                self.q.put(("error", "녹화하지 못했습니다. " + (tail[-1] if tail else "연결을 확인해 주세요.")))
        except Exception as e:  # noqa: BLE001
            self.q.put(("error", self._msg(e)))
        finally:
            done.set()
            self.proc = None
            live.keep_awake(False)

    def _live_start_worker(self, u, folder, quality):
        """yt-dlp의 기본 방식 그대로 받는다. 멈추면 yt-dlp가 스스로 마무리하고 영상·음성을 합친다."""
        live.keep_awake(True)
        sizes = {}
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
                            lambda why: self.q.put(("autostop", why)), done)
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
            if self.cancel.is_set():
                self.q.put(("error", "중지했지만 파일을 마무리하지 못했습니다. 저장 폴더에 .part 파일이 남아 있습니다."))
            else:
                self.q.put(("error", self._msg(e)))
        finally:
            done.set()
            live.keep_awake(False)

    def stop(self):
        if self.busy:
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
        text = str(e).replace("ERROR: ", "").strip().splitlines()
        text = text[0] if text else "알 수 없는 오류"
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

    def _on_method(self, text):
        self.st.config(text=text, fg=SUB)
        self.eta.config(text="")

    def _on_dlprog(self, d):
        mb = 1048576
        if d["pct"] is not None:
            self.prog["value"] = d["pct"]
            self.pc.config(text=f"{int(d['pct'])}%  ·  {d['done'] / mb:.0f} / {d['total'] / mb:.0f}MB")
        else:
            self.pc.config(text=f"{d['done'] / mb:.0f}MB")
        spd = f"{d['speed'] / mb:.1f}MB/s" if d["speed"] else "속도 계산 중"
        if d["remain"] is not None:
            end = datetime.datetime.now() + datetime.timedelta(seconds=d["remain"])
            day = "" if end.date() == datetime.date.today() else "내일 "
            self.eta.config(text=f"남은 시간 {fmt_secs(d['remain'])}   ·   끝날 시각 {day}{end:%H:%M}   ·   {spd}")
        else:
            self.eta.config(text=f"남은 시간 계산 중   ·   {spd}")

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
        resume = self.resume_idx > 0 and not self.is_live
        self.dl_btn.configure(text="지금부터 녹화" if self.is_live else ("이어받기" if resume else "다시 다운로드"),
                              state="normal")
        if self.is_live:
            self._refresh_start()
        self.eta.config(text="")
        self.st.config(text="멈춤 · 다시 누르면 " + ("이어서 받습니다" if resume else "처음부터 다시 받습니다"), fg=SUB)

    def _on_done(self, label):
        self.busy = False
        self.stop_btn.pack_forget()
        self._prog_reset(100)
        self.pc.config(text="" if self.is_live else "100%")
        if self.is_live:
            self._refresh_start()
        self.st.config(text="저장 완료", fg=OK)
        self.eta.config(text="")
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
        self.eta.config(text="")
        self.st.config(text="실패", fg="#ff8f86")


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
