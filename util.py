"""화면(tkinter)과 상관없는 도우미 모음: 로그 가리기, 진행·남은 시간 계산."""
import re
import time
from collections import deque
from datetime import datetime, timedelta
from urllib.parse import urlsplit

_URL = re.compile(r"https?://[^\s'\"<>]+")
_SECRET = re.compile(r"(?i)\b(cookie|authorization|set-cookie|x-goog-[\w-]+)\b\s*[:=]\s*[^\r\n]+")


def mask_url(u):
    """유튜브가 발급한 긴 인증 주소는 앞부분만 남기고 가린다. 사용자가 넣은 짧은 주소는 그대로."""
    try:
        p = urlsplit(u)
    except ValueError:
        return u[:60] + "…(가림)"
    host = p.netloc.lower()
    risky = ("googlevideo" in host or "manifest" in p.path or len(u) > 140
             or any(k in p.query for k in ("sig=", "signature=", "lsig=", "token=", "key=")))
    if not risky:
        return u
    path = p.path if len(p.path) <= 40 else p.path[:40] + "…"
    return f"{p.scheme}://{p.netloc}{path}?(인증 정보 가림)"


def mask(text):
    text = _SECRET.sub(lambda m: m.group(1) + ": (가림)", str(text))
    return _URL.sub(lambda m: mask_url(m.group(0)), text)


def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


def fmt_eta(sec):
    sec = int(max(sec, 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}시간 {m}분"
    if m:
        return f"{m}분 {s}초"
    return f"{s}초"


def finish_clock(eta_sec, now=None):
    now = now or datetime.now()
    end = now + timedelta(seconds=int(eta_sec))
    days = (end.date() - now.date()).days
    if days == 0:
        return end.strftime("오늘 %H:%M")
    if days == 1:
        return end.strftime("내일 %H:%M")
    return end.strftime("%m/%d %H:%M")


class Tracker:
    """여러 파일(영상+음성)을 합쳐 전체 진행률·속도·남은 시간을 계산한다."""

    WINDOW = 10.0

    def __init__(self):
        self.sizes = {}
        self.totals = {}
        self.fmt_sizes = []
        self.fmt_known = False
        self.samples = deque()
        self.last_total = 0
        self.last_growth = time.time()
        self.t0 = time.time()

    def update(self, d):
        fn = d.get("filename") or d.get("tmpfilename") or "?"
        got = d.get("downloaded_bytes")
        if got is None:
            return
        self.sizes[fn] = got
        tot = d.get("total_bytes") or d.get("total_bytes_estimate")
        if tot:
            self.totals[fn] = tot
        info = d.get("info_dict") or {}
        rf = info.get("requested_formats") or [info]
        sizes = [f.get("filesize") or f.get("filesize_approx") or 0 for f in rf]
        self.fmt_sizes = sizes
        self.fmt_known = bool(sizes) and all(sizes)

    def downloaded(self):
        return sum(self.sizes.values())

    def expected(self):
        if self.fmt_known:
            return sum(self.fmt_sizes)
        known = sum(self.totals.values())
        # 아직 시작하지 않은 파일은 알려진 크기만 더한다
        extra = sum(s for s in self.fmt_sizes[len(self.totals):] if s) if self.fmt_sizes else 0
        return known + extra

    def snapshot(self, now=None):
        now = now or time.time()
        got = self.downloaded()
        if got > self.last_total:
            self.last_growth = now
        self.last_total = got
        self.samples.append((now, got))
        while self.samples and now - self.samples[0][0] > self.WINDOW:
            self.samples.popleft()
        speed = 0.0
        if len(self.samples) >= 2:
            dt = self.samples[-1][0] - self.samples[0][0]
            if dt >= 2:
                speed = max(self.samples[-1][1] - self.samples[0][1], 0) / dt
        exp = self.expected()
        pct = min(got / exp * 100, 100) if exp else 0
        eta = None
        if exp and speed > 0 and exp >= got:
            eta = (exp - got) / speed
        return {"got": got, "expected": exp, "pct": pct, "speed": speed, "eta": eta,
                "stalled": now - self.last_growth}
