"""A small Windows desktop interface for yt-dlp."""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from contextlib import contextmanager
from pathlib import Path
from tkinter import filedialog, ttk
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.cookies import CookieLoadError
from yt_dlp.utils import DownloadCancelled, DownloadError


APP_NAME = "EasyDL"
BG = "#10151f"
PANEL = "#192231"
PANEL_LIGHT = "#202c3e"
TEXT = "#f1f5fb"
MUTED = "#9aa9bc"
ACCENT = "#54d6bb"
ACCENT_DARK = "#173d3a"
ERROR = "#ff8b8b"

VIDEO_FORMATS = {
    "Best available": "bestvideo*+bestaudio/best*",
    "Up to 1080p": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best*",
    "Up to 720p": "bestvideo[height<=720]+bestaudio/best[height<=720]/best*",
    "Up to 480p": "bestvideo[height<=480]+bestaudio/best[height<=480]/best*",
}
AUDIO_FORMAT = "bestaudio/best"
POPULAR_SITES = (
    "youtube", "tiktok", "instagram", "twitch", "vimeo", "reddit", "soundcloud", "twitter",
)
SITE_NAMES = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "twitch": "Twitch",
    "vimeo": "Vimeo",
    "reddit": "Reddit",
    "soundcloud": "SoundCloud",
    "twitter": "X / Twitter",
}
def format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def format_bytes(value: int | float | None) -> str:
    if not value:
        return ""
    size = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{size:.0f} B"
        size /= 1024
    return ""


def estimate_format_size(info: dict, format_spec: str) -> int | None:
    """Estimate the selected format size from extractor metadata, if available."""
    if info.get("_type") in {"playlist", "multi_video"}:
        return None
    try:
        ydl = YoutubeDL({"format": format_spec, "quiet": True, "no_warnings": True})
        formats = info.get("formats") or []
        selected = ydl._select_formats(formats, ydl.format_selector)
        if not selected:
            return None
        fmt = selected[-1]
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        if size is not None:
            return int(size)
        duration = fmt.get("duration") or info.get("duration")
        bitrate = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
        if duration and bitrate:
            return int(duration * bitrate * 125)
    except Exception:
        pass
    return None


class QueueLogger:
    def __init__(self, events: queue.Queue):
        self.events = events

    def debug(self, _message):
        pass

    def info(self, _message):
        pass

    def warning(self, message):
        self.events.put(("warning", str(message)))

    def error(self, message):
        self.events.put(("warning", str(message)))


class EasyDLApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_NAME} — Bố Phú Đẹp Trai")
        self.root.geometry("850x760")
        self.root.minsize(760, 680)
        self.root.configure(bg=BG)

        self.events: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.busy = False
        self.info_text = tk.StringVar(value="Waiting for a complete link…")
        self.media_type_text = tk.StringVar(value="Media type: waiting for a link")
        self.site_text = tk.StringVar(value="")
        self.video_size_text = tk.StringVar(value="Selected quality estimate: check a link first")
        self.audio_size_text = tk.StringVar(value="Audio / MP3 estimate: check a link first")
        self.disk_space_text = tk.StringVar(value="Free space in save folder's drive: checking…")
        self.status_text = tk.StringVar(value="Ready")
        self.url_text = tk.StringVar()
        self.folder_text = tk.StringVar(value=str(Path.home() / "Downloads"))
        self.format_text = tk.StringVar(value="Best available")
        self.playlist_var = tk.BooleanVar(value=False)
        self.url_check_after = None
        self.is_tiktok_photo = False
        self.active_process = None
        self.current_info = None

        self._configure_style()
        self._build_ui()
        self.url_text.trace_add("write", self._on_url_changed)
        self.folder_text.trace_add("write", self._on_folder_changed)
        self.format_combo.bind("<<ComboboxSelected>>", lambda _event: self._update_size_labels())
        self._update_size_labels()
        self.root.after(100, self._poll_events)

    def _configure_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=PANEL_LIGHT, background=PANEL_LIGHT,
                        foreground=TEXT, arrowcolor=TEXT, bordercolor=PANEL_LIGHT,
                        padding=(10, 9))
        style.map("TCombobox", fieldbackground=[("readonly", PANEL_LIGHT)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", PANEL_LIGHT)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("Horizontal.TProgressbar", troughcolor=PANEL_LIGHT,
                        background=ACCENT, bordercolor=PANEL_LIGHT, lightcolor=ACCENT,
                        darkcolor=ACCENT)

    def _label(self, parent, text, *, color=TEXT, size=10, weight="normal"):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Segoe UI", size, weight), anchor="w")

    def _card(self, parent, *, padx=22, pady=18):
        outer = tk.Frame(parent, bg=PANEL, padx=padx, pady=pady,
                         highlightthickness=1, highlightbackground="#263347")
        return outer

    def _button(self, parent, text, command, *, primary=False, width=None):
        background = ACCENT if primary else PANEL_LIGHT
        foreground = "#10221f" if primary else TEXT
        button = tk.Button(parent, text=text, command=command, width=width,
                           bg=background, fg=foreground, activebackground=ACCENT_DARK,
                           activeforeground=TEXT, disabledforeground="#78869a",
                           relief="flat", borderwidth=0, padx=16, pady=10,
                           font=("Segoe UI", 10, "bold"), cursor="hand2")
        return button

    def _build_ui(self):
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        shell = tk.Frame(self.canvas, bg=BG, padx=34, pady=26)
        shell_window = self.canvas.create_window((0, 0), window=shell, anchor="nw")
        shell.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(shell_window, width=event.width))
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        self.canvas.bind_all("<ButtonPress-2>", self._middle_scroll_start, add="+")
        self.canvas.bind_all("<B2-Motion>", self._middle_scroll_move, add="+")
        self.canvas.bind_all("<ButtonRelease-2>", self._middle_scroll_end, add="+")

        header = tk.Frame(shell, bg=BG)
        header.pack(fill="x", pady=(0, 22))
        self._label(header, "EasyDL", size=25, weight="bold").pack(anchor="w")

        link_card = self._card(shell)
        link_card.pack(fill="x", pady=(0, 14))
        self._label(link_card, "Paste a media link", size=12, weight="bold").pack(anchor="w")
        url_row = tk.Frame(link_card, bg=PANEL)
        url_row.pack(fill="x", pady=(12, 6))
        self.url_entry = tk.Entry(url_row, textvariable=self.url_text, bg=PANEL_LIGHT,
                                  fg=TEXT, insertbackground=TEXT, relief="flat",
                                  font=("Segoe UI", 11), highlightthickness=1,
                                  highlightbackground="#344258", highlightcolor=ACCENT)
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=11, padx=(0, 10))
        self.check_button = self._button(url_row, "Check now", self._start_inspect)
        self.check_button.pack(side="right")

        info_card = self._card(shell, padx=22, pady=16)
        info_card.pack(fill="x", pady=(0, 14))
        self._label(info_card, "Link details", size=11, weight="bold").pack(anchor="w")
        self.info_label = tk.Label(info_card, textvariable=self.info_text, bg=PANEL,
                                   fg=MUTED, font=("Segoe UI", 10), anchor="w", justify="left",
                                   wraplength=710)
        self.info_label.pack(fill="x", pady=(9, 0))
        self.media_type_label = tk.Label(info_card, textvariable=self.media_type_text, bg=PANEL,
                                         fg=ACCENT, font=("Segoe UI", 10, "bold"), anchor="w",
                                         justify="left", wraplength=710)
        self.media_type_label.pack(fill="x", pady=(7, 0))
        self.site_label = tk.Label(info_card, textvariable=self.site_text, bg=PANEL,
                                   fg=MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
                                   wraplength=710)
        self.site_label.pack(fill="x", pady=(4, 0))
        self.video_size_label = tk.Label(info_card, textvariable=self.video_size_text, bg=PANEL,
                                         fg=MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
                                         wraplength=710)
        self.video_size_label.pack(fill="x", pady=(8, 0))
        self.audio_size_label = tk.Label(info_card, textvariable=self.audio_size_text, bg=PANEL,
                                         fg=MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
                                         wraplength=710)
        self.audio_size_label.pack(fill="x", pady=(3, 0))
        self.disk_space_label = tk.Label(info_card, textvariable=self.disk_space_text, bg=PANEL,
                                         fg=MUTED, font=("Segoe UI", 9), anchor="w", justify="left",
                                         wraplength=710)
        self.disk_space_label.pack(fill="x", pady=(3, 0))

        options_card = self._card(shell)
        options_card.pack(fill="x", pady=(0, 14))
        self._label(options_card, "Choose quality and save location", size=12, weight="bold").pack(anchor="w")
        self.format_combo = ttk.Combobox(options_card, textvariable=self.format_text,
                                         values=tuple(VIDEO_FORMATS), state="readonly")
        self.format_combo.pack(fill="x")

        self._label(options_card, "Save to", color=MUTED, size=9).pack(anchor="w", pady=(14, 5))
        folder_row = tk.Frame(options_card, bg=PANEL)
        folder_row.pack(fill="x")
        self.folder_entry = tk.Entry(folder_row, textvariable=self.folder_text, bg=PANEL_LIGHT,
                                     fg=TEXT, insertbackground=TEXT, relief="flat",
                                     font=("Segoe UI", 10), highlightthickness=1,
                                     highlightbackground="#344258", highlightcolor=ACCENT)
        self.folder_entry.pack(side="left", fill="x", expand=True, ipady=10, padx=(0, 10))
        self.browse_button = self._button(folder_row, "Browse…", self._browse)
        self.browse_button.pack(side="right")

        self.playlist_check = tk.Checkbutton(options_card,
                                             text="Download the whole playlist when the link is a playlist",
                                             variable=self.playlist_var, bg=PANEL, fg=TEXT,
                                             activebackground=PANEL, activeforeground=TEXT,
                                             selectcolor=PANEL_LIGHT, font=("Segoe UI", 10),
                                             anchor="w")
        self.playlist_check.pack(fill="x", pady=(14, 0))

        progress_card = self._card(shell, padx=22, pady=18)
        progress_card.pack(fill="x", pady=(0, 14))
        top_status = tk.Frame(progress_card, bg=PANEL)
        top_status.pack(fill="x")
        self._label(top_status, "3. Download", size=12, weight="bold").pack(side="left")
        self.status_label = tk.Label(top_status, textvariable=self.status_text, bg=PANEL,
                                     fg=MUTED, font=("Segoe UI", 9), anchor="e")
        self.status_label.pack(side="right")
        self.progress = ttk.Progressbar(progress_card, mode="determinate", maximum=100,
                                        style="Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(13, 7))
        self.details_label = tk.Label(progress_card, text="", bg=PANEL, fg=MUTED,
                                      font=("Segoe UI", 9), anchor="w")
        self.details_label.pack(fill="x")

        actions = tk.Frame(shell, bg=BG)
        actions.pack(fill="x", pady=(3, 8))
        self.video_button = self._button(actions, "Download video", self._start_video_download,
                                         primary=True, width=19)
        self.video_button.pack(side="left")
        self.mp3_button = self._button(actions, "Download MP3", self._start_mp3_download, width=17)
        self.mp3_button.pack(side="left", padx=(10, 0))
        self.photo_button = self._button(actions, "Download photos",
                                         self._start_photo_download, width=17)
        self.photo_button.pack(side="left", padx=(10, 0))
        self.cancel_button = self._button(actions, "Cancel", self._cancel_download)
        self.cancel_button.pack(side="left", padx=(10, 0))
        self.cancel_button.configure(state="disabled")
        self.photo_button.configure(state="disabled")

    def _on_mousewheel(self, event):
        if event.delta:
            units = -int(event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
            self.canvas.yview_scroll(units, "units")

    def _middle_scroll_start(self, event):
        x = event.x_root - self.canvas.winfo_rootx()
        y = event.y_root - self.canvas.winfo_rooty()
        self.canvas.scan_mark(x, y)
        self.canvas.configure(cursor="fleur")

    def _middle_scroll_move(self, event):
        x = event.x_root - self.canvas.winfo_rootx()
        y = event.y_root - self.canvas.winfo_rooty()
        self.canvas.scan_dragto(x, y, gain=2)

    def _middle_scroll_end(self, _event):
        self.canvas.configure(cursor="")

    def _browse(self):
        folder = filedialog.askdirectory(initialdir=self.folder_text.get() or str(Path.home()))
        if folder:
            self.folder_text.set(folder)

    def _on_folder_changed(self, *_):
        self._update_size_labels()

    def _update_size_labels(self):
        info = self.current_info
        if not info:
            self.video_size_text.set("Selected quality estimate: check a link first")
            self.audio_size_text.set("Audio / MP3 estimate: check a link first")
        elif info.get("_type") in {"playlist", "multi_video"}:
            self.video_size_text.set("Selected quality estimate: varies across playlist items")
            self.audio_size_text.set("Audio / MP3 estimate: varies across playlist items")
        else:
            video_size = estimate_format_size(info, VIDEO_FORMATS[self.format_text.get()])
            audio_size = estimate_format_size(info, AUDIO_FORMAT)
            self.video_size_text.set(
                "Selected quality estimate: " + (f"~{format_bytes(video_size)}" if video_size is not None else "unavailable from site"))
            self.audio_size_text.set(
                "Audio / MP3 estimate: " + (f"~{format_bytes(audio_size)}" if audio_size is not None else "unavailable from site"))

        try:
            save_path = Path(self.folder_text.get()).expanduser()
            probe = save_path
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            free_space = shutil.disk_usage(probe).free
            self.disk_space_text.set(f"Free space in save folder's drive: {format_bytes(free_space)}")
        except (OSError, ValueError):
            self.disk_space_text.set("Free space in save folder's drive: unavailable")

    def _options(self, output_kind="video"):
        folder = Path(self.folder_text.get()).expanduser()
        output = str(folder / "%(title).200s [%(id)s].%(ext)s")
        selected = self.format_text.get() if output_kind == "video" else "Audio only (MP3)"
        options = {
            "format": VIDEO_FORMATS[selected] if selected in VIDEO_FORMATS else AUDIO_FORMAT,
            "outtmpl": output,
            "noplaylist": not self.playlist_var.get(),
            "quiet": True,
            "no_warnings": False,
            "logger": QueueLogger(self.events),
        }
        if selected == "Audio only (MP3)":
            options["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }]
        return options

    def _on_url_changed(self, *_):
        if self.url_check_after is not None:
            self.root.after_cancel(self.url_check_after)
            self.url_check_after = None
        if self.busy:
            return
        self.is_tiktok_photo = False
        self.video_button.configure(state="normal")
        self.mp3_button.configure(state="normal")
        self.photo_button.configure(state="disabled")
        self._set_status("Ready")
        self.details_label.configure(text="")
        self.info_text.set("Waiting for a complete link…")
        self.media_type_text.set("Media type: checking automatically after you finish entering the link")
        self.site_text.set("")
        self.current_info = None
        self._update_size_labels()
        parsed = urlsplit(self.url_text.get().strip())
        hostname = (parsed.hostname or "").lower()
        if ((hostname == "tiktok.com" or hostname.endswith(".tiktok.com"))
                and "/photo/" in parsed.path.lower()):
            self.is_tiktok_photo = True
            self.info_text.set("TikTok photo/slideshow post")
            self.media_type_text.set("Link type: photo/slideshow · this post may have a separate sound track")
            self.site_text.set("Use Download photos for the images or Download MP3 for the soundtrack.")
            self.video_size_text.set("Photo slideshow size: varies with the number and size of images")
            self.audio_size_text.set("Soundtrack size: known after TikTok provides the audio")
            self._set_status("TikTok photo post detected")
            self.video_button.configure(state="disabled")
            self.mp3_button.configure(state="normal")
            self.photo_button.configure(state="normal")
            self.details_label.configure(text="")
            return
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            self.url_check_after = self.root.after(900, self._auto_inspect)

    def _auto_inspect(self):
        self.url_check_after = None
        if not self.busy:
            self._start_inspect()

    def _start_inspect(self):
        if self.url_check_after is not None:
            self.root.after_cancel(self.url_check_after)
            self.url_check_after = None
        if self.busy:
            return
        if self.is_tiktok_photo:
            self._set_status("TikTok photo post detected — download photos or audio below")
            return
        url = self.url_text.get().strip()
        if not url:
            self._set_status("Paste a link first", error=True)
            self.url_entry.focus_set()
            return
        self.cancel_event.clear()
        self._begin("Checking link…")
        options = self._options("video")
        threading.Thread(target=self._inspect_worker, args=(url, options), daemon=True).start()

    @staticmethod
    def _needs_browser_session(message: str) -> bool:
        message = message.lower()
        return any(hint in message for hint in (
            "account authentication is required", "login required",
            "log in to", "sign in to", "login is required",
        ))

    @contextmanager
    def _extract_for_link(self, url: str, options: dict):
        auth_error = None
        for browser in (None, "firefox", "brave", "edge", "chrome"):
            if self.cancel_event.is_set():
                raise DownloadCancelled()
            attempt_options = options if browser is None else {
                **options, "cookiesfrombrowser": (browser,),
            }
            with YoutubeDL(attempt_options) as ydl:
                try:
                    info = ydl.extract_info(url, download=False)
                except (CookieLoadError, DownloadError, OSError) as exc:
                    if isinstance(exc, DownloadCancelled):
                        raise
                    if browser is None:
                        if not self._needs_browser_session(str(exc)):
                            raise
                        auth_error = exc
                        self.events.put(("status", ("Checking browser sessions…", "")))
                    continue
                yield ydl, info
                return
        raise auth_error

    def _inspect_worker(self, url: str, options: dict):
        try:
            with self._extract_for_link(url, options) as (_, info):
                self.events.put(("metadata", info))
            self.events.put(("inspection_done", None))
        except DownloadCancelled:
            self.events.put(("cancelled", None))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _start_video_download(self):
        self._start_download("video")

    def _start_mp3_download(self):
        self._start_download("mp3")

    def _start_photo_download(self):
        self._start_download("photos")

    def _start_download(self, output_kind):
        if self.busy:
            return
        if output_kind == "video" and self.is_tiktok_photo:
            self._set_status("This is a photo slideshow, not a video", error=True)
            return
        if output_kind == "photos" and not self.is_tiktok_photo:
            return
        if self.is_tiktok_photo and output_kind == "mp3":
            output_kind = "tiktok_mp3"
        if self.url_check_after is not None:
            self.root.after_cancel(self.url_check_after)
            self.url_check_after = None
        url = self.url_text.get().strip()
        if not url:
            self._set_status("Paste a link first", error=True)
            self.url_entry.focus_set()
            return
        folder = Path(self.folder_text.get()).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._set_status(f"Can't use that folder: {exc}", error=True)
            return
        self.cancel_event.clear()
        self.progress["value"] = 0
        self.details_label.configure(text="")
        label = {"mp3": "MP3", "tiktok_mp3": "TikTok soundtrack MP3",
                 "photos": "photos"}.get(output_kind, "video")
        if output_kind == "tiktok_mp3":
            parsed = urlsplit(url)
            url = parsed._replace(path=parsed.path.replace("/photo/", "/video/", 1)).geturl()
            output_kind = "mp3"
        options = None
        if output_kind != "photos":
            options = self._options(output_kind)
            options["progress_hooks"] = [self._progress_hook]
        self._begin(f"Preparing {label} download…")
        if output_kind == "photos":
            args = (url, output_kind, str(folder))
            worker = self._download_photo_worker
        else:
            args = (url, output_kind, options)
            worker = self._download_worker
        threading.Thread(target=worker, args=args, daemon=True).start()

    def _download_worker(self, url: str, output_kind: str, options: dict):
        try:
            with self._extract_for_link(url, options) as (ydl, info):
                self.events.put(("metadata", info))
                if self.cancel_event.is_set():
                    raise DownloadCancelled()
                ydl.process_ie_result(info, download=True)
            self.events.put(("complete", None))
        except DownloadCancelled:
            self.events.put(("cancelled", None))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _download_photo_worker(self, url: str, _output_kind: str, folder: str):
        try:
            if getattr(sys, "frozen", False):
                command = [sys.executable, "--gallery-dl-helper"]
            else:
                command = [sys.executable, "-m", "gallery_dl"]
            command.extend((
                "--directory", folder,
                "--no-input", "--option", "extractor.tiktok.audio=false",
            ))
            command.append(url)
            self.events.put(("pulse_start", None))
            self.active_process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if self.cancel_event.is_set():
                self.active_process.terminate()
            last_output = ""
            for line in self.active_process.stdout:
                if line.strip():
                    last_output = line.strip()
                    self.events.put(("status", ("Downloading photos…", last_output[:240])))
            return_code = self.active_process.wait()
            self.active_process = None
            if self.cancel_event.is_set():
                self.events.put(("cancelled", None))
            elif return_code:
                raise RuntimeError(last_output or f"gallery-dl exited with code {return_code}")
            else:
                self.events.put(("complete", None))
        except Exception as exc:
            self.active_process = None
            self.events.put(("error", str(exc)))

    def _progress_hook(self, data):
        if self.cancel_event.is_set():
            raise DownloadCancelled()
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            downloaded = data.get("downloaded_bytes", 0)
            percent = min(100, downloaded * 100 / total) if total else None
            details = []
            if downloaded:
                details.append(format_bytes(downloaded))
            if data.get("speed"):
                details.append(f"{format_bytes(data['speed'])}/s")
            if data.get("eta") is not None:
                details.append(f"{int(data['eta'])} sec left")
            self.events.put(("progress", (percent, " · ".join(details))))
        elif status == "finished":
            self.events.put(("status", ("Finishing up…", "")))

    def _cancel_download(self):
        self.cancel_event.set()
        if self.active_process and self.active_process.poll() is None:
            self.active_process.terminate()
        self._set_status("Stopping after the current download chunk…")

    def _begin(self, status: str):
        self.busy = True
        self.status_text.set(status)
        self.status_label.configure(fg=MUTED)
        self.check_button.configure(state="disabled")
        self.video_button.configure(state="disabled")
        self.mp3_button.configure(state="disabled")
        self.photo_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.browse_button.configure(state="disabled")
        self.url_entry.configure(state="disabled")
        self.folder_entry.configure(state="disabled")
        self.format_combo.configure(state="disabled")
        self.playlist_check.configure(state="disabled")

    def _finish(self):
        self.busy = False
        self.check_button.configure(state="normal")
        self.video_button.configure(state="disabled" if self.is_tiktok_photo else "normal")
        self.mp3_button.configure(state="normal")
        self.photo_button.configure(state="normal" if self.is_tiktok_photo else "disabled")
        self.cancel_button.configure(state="disabled")
        self.browse_button.configure(state="normal")
        self.url_entry.configure(state="normal")
        self.folder_entry.configure(state="normal")
        self.format_combo.configure(state="readonly")
        self.playlist_check.configure(state="normal")

    def _set_status(self, text: str, *, error=False):
        self.status_text.set(text)
        self.status_label.configure(fg=ERROR if error else MUTED)

    def _show_metadata(self, info):
        if not isinstance(info, dict):
            return
        self.current_info = info
        self._update_size_labels()
        title = info.get("title") or info.get("id") or "Media link"
        duration = format_duration(info.get("duration"))
        count = info.get("playlist_count")
        if info.get("_type") == "playlist" or count:
            suffix = f" · {count} items" if count else " · playlist"
            self.media_type_text.set("Media type: playlist; items may contain video, audio, or both")
        else:
            suffix = f" · {duration}" if duration else ""
            formats = info.get("formats") or []
            has_video = any(item.get("vcodec") not in (None, "none") for item in formats)
            has_audio = any(item.get("acodec") not in (None, "none") for item in formats)
            if not formats:
                has_video = info.get("vcodec") not in (None, "none")
                has_audio = info.get("acodec") not in (None, "none")
            if has_video and has_audio:
                self.media_type_text.set("Media type: video + audio · choose a video download or save audio as MP3")
            elif has_video:
                self.media_type_text.set("Media type: video · choose a video download; MP3 may need a separate audio stream")
            elif has_audio:
                self.media_type_text.set("Media type: audio · use Download MP3 to convert it")
            else:
                self.media_type_text.set("Media type: yt-dlp could not identify it yet; choose a download option to try")
        site = str(info.get("extractor") or info.get("extractor_key") or "")
        site_id = site.partition(":")[0].lower().removesuffix("ie")
        detected_site = next((key for key in POPULAR_SITES if site_id.startswith(key)), None)
        if site_id and site_id != "generic":
            name = SITE_NAMES.get(detected_site, site.replace("IE", "").replace("_", " "))
            self.site_text.set(f"Website: {name} · recognized by yt-dlp")
        else:
            host = urlsplit(self.url_text.get().strip()).hostname or "this link"
            self.site_text.set(f"Website: {host} · generic detection only; support is not guaranteed")
        self.info_text.set(f"{title}{suffix}")

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "metadata":
                    self._show_metadata(payload)
                elif kind == "progress":
                    percent, details = payload
                    if percent is not None:
                        self.progress["value"] = percent
                        self._set_status(f"Downloading… {percent:.1f}%")
                    else:
                        self._set_status("Downloading…")
                    self.details_label.configure(text=details)
                elif kind == "status":
                    self._set_status(payload[0])
                    self.details_label.configure(text=payload[1])
                elif kind == "pulse_start":
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(12)
                elif kind == "warning":
                    self.details_label.configure(text=payload[:240])
                elif kind == "inspection_done":
                    self._finish()
                    self._set_status("Link checked")
                elif kind == "complete":
                    self._finish()
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self.progress["value"] = 100
                    self._set_status("Download complete")
                    self.details_label.configure(text=self.folder_text.get())
                elif kind == "cancelled":
                    self._finish()
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self._set_status("Download cancelled")
                elif kind == "error":
                    self._finish()
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    visible_error = payload[:220]
                    self._set_status("Download failed — see link details", error=True)
                    self.info_text.set("The download could not be completed")
                    self.media_type_text.set(f"Error: {visible_error}")
                    self.site_text.set("For more details, check the Download status below.")
                    self.details_label.configure(text=payload[:500])
                    if self._needs_browser_session(payload):
                        self.info_text.set("This site requires a signed-in session")
                        self.media_type_text.set("Sign in and open this link in your browser, then try again.")
                        self.site_text.set("EasyDL could not use a signed-in browser session for this link.")
                    if self.media_type_text.get().startswith(("Media type: waiting", "Media type: checking")):
                        self.media_type_text.set("Media type: unavailable — yt-dlp couldn't inspect this link")
                        self.site_text.set("Website: no site extractor recognized the link")
                    if "Unsupported URL" in payload:
                        self.info_text.set("yt-dlp could not match this link to a supported extractor")
                        self.media_type_text.set("Media type: unknown · this exact link format is unsupported")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)


def main():
    root = tk.Tk()
    EasyDLApp(root)
    root.mainloop()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--gallery-dl-helper"]:
        from gallery_dl_launcher import main as gallery_dl_main

        del sys.argv[1]
        raise SystemExit(gallery_dl_main())
    main()
