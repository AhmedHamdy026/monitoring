import base64
import ctypes
import json
import os
import queue
import smtplib
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
import re
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from tkinter import filedialog, messagebox
import tkinter as tk
from tkinter import ttk


APP_DIR = Path(__file__).resolve().parent
USER_HOME = Path(os.environ.get("USERPROFILE") or Path.home())
DOCUMENTS_DIR = USER_HOME / "Documents" / "InternalNetworkMonitor"
APPDATA_DIR = Path(os.environ.get("APPDATA", APP_DIR)) / "InternalNetworkMonitor"
LOCALAPPDATA_DIR = Path(os.environ.get("LOCALAPPDATA", USER_HOME / "AppData" / "Local")) / "InternalNetworkMonitor"
LOCAL_CONFIG_PATH = APP_DIR / "network_monitor_config.json"
DOCUMENTS_CONFIG_PATH = DOCUMENTS_DIR / "network_monitor_config.json"
APPDATA_CONFIG_PATH = APPDATA_DIR / "network_monitor_config.json"
LOCALAPPDATA_CONFIG_PATH = LOCALAPPDATA_DIR / "network_monitor_config.json"
CONFIG_PATH = LOCAL_CONFIG_PATH
LOG_DIR = APP_DIR / "logs"
CRASH_LOG_PATH = LOG_DIR / "crash.log"

APP_BG = "#eef3f8"
PANEL_BG = "#ffffff"
TEXT = "#172033"
MUTED = "#64748b"
LINE = "#d8e0ea"
BLUE = "#2563eb"
BLUE_DARK = "#1d4ed8"
GREEN = "#12805c"
GREEN_BG = "#e9f8f1"
RED = "#c9372c"
RED_BG = "#fdeceb"
AMBER = "#b7791f"
AMBER_BG = "#fff7df"
GRAY = "#7b8794"
GRAY_BG = "#eef2f7"
DARK = "#111827"


def default_config():
    return {
        "settings": {
            "poll_interval_seconds": 5,
            "ping_timeout_ms": 1000,
            "offline_after_failures": 4,
            "alert_on_first_offline": True,
            "email": {
                "smtp_host": "",
                "smtp_port": 587,
                "smtp_username": "",
                "smtp_password": "",
                "from_email": "",
                "use_tls": True,
            },
            "whatsapp": {
                "provider": "webhook",
                "webhook_url": "",
                "twilio_account_sid": "",
                "twilio_auth_token": "",
                "twilio_from": "whatsapp:+14155238886",
            },
            "telegram": {
                "bot_token": "",
            },
        },
        "devices": [],
    }


def unique_paths(*paths):
    seen = set()
    result = []
    for path in paths:
        resolved = str(path)
        if resolved not in seen:
            seen.add(resolved)
            result.append(path)
    return result


def normalize_config(config):
    base = default_config()
    base["settings"].update(config.get("settings", {}))
    base["settings"]["email"].update(config.get("settings", {}).get("email", {}))
    base["settings"]["whatsapp"].update(config.get("settings", {}).get("whatsapp", {}))
    base["settings"]["telegram"].update(config.get("settings", {}).get("telegram", {}))
    base["devices"] = config.get("devices", [])

    for device in base["devices"]:
        device.setdefault("id", str(uuid.uuid4()))
        device.setdefault("enabled", True)
        device.setdefault("name", "")
        device.setdefault("ip", "")
        device.setdefault("sound_path", "")
        device.setdefault("online_sound_path", "")
        device.setdefault("notify_email", False)
        device.setdefault("email_to", "")
        device.setdefault("notify_whatsapp", False)
        device.setdefault("whatsapp_to", "")
        device.setdefault("notify_telegram", False)
        device.setdefault("telegram_chat_id", "")

    return base


def load_config():
    global CONFIG_PATH

    for path in unique_paths(
        LOCAL_CONFIG_PATH,
        DOCUMENTS_CONFIG_PATH,
        LOCALAPPDATA_CONFIG_PATH,
        APPDATA_CONFIG_PATH,
    ):
        if not path.exists():
            continue
        try:
            with path.open("r", encoding="utf-8") as handle:
                config = json.load(handle)
            CONFIG_PATH = path
            return normalize_config(config)
        except (OSError, json.JSONDecodeError):
            continue

    CONFIG_PATH = LOCAL_CONFIG_PATH
    return default_config()


def save_config(config):
    global CONFIG_PATH

    payload = json.dumps(config, indent=2)
    errors = []
    for path in unique_paths(
        CONFIG_PATH,
        DOCUMENTS_CONFIG_PATH,
        LOCALAPPDATA_CONFIG_PATH,
        APPDATA_CONFIG_PATH,
        LOCAL_CONFIG_PATH,
    ):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(str(path), "w", encoding="utf-8") as handle:
                handle.write(payload)
            CONFIG_PATH = path
            return
        except OSError as exc:
            errors.append(f"{path}: {exc}")

    raise OSError("Could not save config. Tried: " + " | ".join(errors))


def get_log_dir():
    global LOG_DIR, CRASH_LOG_PATH

    for directory in unique_paths(
        LOG_DIR,
        APP_DIR / "logs",
        DOCUMENTS_DIR / "logs",
        LOCALAPPDATA_DIR / "logs",
        APPDATA_DIR / "logs",
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            LOG_DIR = directory
            CRASH_LOG_PATH = LOG_DIR / "crash.log"
            return LOG_DIR
        except OSError:
            continue
    return LOG_DIR


def write_crash_log(exc_type, exc_value, exc_traceback):
    try:
        log_dir = get_log_dir()
        crash_log_path = log_dir / "crash.log"
        with crash_log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n[{now_text()}] Unhandled error\n")
            traceback.print_exception(exc_type, exc_value, exc_traceback, file=handle)
    except OSError:
        pass


def install_exception_logging():
    def handle_exception(exc_type, exc_value, exc_traceback):
        write_crash_log(exc_type, exc_value, exc_traceback)
        try:
            messagebox.showerror(
                "Network Monitor error",
                f"{exc_value}\n\nDetails saved in:\n{CRASH_LOG_PATH}",
            )
        except tk.TclError:
            pass

    def handle_thread_exception(args):
        write_crash_log(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = handle_exception
    if hasattr(threading, "excepthook"):
        threading.excepthook = handle_thread_exception


def ping_ip(ip, timeout_ms):
    if not ip:
        return False

    timeout_ms = max(200, int(timeout_ms or 1000))
    if os.name == "nt":
        command = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    else:
        timeout_seconds = max(1, round(timeout_ms / 1000))
        command = ["ping", "-c", "1", "-W", str(timeout_seconds), ip]

    try:
        completed = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=max(2, timeout_ms / 1000 + 1),
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        return completed.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def truthy(value):
    return bool(value) and str(value).lower() not in {"0", "false", "no"}


@dataclass
class RuntimeStatus:
    online: bool | None = None
    last_change: str = ""
    last_check: str = ""
    alerts: int = 0
    failed_checks: int = 0
    checking: bool = False
    errors: list[str] = field(default_factory=list)


class NetworkMonitorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Internal Network Monitor")
        self.geometry("1120x720")
        self.minsize(980, 620)
        self.configure(bg=APP_BG)

        self.config_data = load_config()
        self.runtime = {}
        self.result_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.monitor_thread = None
        self.selected_device_id = None
        self.sound_lock = threading.Lock()
        self.mci_lock = threading.Lock()
        self.active_sound_controls = {}
        self.offline_alert_devices = {}
        self.offline_cycle_thread = None
        self.offline_cycle_stop_event = threading.Event()

        self._build_vars()
        self._configure_styles()
        self._build_ui()
        self._load_settings_to_vars()
        self._refresh_tree()
        self.after(250, self._process_results)
        self.after(1000, self._auto_start_monitoring)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def report_callback_exception(self, exc_type, exc_value, exc_traceback):
        write_crash_log(exc_type, exc_value, exc_traceback)
        messagebox.showerror(
            "Network Monitor error",
            f"{exc_value}\n\nDetails saved in:\n{CRASH_LOG_PATH}",
        )

    def _auto_start_monitoring(self):
        try:
            self.start_monitoring()
        except Exception as exc:  # noqa: BLE001
            self._log(f"Auto start failed: {exc}")
            write_crash_log(type(exc), exc, exc.__traceback__)

    def _build_vars(self):
        self.device_enabled_var = tk.BooleanVar(value=True)
        self.device_name_var = tk.StringVar()
        self.device_ip_var = tk.StringVar()
        self.device_sound_var = tk.StringVar()
        self.device_online_sound_var = tk.StringVar()
        self.device_email_enabled_var = tk.BooleanVar(value=False)
        self.device_email_to_var = tk.StringVar()
        self.device_whatsapp_enabled_var = tk.BooleanVar(value=False)
        self.device_whatsapp_to_var = tk.StringVar()
        self.device_telegram_enabled_var = tk.BooleanVar(value=False)
        self.device_telegram_chat_id_var = tk.StringVar()

        self.poll_interval_var = tk.StringVar()
        self.ping_timeout_var = tk.StringVar()
        self.offline_after_failures_var = tk.StringVar()
        self.alert_first_offline_var = tk.BooleanVar(value=True)

        self.smtp_host_var = tk.StringVar()
        self.smtp_port_var = tk.StringVar()
        self.smtp_user_var = tk.StringVar()
        self.smtp_password_var = tk.StringVar()
        self.smtp_from_var = tk.StringVar()
        self.smtp_tls_var = tk.BooleanVar(value=True)

        self.whatsapp_provider_var = tk.StringVar(value="webhook")
        self.webhook_url_var = tk.StringVar()
        self.twilio_sid_var = tk.StringVar()
        self.twilio_token_var = tk.StringVar()
        self.twilio_from_var = tk.StringVar()
        self.telegram_bot_token_var = tk.StringVar()

        self.summary_var = tk.StringVar(value="Idle")
        self.online_count_var = tk.StringVar(value="Online: 0")
        self.offline_count_var = tk.StringVar(value="Offline: 0")
        self.running_state_var = tk.StringVar(value="Idle")

    def _configure_styles(self):
        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass

        default_font = ("Segoe UI", 10)
        heading_font = ("Segoe UI Semibold", 10)
        title_font = ("Segoe UI Semibold", 16)

        self.style.configure(".", font=default_font, background=APP_BG, foreground=TEXT)
        self.style.configure("TFrame", background=APP_BG)
        self.style.configure("Panel.TFrame", background=PANEL_BG, relief="flat", borderwidth=0)
        self.style.configure("LogPanel.TFrame", background=DARK, relief="flat", borderwidth=0)
        self.style.configure("Toolbar.TFrame", background=PANEL_BG)
        self.style.configure("TLabel", background=APP_BG, foreground=TEXT)
        self.style.configure("Title.TLabel", background=PANEL_BG, foreground=TEXT, font=title_font)
        self.style.configure("Muted.TLabel", background=PANEL_BG, foreground=MUTED)
        self.style.configure(
            "PanelTitle.TLabel",
            background=PANEL_BG,
            foreground=TEXT,
            font=("Segoe UI Semibold", 11),
        )
        self.style.configure(
            "LogTitle.TLabel",
            background=DARK,
            foreground="#f8fafc",
            font=("Segoe UI Semibold", 10),
        )
        self.style.configure(
            "LogMuted.TLabel",
            background=DARK,
            foreground="#94a3b8",
            font=("Segoe UI", 9),
        )
        self.style.configure(
            "State.TLabel",
            background=GRAY_BG,
            foreground=TEXT,
            padding=(12, 5),
            font=heading_font,
        )
        self.style.configure(
            "OnlineBadge.TLabel",
            background=GREEN_BG,
            foreground=GREEN,
            padding=(12, 5),
            font=heading_font,
        )
        self.style.configure(
            "OfflineBadge.TLabel",
            background=RED_BG,
            foreground=RED,
            padding=(12, 5),
            font=heading_font,
        )
        self.style.configure("TButton", padding=(10, 5), font=heading_font)
        self.style.configure("Accent.TButton", padding=(12, 6), font=heading_font)
        self.style.configure(
            "Treeview",
            background=PANEL_BG,
            fieldbackground=PANEL_BG,
            foreground=TEXT,
            rowheight=32,
            bordercolor=LINE,
            lightcolor=LINE,
            darkcolor=LINE,
        )
        self.style.configure(
            "Treeview.Heading",
            background="#e8eef6",
            foreground=TEXT,
            font=heading_font,
            padding=(6, 7),
        )
        self.style.map("Treeview", background=[("selected", "#cfe3ff")])
        self.style.configure("TNotebook", background=APP_BG, borderwidth=0)
        self.style.configure("TNotebook.Tab", padding=(12, 7), font=heading_font)
        self.style.configure("TEntry", padding=(6, 4))

    def _button_colors(self, variant):
        colors = {
            "primary": (BLUE, "#ffffff", BLUE_DARK),
            "success": (GREEN, "#ffffff", "#0f6b4f"),
            "danger": (RED, "#ffffff", "#a92f26"),
            "warning": (AMBER, "#ffffff", "#9a651b"),
            "dark": (DARK, "#ffffff", "#0b1220"),
            "light": ("#e8eef6", TEXT, "#dbe5f0"),
            "ghost": (PANEL_BG, TEXT, "#edf2f7"),
        }
        return colors.get(variant, colors["light"])

    def _make_button(self, parent, text, command, variant="light", width=0):
        bg, fg, active_bg = self._button_colors(variant)
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=14,
            pady=8,
            width=width,
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
            highlightthickness=0,
        )
        button.bind("<Enter>", lambda _event: button.configure(bg=active_bg))
        button.bind("<Leave>", lambda _event: button.configure(bg=bg))
        return button

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(self, padding=(14, 12, 14, 10), style="Toolbar.TFrame")
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.columnconfigure(9, weight=1)

        title_box = ttk.Frame(toolbar, style="Toolbar.TFrame")
        title_box.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))
        ttk.Label(title_box, text="Internal Network Monitor", style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            title_box,
            text="Live ping monitoring with per-device alerts",
            style="Muted.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        badge_box = ttk.Frame(toolbar, style="Toolbar.TFrame")
        badge_box.grid(row=0, column=9, sticky="e", pady=(0, 10))
        ttk.Label(badge_box, textvariable=self.running_state_var, style="State.TLabel").grid(
            row=0, column=0, padx=(0, 8)
        )
        ttk.Label(badge_box, textvariable=self.online_count_var, style="OnlineBadge.TLabel").grid(
            row=0, column=1, padx=(0, 8)
        )
        ttk.Label(
            badge_box, textvariable=self.offline_count_var, style="OfflineBadge.TLabel"
        ).grid(row=0, column=2)

        self.start_button = self._make_button(toolbar, "Start Scan", self.start_monitoring, "success")
        self.start_button.grid(row=1, column=0, padx=(0, 6), sticky="ew")
        self.stop_button = self._make_button(toolbar, "Stop", self.stop_monitoring, "danger")
        self.stop_button.configure(state="disabled", disabledforeground="#fee2e2")
        self.stop_button.grid(row=1, column=1, padx=(0, 8), sticky="ew")
        self._make_button(toolbar, "Check Now", self.check_now, "primary").grid(
            row=1, column=2, padx=(0, 8), sticky="ew"
        )
        self._make_button(toolbar, "Save", self.save_all, "dark").grid(
            row=1, column=3, padx=(0, 8), sticky="ew"
        )
        self._make_button(toolbar, "Test Email", self.test_email, "light").grid(
            row=1, column=4, padx=(0, 6), sticky="ew"
        )
        self._make_button(toolbar, "Test WhatsApp", self.test_whatsapp, "light").grid(
            row=1, column=5, padx=(0, 8), sticky="ew"
        )
        self._make_button(toolbar, "Test Telegram", self.test_telegram, "light").grid(
            row=1, column=6, padx=(0, 6), sticky="ew"
        )
        self._make_button(toolbar, "Config", self.open_config_folder, "ghost").grid(
            row=1, column=7, padx=(0, 6), sticky="ew"
        )
        self._make_button(toolbar, "Logs", self.open_logs_folder, "ghost").grid(
            row=1, column=8, padx=(0, 6), sticky="ew"
        )

        ttk.Label(toolbar, textvariable=self.summary_var, style="Muted.TLabel").grid(
            row=1, column=9, sticky="e"
        )

        main = ttk.PanedWindow(self, orient="horizontal")
        main.grid(row=1, column=0, sticky="nsew", padx=12, pady=(4, 12))

        left = ttk.Frame(main, style="Panel.TFrame", padding=10)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        main.add(left, weight=3)

        device_header = ttk.Frame(left, style="Panel.TFrame")
        device_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        device_header.columnconfigure(0, weight=1)
        ttk.Label(device_header, text="Devices", style="PanelTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            device_header,
            text="Live status with visual online/offline indicators",
            style="Muted.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        columns = (
            "indicator",
            "enabled",
            "name",
            "ip",
            "status",
            "last_check",
            "last_change",
            "alerts",
        )
        self.tree = ttk.Treeview(left, columns=columns, show="headings", height=18)
        headings = {
            "indicator": "",
            "enabled": "On",
            "name": "Device",
            "ip": "IP",
            "status": "Status",
            "last_check": "Last Check",
            "last_change": "Last Change",
            "alerts": "Alerts",
        }
        widths = {
            "indicator": 42,
            "enabled": 44,
            "name": 160,
            "ip": 120,
            "status": 90,
            "last_check": 145,
            "last_change": 145,
            "alerts": 60,
        }
        for col in columns:
            self.tree.heading(col, text=headings[col])
            self.tree.column(col, width=widths[col], anchor="center")
        self.tree.column("name", anchor="w")
        self.tree.tag_configure("online", background=GREEN_BG, foreground=GREEN)
        self.tree.tag_configure("offline", background=RED_BG, foreground=RED)
        self.tree.tag_configure("checking", background=AMBER_BG, foreground=AMBER)
        self.tree.tag_configure("unknown", background=GRAY_BG, foreground=GRAY)
        self.tree.tag_configure("disabled", background="#f3f4f6", foreground=GRAY)
        self.tree.grid(row=1, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        scrollbar = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)

        log_panel = ttk.Frame(left, style="LogPanel.TFrame", padding=10)
        log_panel.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        log_panel.columnconfigure(0, weight=1)
        log_header = ttk.Frame(log_panel, style="LogPanel.TFrame")
        log_header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        log_header.columnconfigure(0, weight=1)
        ttk.Label(log_header, text="Activity Logs", style="LogTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            log_header,
            text="Saved daily with full date and time",
            style="LogMuted.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))
        log_actions = ttk.Frame(log_header, style="LogPanel.TFrame")
        log_actions.grid(row=0, column=1, rowspan=2, sticky="e")
        self._make_button(log_actions, "Open Logs", self.open_logs_folder, "light").grid(
            row=0, column=0, padx=(0, 6)
        )
        self._make_button(log_actions, "Clear View", self.clear_log_view, "ghost").grid(
            row=0, column=1
        )

        self.log_box = tk.Text(
            log_panel,
            height=8,
            wrap="word",
            state="disabled",
            bg=DARK,
            fg="#dce7f7",
            insertbackground="#dce7f7",
            relief="flat",
            padx=10,
            pady=8,
            font=("Consolas", 9),
        )
        self.log_box.grid(row=1, column=0, sticky="ew")

        right = ttk.Notebook(main)
        main.add(right, weight=2)

        device_tab = ttk.Frame(right, padding=12)
        settings_tab = ttk.Frame(right, padding=12)
        email_tab = ttk.Frame(right, padding=12)
        whatsapp_tab = ttk.Frame(right, padding=12)
        telegram_tab = ttk.Frame(right, padding=12)
        right.add(device_tab, text="Device")
        right.add(settings_tab, text="Monitor")
        right.add(email_tab, text="Email")
        right.add(whatsapp_tab, text="WhatsApp")
        right.add(telegram_tab, text="Telegram")

        self._build_device_tab(device_tab)
        self._build_monitor_tab(settings_tab)
        self._build_email_tab(email_tab)
        self._build_whatsapp_tab(whatsapp_tab)
        self._build_telegram_tab(telegram_tab)

    def _build_device_tab(self, parent):
        parent.columnconfigure(1, weight=1)

        row = 0
        ttk.Checkbutton(parent, text="Enabled", variable=self.device_enabled_var).grid(
            row=row, column=1, sticky="w", pady=4
        )

        row += 1
        ttk.Label(parent, text="Device name").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.device_name_var).grid(
            row=row, column=1, sticky="ew", pady=4
        )

        row += 1
        ttk.Label(parent, text="IP address").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.device_ip_var).grid(
            row=row, column=1, sticky="ew", pady=4
        )

        row += 1
        ttk.Label(parent, text="Offline sound").grid(row=row, column=0, sticky="w", pady=4)
        sound_frame = ttk.Frame(parent)
        sound_frame.grid(row=row, column=1, sticky="ew", pady=4)
        sound_frame.columnconfigure(0, weight=1)
        ttk.Entry(sound_frame, textvariable=self.device_sound_var).grid(
            row=0, column=0, sticky="ew"
        )
        self._make_button(sound_frame, "Browse", self.browse_sound, "light").grid(
            row=0, column=1, padx=(6, 0)
        )

        row += 1
        ttk.Label(parent, text="Online sound").grid(row=row, column=0, sticky="w", pady=4)
        online_sound_frame = ttk.Frame(parent)
        online_sound_frame.grid(row=row, column=1, sticky="ew", pady=4)
        online_sound_frame.columnconfigure(0, weight=1)
        ttk.Entry(online_sound_frame, textvariable=self.device_online_sound_var).grid(
            row=0, column=0, sticky="ew"
        )
        self._make_button(
            online_sound_frame,
            "Browse",
            self.browse_online_sound,
            "light",
        ).grid(row=0, column=1, padx=(6, 0))

        row += 1
        ttk.Separator(parent).grid(row=row, column=0, columnspan=2, sticky="ew", pady=12)

        row += 1
        ttk.Checkbutton(
            parent,
            text="Send email alert for this device",
            variable=self.device_email_enabled_var,
        ).grid(row=row, column=1, sticky="w", pady=4)

        row += 1
        ttk.Label(parent, text="Email to").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.device_email_to_var).grid(
            row=row, column=1, sticky="ew", pady=4
        )

        row += 1
        ttk.Checkbutton(
            parent,
            text="Send WhatsApp alert for this device",
            variable=self.device_whatsapp_enabled_var,
        ).grid(row=row, column=1, sticky="w", pady=(12, 4))

        row += 1
        ttk.Label(parent, text="WhatsApp to").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.device_whatsapp_to_var).grid(
            row=row, column=1, sticky="ew", pady=4
        )

        row += 1
        ttk.Label(
            parent,
            text="Use comma or new line for multiple numbers",
            justify="left",
        ).grid(row=row, column=1, sticky="w", pady=(0, 4))

        row += 1
        ttk.Checkbutton(
            parent,
            text="Send Telegram alert for this device",
            variable=self.device_telegram_enabled_var,
        ).grid(row=row, column=1, sticky="w", pady=(12, 4))

        row += 1
        ttk.Label(parent, text="Telegram chat ID").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.device_telegram_chat_id_var).grid(
            row=row, column=1, sticky="ew", pady=4
        )

        row += 1
        buttons = ttk.Frame(parent)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(18, 0))
        buttons.columnconfigure((0, 1, 2, 3, 4), weight=1)
        self._make_button(buttons, "Add New", self.add_device, "success").grid(
            row=0, column=0, sticky="ew", padx=(0, 6)
        )
        self._make_button(buttons, "Update", self.update_device, "dark").grid(
            row=0, column=1, sticky="ew", padx=6
        )
        self._make_button(buttons, "Test Online", self.test_online_sound, "primary").grid(
            row=0, column=2, sticky="ew", padx=6
        )
        self._make_button(buttons, "Clear", self.clear_device_form, "light").grid(
            row=0, column=3, sticky="ew", padx=6
        )
        self._make_button(buttons, "Delete", self.delete_selected_device, "danger").grid(
            row=0, column=4, sticky="ew", padx=(6, 0)
        )

    def _build_monitor_tab(self, parent):
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text="Poll interval seconds").grid(
            row=0, column=0, sticky="w", pady=4
        )
        ttk.Entry(parent, textvariable=self.poll_interval_var).grid(
            row=0, column=1, sticky="ew", pady=4
        )
        ttk.Label(parent, text="Ping timeout ms").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.ping_timeout_var).grid(
            row=1, column=1, sticky="ew", pady=4
        )
        ttk.Label(parent, text="Offline after failed checks").grid(
            row=2, column=0, sticky="w", pady=4
        )
        ttk.Entry(parent, textvariable=self.offline_after_failures_var).grid(
            row=2, column=1, sticky="ew", pady=4
        )
        ttk.Checkbutton(
            parent,
            text="Alert if a device is already offline on the first check",
            variable=self.alert_first_offline_var,
        ).grid(row=3, column=1, sticky="w", pady=(10, 4))

    def _build_email_tab(self, parent):
        parent.columnconfigure(1, weight=1)
        rows = [
            ("SMTP host", self.smtp_host_var, False),
            ("SMTP port", self.smtp_port_var, False),
            ("SMTP username", self.smtp_user_var, False),
            ("SMTP password", self.smtp_password_var, True),
            ("From email", self.smtp_from_var, False),
        ]
        for row, (label, var, secret) in enumerate(rows):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(parent, textvariable=var, show="*" if secret else "").grid(
                row=row, column=1, sticky="ew", pady=4
            )
        ttk.Checkbutton(parent, text="Use TLS", variable=self.smtp_tls_var).grid(
            row=len(rows), column=1, sticky="w", pady=(10, 4)
        )

    def _build_whatsapp_tab(self, parent):
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text="Provider").grid(row=0, column=0, sticky="w", pady=4)
        provider = ttk.Combobox(
            parent,
            textvariable=self.whatsapp_provider_var,
            values=("webhook", "twilio"),
            state="readonly",
        )
        provider.grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(parent, text="Webhook URL").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.webhook_url_var).grid(
            row=1, column=1, sticky="ew", pady=4
        )

        ttk.Separator(parent).grid(row=2, column=0, columnspan=2, sticky="ew", pady=12)

        ttk.Label(parent, text="Twilio Account SID").grid(
            row=3, column=0, sticky="w", pady=4
        )
        ttk.Entry(parent, textvariable=self.twilio_sid_var).grid(
            row=3, column=1, sticky="ew", pady=4
        )
        ttk.Label(parent, text="Twilio Auth Token").grid(
            row=4, column=0, sticky="w", pady=4
        )
        ttk.Entry(parent, textvariable=self.twilio_token_var, show="*").grid(
            row=4, column=1, sticky="ew", pady=4
        )
        ttk.Label(parent, text="Twilio From").grid(row=5, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.twilio_from_var).grid(
            row=5, column=1, sticky="ew", pady=4
        )

        note = (
            "Webhook sends JSON: to, message, device_name, ip, happened_at.\n"
            "Twilio numbers should use WhatsApp format, for example whatsapp:+201001234567."
        )
        ttk.Label(parent, text=note, justify="left").grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(16, 0)
        )

    def _build_telegram_tab(self, parent):
        parent.columnconfigure(1, weight=1)
        ttk.Label(parent, text="Bot token").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=self.telegram_bot_token_var, show="*").grid(
            row=0, column=1, sticky="ew", pady=4
        )

        note = (
            "Create a bot with BotFather, paste its token here, then set each device chat ID "
            "in the Device tab. Use Test Telegram after saving."
        )
        ttk.Label(parent, text=note, justify="left", wraplength=360).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(16, 0)
        )

    def _load_settings_to_vars(self):
        settings = self.config_data["settings"]
        self.poll_interval_var.set(str(settings.get("poll_interval_seconds", 5)))
        self.ping_timeout_var.set(str(settings.get("ping_timeout_ms", 1000)))
        self.offline_after_failures_var.set(str(settings.get("offline_after_failures", 4)))
        self.alert_first_offline_var.set(truthy(settings.get("alert_on_first_offline", True)))

        email = settings["email"]
        self.smtp_host_var.set(email.get("smtp_host", ""))
        self.smtp_port_var.set(str(email.get("smtp_port", 587)))
        self.smtp_user_var.set(email.get("smtp_username", ""))
        self.smtp_password_var.set(email.get("smtp_password", ""))
        self.smtp_from_var.set(email.get("from_email", ""))
        self.smtp_tls_var.set(truthy(email.get("use_tls", True)))

        whatsapp = settings["whatsapp"]
        self.whatsapp_provider_var.set(whatsapp.get("provider", "webhook"))
        self.webhook_url_var.set(whatsapp.get("webhook_url", ""))
        self.twilio_sid_var.set(whatsapp.get("twilio_account_sid", ""))
        self.twilio_token_var.set(whatsapp.get("twilio_auth_token", ""))
        self.twilio_from_var.set(whatsapp.get("twilio_from", "whatsapp:+14155238886"))

        telegram = settings["telegram"]
        self.telegram_bot_token_var.set(telegram.get("bot_token", ""))

    def _settings_from_vars(self):
        try:
            poll_interval = max(1, int(self.poll_interval_var.get().strip()))
            ping_timeout = max(200, int(self.ping_timeout_var.get().strip()))
            offline_after_failures = max(1, int(self.offline_after_failures_var.get().strip()))
            smtp_port = int(self.smtp_port_var.get().strip() or "587")
        except ValueError as exc:
            raise ValueError(
                "Poll interval, ping timeout, failed checks, and SMTP port must be numbers."
            ) from exc

        return {
            "poll_interval_seconds": poll_interval,
            "ping_timeout_ms": ping_timeout,
            "offline_after_failures": offline_after_failures,
            "alert_on_first_offline": self.alert_first_offline_var.get(),
            "email": {
                "smtp_host": self.smtp_host_var.get().strip(),
                "smtp_port": smtp_port,
                "smtp_username": self.smtp_user_var.get().strip(),
                "smtp_password": self.smtp_password_var.get(),
                "from_email": self.smtp_from_var.get().strip(),
                "use_tls": self.smtp_tls_var.get(),
            },
            "whatsapp": {
                "provider": self.whatsapp_provider_var.get().strip() or "webhook",
                "webhook_url": self.webhook_url_var.get().strip(),
                "twilio_account_sid": self.twilio_sid_var.get().strip(),
                "twilio_auth_token": self.twilio_token_var.get(),
                "twilio_from": self.twilio_from_var.get().strip(),
            },
            "telegram": {
                "bot_token": self.telegram_bot_token_var.get().strip(),
            },
        }

    def save_all(self):
        try:
            self.config_data["settings"] = self._settings_from_vars()
            save_config(self.config_data)
            self._log("Saved configuration.")
            self._set_summary()
        except (OSError, ValueError) as exc:
            messagebox.showerror("Save failed", str(exc))

    def _device_from_form(self, device_id):
        name = self.device_name_var.get().strip()
        ip = self.device_ip_var.get().strip()
        if not ip:
            messagebox.showerror("Device", "IP address is required.")
            return None
        if not name:
            name = ip

        return {
            "id": device_id,
            "enabled": self.device_enabled_var.get(),
            "name": name,
            "ip": ip,
            "sound_path": self.device_sound_var.get().strip(),
            "online_sound_path": self.device_online_sound_var.get().strip(),
            "notify_email": self.device_email_enabled_var.get(),
            "email_to": self.device_email_to_var.get().strip(),
            "notify_whatsapp": self.device_whatsapp_enabled_var.get(),
            "whatsapp_to": self.device_whatsapp_to_var.get().strip(),
            "notify_telegram": self.device_telegram_enabled_var.get(),
            "telegram_chat_id": self.device_telegram_chat_id_var.get().strip(),
        }

    def add_device(self):
        device = self._device_from_form(str(uuid.uuid4()))
        if not device:
            return
        self.config_data["devices"].append(device)
        self.runtime.setdefault(device["id"], RuntimeStatus())
        self.save_all()
        self._refresh_tree()
        self._select_device(device["id"])
        self._log(f"Added device {device['name']} ({device['ip']}).")

    def update_device(self):
        if not self.selected_device_id:
            messagebox.showinfo("Update", "Select a device from the table first.")
            return
        device = self._device_from_form(self.selected_device_id)
        if not device:
            return

        devices = self.config_data["devices"]
        for idx, existing in enumerate(devices):
            if existing["id"] == device["id"]:
                devices[idx] = device
                break
        else:
            messagebox.showerror("Update", "Selected device was not found.")
            return

        self.runtime.setdefault(device["id"], RuntimeStatus())
        if not truthy(device.get("enabled", True)):
            self._stop_alert_sound(device["id"])
        elif self.runtime.get(device["id"]) and self.runtime[device["id"]].online is False:
            self._register_offline_alert(device)
        self.save_all()
        self._refresh_tree()
        self._select_device(device["id"])
        self._log(f"Updated device {device['name']} ({device['ip']}).")

    def add_or_update_device(self):
        if self.selected_device_id:
            self.update_device()
        else:
            self.add_device()

    def clear_device_form(self):
        self.selected_device_id = None
        self.device_enabled_var.set(True)
        self.device_name_var.set("")
        self.device_ip_var.set("")
        self.device_sound_var.set("")
        self.device_online_sound_var.set("")
        self.device_email_enabled_var.set(False)
        self.device_email_to_var.set("")
        self.device_whatsapp_enabled_var.set(False)
        self.device_whatsapp_to_var.set("")
        self.device_telegram_enabled_var.set(False)
        self.device_telegram_chat_id_var.set("")
        self.tree.selection_remove(self.tree.selection())

    def delete_selected_device(self):
        if not self.selected_device_id:
            return
        device = self._device_by_id(self.selected_device_id)
        if not device:
            return
        if not messagebox.askyesno("Delete", f"Delete {device.get('name', device['ip'])}?"):
            return

        self._stop_alert_sound(self.selected_device_id)
        self.config_data["devices"] = [
            item for item in self.config_data["devices"] if item["id"] != self.selected_device_id
        ]
        self.runtime.pop(self.selected_device_id, None)
        self.selected_device_id = None
        self.save_all()
        self.clear_device_form()
        self._refresh_tree()
        self._log("Deleted device.")

    def browse_sound(self):
        path = self._browse_audio_file("Choose offline alert sound")
        if path:
            self.device_sound_var.set(path)
            self._save_selected_device_sound("sound_path", path)

    def browse_online_sound(self):
        path = self._browse_audio_file("Choose online return sound")
        if path:
            self.device_online_sound_var.set(path)
            self._save_selected_device_sound("online_sound_path", path)

    def test_online_sound(self):
        path = self.device_online_sound_var.get().strip()
        if not path:
            messagebox.showinfo("Online sound", "Choose an Online sound file first.")
            return
        if not Path(path).exists():
            messagebox.showerror("Online sound", "The selected Online sound file was not found.")
            return
        self._log("Testing online sound.")
        if os.name == "nt":
            self._play_windows_audio_once(path, "test")
        else:
            self.bell()

    def _save_selected_device_sound(self, key, path):
        if not self.selected_device_id:
            return
        device = self._device_by_id(self.selected_device_id)
        if not device:
            return
        device[key] = path
        try:
            save_config(self.config_data)
            self._log("Saved sound file for selected device.")
        except OSError as exc:
            self._log(f"Could not save sound file: {exc}")

    def _browse_audio_file(self, title):
        path = filedialog.askopenfilename(
            title=title,
            filetypes=(
                ("Audio files", "*.mp3 *.wav"),
                ("MP3 files", "*.mp3"),
                ("Wave files", "*.wav"),
                ("All files", "*.*"),
            ),
        )
        return path

    def _on_tree_select(self, _event=None):
        selected = self.tree.selection()
        if not selected:
            return
        self._load_device_to_form(selected[0])

    def _load_device_to_form(self, device_id):
        device = self._device_by_id(device_id)
        if not device:
            return
        self.selected_device_id = device_id
        self.device_enabled_var.set(truthy(device.get("enabled", True)))
        self.device_name_var.set(device.get("name", ""))
        self.device_ip_var.set(device.get("ip", ""))
        self.device_sound_var.set(device.get("sound_path", ""))
        self.device_online_sound_var.set(device.get("online_sound_path", ""))
        self.device_email_enabled_var.set(truthy(device.get("notify_email", False)))
        self.device_email_to_var.set(device.get("email_to", ""))
        self.device_whatsapp_enabled_var.set(truthy(device.get("notify_whatsapp", False)))
        self.device_whatsapp_to_var.set(device.get("whatsapp_to", ""))
        self.device_telegram_enabled_var.set(truthy(device.get("notify_telegram", False)))
        self.device_telegram_chat_id_var.set(device.get("telegram_chat_id", ""))

    def _select_device(self, device_id):
        if self.tree.exists(device_id):
            self.tree.selection_set(device_id)
            self.tree.focus(device_id)
            self.tree.see(device_id)

    def _device_by_id(self, device_id):
        for device in self.config_data["devices"]:
            if device.get("id") == device_id:
                return device
        return None

    def _refresh_tree(self):
        existing = set(self.tree.get_children())
        for device in self.config_data["devices"]:
            device_id = device["id"]
            existing.discard(device_id)
            status = self.runtime.setdefault(device_id, RuntimeStatus())
            tag = self._status_tag(device, status)
            values = (
                self._status_indicator(device, status),
                "yes" if truthy(device.get("enabled", True)) else "no",
                device.get("name", ""),
                device.get("ip", ""),
                self._status_text(status),
                status.last_check,
                status.last_change,
                status.alerts,
            )
            if self.tree.exists(device_id):
                self.tree.item(device_id, values=values, tags=(tag,))
            else:
                self.tree.insert("", "end", iid=device_id, values=values, tags=(tag,))

        for stale in existing:
            self.tree.delete(stale)

        self._set_summary()

    def _status_indicator(self, device, status):
        if not truthy(device.get("enabled", True)):
            return "○"
        if status.checking:
            return "●"
        if status.online is True:
            return "●"
        if status.online is False:
            return "●"
        return "○"

    def _status_tag(self, device, status):
        if not truthy(device.get("enabled", True)):
            return "disabled"
        if status.checking:
            return "checking"
        if status.failed_checks > 0 and status.online is not False:
            return "checking"
        if status.online is True:
            return "online"
        if status.online is False:
            return "offline"
        return "unknown"

    def _status_text(self, status):
        if status.checking:
            return "Checking"
        if status.failed_checks > 0 and status.online is not False:
            threshold = self._offline_failure_threshold()
            return f"Timeout {status.failed_checks}/{threshold}"
        if status.online is True:
            return "Online"
        if status.online is False:
            return "Offline"
        return "Unknown"

    def _offline_failure_threshold(self):
        try:
            return max(1, int(self.config_data["settings"].get("offline_after_failures", 4)))
        except (TypeError, ValueError):
            return 4

    def start_monitoring(self):
        if self.monitor_thread and self.monitor_thread.is_alive():
            return
        self.save_all()
        self.stop_event.clear()
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.monitor_thread.start()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self._log("Monitoring started.")
        self._set_summary()

    def stop_monitoring(self):
        self.stop_event.set()
        self._stop_all_alert_sounds()
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self._log("Monitoring stopped.")
        self._set_summary()

    def check_now(self):
        self.save_all()
        threading.Thread(target=self._check_once, daemon=True).start()

    def _check_once(self):
        snapshot = self._enabled_devices_snapshot()
        timeout_ms = self.config_data["settings"].get("ping_timeout_ms", 1000)
        for device in snapshot:
            if self.stop_event.is_set():
                break
            self.result_queue.put(("checking", device["id"]))
            online = ping_ip(device["ip"], timeout_ms)
            self.result_queue.put(("result", device["id"], online, now_text()))

    def _monitor_loop(self):
        while not self.stop_event.is_set():
            self._check_once()
            interval = self.config_data["settings"].get("poll_interval_seconds", 5)
            if self.stop_event.wait(max(1, int(interval))):
                break

    def _enabled_devices_snapshot(self):
        return [
            dict(device)
            for device in self.config_data["devices"]
            if truthy(device.get("enabled", True)) and device.get("ip")
        ]

    def _process_results(self):
        try:
            while True:
                item = self.result_queue.get_nowait()
                if item[0] == "checking":
                    self._mark_checking(item[1])
                elif item[0] == "result":
                    self._handle_result(item[1], item[2], item[3])
                elif item[0] == "log":
                    self._log(item[1])
        except queue.Empty:
            pass
        self.after(250, self._process_results)

    def _mark_checking(self, device_id):
        status = self.runtime.setdefault(device_id, RuntimeStatus())
        status.checking = True
        self._refresh_tree()

    def _handle_result(self, device_id, online, checked_at):
        status = self.runtime.setdefault(device_id, RuntimeStatus())
        previous = status.online
        status.checking = False
        status.last_check = checked_at

        if online is True:
            status.failed_checks = 0
            if previous is None or previous is not True:
                status.last_change = checked_at
            status.online = True
            self._refresh_tree()
            self._stop_alert_sound(device_id)
            device = self._device_by_id(device_id)
            if previous is False and device:
                self._alert_device_up(device, checked_at)
                if not self.stop_event.is_set():
                    self._play_online_sound(device)
            return

        status.failed_checks += 1
        threshold = self._offline_failure_threshold()
        if status.failed_checks < threshold:
            self._refresh_tree()
            return

        if self.stop_event.is_set():
            return

        device = self._device_by_id(device_id)
        if not device:
            return

        if previous is None or previous is not False:
            status.last_change = checked_at
        status.online = False
        self._refresh_tree()

        should_alert_first = (
            previous is None
            and truthy(self.config_data["settings"].get("alert_on_first_offline", True))
        )
        should_alert_transition = previous is True
        if should_alert_first or should_alert_transition:
            status.alerts += 1
            self._refresh_tree()
            self._alert_device_down(device, checked_at)
        elif not self._is_alert_sound_active(device_id):
            self._play_alert_sound(device)

    def _alert_device_down(self, device, happened_at):
        name = device.get("name") or device.get("ip")
        message = (
            "Network alert\n"
            f"Device: {name}\n"
            f"IP: {device.get('ip')}\n"
            f"Status: Offline\n"
            f"Time: {happened_at}"
        )
        self._log(message)
        self._play_alert_sound(device)

        if (
            truthy(device.get("notify_email"))
            or truthy(device.get("notify_whatsapp"))
            or truthy(device.get("notify_telegram"))
        ):
            threading.Thread(
                target=self._send_alerts_background,
                args=(dict(device), message, happened_at),
                daemon=True,
            ).start()

    def _alert_device_up(self, device, happened_at):
        name = device.get("name") or device.get("ip")
        message = (
            "Network alert\n"
            f"Device: {name}\n"
            f"IP: {device.get('ip')}\n"
            f"Status: Online\n"
            f"Time: {happened_at}"
        )
        self._log(message)

        if (
            truthy(device.get("notify_email"))
            or truthy(device.get("notify_whatsapp"))
            or truthy(device.get("notify_telegram"))
        ):
            threading.Thread(
                target=self._send_alerts_background,
                args=(dict(device), message, happened_at),
                daemon=True,
            ).start()

    def _play_alert_sound(self, device):
        self._register_offline_alert(device)

    def _register_offline_alert(self, device):
        device_id = device["id"]
        was_empty = False
        with self.sound_lock:
            was_empty = not self.offline_alert_devices
            self.offline_alert_devices[device_id] = dict(device)
        if was_empty:
            self._log("Offline audio queue started.")
        self._ensure_offline_audio_worker()

    def _ensure_offline_audio_worker(self):
        if os.name != "nt":
            self.bell()
            return
        if self.offline_cycle_thread and self.offline_cycle_thread.is_alive():
            return
        self.offline_cycle_stop_event.clear()
        self.offline_cycle_thread = threading.Thread(
            target=self._offline_audio_worker,
            daemon=True,
        )
        self.offline_cycle_thread.start()

    def _offline_audio_worker(self):
        index = 0
        try:
            while not self.stop_event.is_set() and not self.offline_cycle_stop_event.is_set():
                with self.sound_lock:
                    items = list(self.offline_alert_devices.items())
                if not items:
                    break

                if index >= len(items):
                    index = 0
                device_id, queued_device = items[index]
                index += 1

                device = self._device_by_id(device_id) or queued_device
                status = self.runtime.get(device_id)
                if (
                    not device
                    or not truthy(device.get("enabled", True))
                    or not status
                    or status.online is not False
                ):
                    self._remove_offline_alert(device_id)
                    continue

                with self.sound_lock:
                    self.offline_alert_devices[device_id] = dict(device)

                self._play_offline_device_sound_once(device_id, device)
                self.offline_cycle_stop_event.wait(0.3)
        finally:
            with self.sound_lock:
                if self.offline_cycle_thread is threading.current_thread():
                    self.offline_cycle_thread = None

    def _play_offline_device_sound_once(self, device_id, device):
        sound_stop_event = threading.Event()
        with self.sound_lock:
            if device_id not in self.offline_alert_devices:
                return
            self.active_sound_controls[device_id] = {
                "stop_event": sound_stop_event,
                "alias": None,
            }

        sound_path = device.get("sound_path", "").strip()
        label = device.get("name") or device.get("ip")
        try:
            if sound_path and Path(sound_path).exists():
                self._play_windows_audio_blocking(
                    device_id,
                    str(Path(sound_path)),
                    label,
                    sound_stop_event,
                    "offline",
                )
            else:
                self._windows_message_beep()
                sound_stop_event.wait(2)
        finally:
            with self.sound_lock:
                control = self.active_sound_controls.get(device_id)
                if control and control.get("stop_event") is sound_stop_event:
                    self.active_sound_controls.pop(device_id, None)

    def _remove_offline_alert(self, device_id):
        with self.sound_lock:
            self.offline_alert_devices.pop(device_id, None)
            if not self.offline_alert_devices:
                self.offline_cycle_stop_event.set()

    def _play_online_sound(self, device):
        sound_path = device.get("online_sound_path", "").strip()
        if not sound_path:
            return
        if not Path(sound_path).exists():
            self._log(f"Online sound file not found for {device.get('name')}.")
            return
        if os.name == "nt":
            self._log(f"Playing online sound for {device.get('name') or device.get('ip')}.")
            self._play_windows_audio_once(sound_path, device.get("name") or device.get("ip"))
        else:
            self.bell()

    def _play_windows_audio_once(self, sound_path, label):
        control_id = f"oneshot_{uuid.uuid4().hex}"
        sound_stop_event = threading.Event()
        with self.sound_lock:
            self.active_sound_controls[control_id] = {
                "stop_event": sound_stop_event,
                "alias": None,
            }
        threading.Thread(
            target=self._play_windows_audio_once_worker,
            args=(control_id, str(Path(sound_path)), label, sound_stop_event),
            daemon=True,
        ).start()

    def _play_windows_audio_once_worker(self, control_id, sound_path, label, sound_stop_event):
        try:
            time.sleep(0.2)
            self._play_windows_audio_blocking(
                control_id,
                sound_path,
                label,
                sound_stop_event,
                "online",
            )
        finally:
            with self.sound_lock:
                control = self.active_sound_controls.get(control_id)
                if control and control.get("stop_event") is sound_stop_event:
                    self.active_sound_controls.pop(control_id, None)

    def _play_windows_audio_blocking(
        self,
        control_id,
        sound_path,
        label,
        sound_stop_event,
        sound_kind,
    ):
        alias = f"{sound_kind}_{uuid.uuid4().hex}"
        opened = False
        try:
            if sound_stop_event.is_set():
                return
            self._mci_send(self._audio_open_command(sound_path, alias))
            opened = True
            with self.sound_lock:
                control = self.active_sound_controls.get(control_id)
                if (
                    not control
                    or control.get("stop_event") is not sound_stop_event
                    or sound_stop_event.is_set()
                ):
                    return
                control["alias"] = alias
            duration = self._mci_audio_duration(alias)
            self._mci_send(f"play {alias} from 0")
            deadline = time.monotonic() + duration
            while time.monotonic() < deadline and not sound_stop_event.is_set():
                sound_stop_event.wait(min(0.2, max(0, deadline - time.monotonic())))
        except RuntimeError as exc:
            if not sound_stop_event.is_set():
                self.result_queue.put(("log", f"Could not play {sound_kind} sound for {label}: {exc}"))
        finally:
            with self.sound_lock:
                control = self.active_sound_controls.get(control_id)
                if control and control.get("alias") == alias:
                    control["alias"] = None
            if opened:
                try:
                    self._mci_send(f"close {alias}")
                except RuntimeError:
                    pass

    def _mci_audio_duration(self, alias):
        try:
            self._mci_send(f"set {alias} time format milliseconds")
            length_text = self._mci_send(f"status {alias} length").strip()
            length_ms = int(length_text) if length_text else 0
        except (RuntimeError, ValueError):
            return 5
        if length_ms <= 0:
            return 5
        return min(max((length_ms / 1000) + 0.25, 1), 600)

    def _play_windows_audio(self, device_id, sound_path):
        self._stop_alert_sound(device_id)
        alias = f"alert_{uuid.uuid4().hex}"
        opened = False
        try:
            self._mci_send(self._audio_open_command(str(Path(sound_path)), alias))
            opened = True
            with self.sound_lock:
                self.active_sound_controls[device_id] = {
                    "stop_event": None,
                    "alias": alias,
                }
            self._mci_send(f"play {alias} repeat")
        except RuntimeError as exc:
            with self.sound_lock:
                control = self.active_sound_controls.get(device_id)
                if control and control.get("alias") == alias:
                    self.active_sound_controls.pop(device_id, None)
            if opened:
                try:
                    self._mci_send(f"close {alias}")
                except RuntimeError:
                    pass
            self._log(f"Could not play sound file, using default beep: {exc}")
            self._play_windows_beep_loop(device_id)

    def _audio_open_command(self, sound_path, alias):
        extension = Path(sound_path).suffix.lower()
        if extension == ".mp3":
            return f'open "{sound_path}" type mpegvideo alias {alias}'
        if extension == ".wav":
            return f'open "{sound_path}" type waveaudio alias {alias}'
        return f'open "{sound_path}" alias {alias}'

    def _play_windows_beep_loop(self, device_id):
        self._stop_alert_sound(device_id)
        sound_stop_event = threading.Event()
        with self.sound_lock:
            self.active_sound_controls[device_id] = {
                "stop_event": sound_stop_event,
                "alias": None,
            }
        threading.Thread(
            target=self._play_windows_beep_worker,
            args=(device_id, sound_stop_event),
            daemon=True,
        ).start()

    def _play_windows_beep_worker(self, device_id, sound_stop_event):
        try:
            while not sound_stop_event.is_set():
                self._windows_message_beep()
                sound_stop_event.wait(2)
        finally:
            with self.sound_lock:
                control = self.active_sound_controls.get(device_id)
                if control and control.get("stop_event") is sound_stop_event:
                    self.active_sound_controls.pop(device_id, None)

    def _is_alert_sound_active(self, device_id):
        with self.sound_lock:
            if device_id in self.offline_alert_devices:
                return True
            control = self.active_sound_controls.get(device_id)
            if not control:
                return False
            stop_event = control.get("stop_event")
            if stop_event:
                return not stop_event.is_set()
            return bool(control.get("alias"))

    def _stop_alert_sound(self, device_id):
        with self.sound_lock:
            self.offline_alert_devices.pop(device_id, None)
            if not self.offline_alert_devices:
                self.offline_cycle_stop_event.set()
            control = self.active_sound_controls.pop(device_id, None)
        if not control:
            return
        stop_event = control.get("stop_event")
        if stop_event:
            stop_event.set()
        if os.name != "nt":
            return
        alias = control.get("alias")
        if not alias:
            return
        for command in (f"stop {alias}", f"close {alias}"):
            try:
                self._mci_send(command)
            except RuntimeError:
                pass

    def _stop_all_alert_sounds(self):
        with self.sound_lock:
            self.offline_alert_devices.clear()
            self.offline_cycle_stop_event.set()
            controls = list(self.active_sound_controls.values())
            self.active_sound_controls.clear()
        for control in controls:
            stop_event = control.get("stop_event")
            if stop_event:
                stop_event.set()
            if os.name != "nt":
                continue
            alias = control.get("alias")
            if not alias:
                continue
            for command in (f"stop {alias}", f"close {alias}"):
                try:
                    self._mci_send(command)
                except RuntimeError:
                    pass

    def _mci_send(self, command):
        result_buffer = ctypes.create_unicode_buffer(256)
        with self.mci_lock:
            result_code = ctypes.windll.winmm.mciSendStringW(
                command,
                result_buffer,
                len(result_buffer),
                None,
            )
        if result_code:
            error_buffer = ctypes.create_unicode_buffer(256)
            with self.mci_lock:
                ctypes.windll.winmm.mciGetErrorStringW(
                    result_code,
                    error_buffer,
                    len(error_buffer),
                )
            error_text = error_buffer.value or f"MCI error {result_code}"
            raise RuntimeError(error_text)
        return result_buffer.value

    def _windows_message_beep(self):
        try:
            ctypes.windll.user32.MessageBeep(0x00000010)
        except (AttributeError, OSError):
            self.bell()

    def _send_alerts_background(self, device, message, happened_at):
        if truthy(device.get("notify_email")):
            try:
                self._send_email(device, message)
                self.result_queue.put(("log", f"Email sent for {device.get('name')}."))
            except Exception as exc:  # noqa: BLE001
                self.result_queue.put(("log", f"Email failed for {device.get('name')}: {exc}"))

        if truthy(device.get("notify_whatsapp")):
            try:
                sent_count = self._send_whatsapp(device, message, happened_at)
                self.result_queue.put(
                    ("log", f"WhatsApp sent for {device.get('name')} to {sent_count} recipient(s).")
                )
            except Exception as exc:  # noqa: BLE001
                self.result_queue.put(
                    ("log", f"WhatsApp failed for {device.get('name')}: {exc}")
                )

        if truthy(device.get("notify_telegram")):
            try:
                self._send_telegram(device, message)
                self.result_queue.put(("log", f"Telegram sent for {device.get('name')}."))
            except Exception as exc:  # noqa: BLE001
                self.result_queue.put(
                    ("log", f"Telegram failed for {device.get('name')}: {exc}")
                )

    def _send_email(self, device, message):
        email_settings = self.config_data["settings"]["email"]
        to_email = device.get("email_to", "").strip()
        smtp_host = email_settings.get("smtp_host", "").strip()
        from_email = email_settings.get("from_email", "").strip()
        if not to_email:
            raise ValueError("Device email recipient is empty.")
        if not smtp_host or not from_email:
                raise ValueError("SMTP host and from email are required.")

        email = EmailMessage()
        status = self._message_status(message).lower()
        email["Subject"] = f"Network alert: {device.get('name') or device.get('ip')} {status}"
        email["From"] = from_email
        email["To"] = to_email
        email.set_content(message)

        with smtplib.SMTP(
            smtp_host,
            int(email_settings.get("smtp_port", 587)),
            timeout=15,
        ) as smtp:
            if truthy(email_settings.get("use_tls", True)):
                smtp.starttls()
            username = email_settings.get("smtp_username", "").strip()
            password = email_settings.get("smtp_password", "")
            if username:
                smtp.login(username, password)
            smtp.send_message(email)

    def _message_status(self, message):
        for line in message.splitlines():
            if line.lower().startswith("status:"):
                return line.split(":", 1)[1].strip() or "alert"
        return "alert"

    def _send_whatsapp(self, device, message, happened_at):
        settings = self.config_data["settings"]["whatsapp"]
        provider = settings.get("provider", "webhook")
        recipients = self._whatsapp_recipients(device)
        if not recipients:
            raise ValueError("Device WhatsApp recipient is empty.")

        sent_count = 0
        if provider == "twilio":
            for recipient in recipients:
                self._send_twilio_whatsapp(device, message, recipient)
                sent_count += 1
        else:
            for recipient in recipients:
                self._send_webhook_whatsapp(device, message, happened_at, recipient)
                sent_count += 1
        return sent_count

    def _whatsapp_recipients(self, device):
        raw_value = device.get("whatsapp_to", "")
        return [
            recipient.strip()
            for recipient in re.split(r"[,;\r\n]+", raw_value)
            if recipient.strip()
        ]

    def _send_webhook_whatsapp(self, device, message, happened_at, recipient):
        url = self.config_data["settings"]["whatsapp"].get("webhook_url", "").strip()
        if not url:
            raise ValueError("Webhook URL is empty.")

        payload = {
            "to": recipient,
            "message": message,
            "device_name": device.get("name", ""),
            "ip": device.get("ip", ""),
            "happened_at": happened_at,
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status >= 400:
                raise RuntimeError(f"Webhook returned HTTP {response.status}.")

    def _send_twilio_whatsapp(self, device, message, recipient):
        settings = self.config_data["settings"]["whatsapp"]
        sid = settings.get("twilio_account_sid", "").strip()
        token = settings.get("twilio_auth_token", "")
        from_number = settings.get("twilio_from", "").strip()
        to_number = recipient.strip()
        if not sid or not token or not from_number or not to_number:
            raise ValueError("Twilio SID, token, from, and device WhatsApp to are required.")

        endpoint = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        body = urllib.parse.urlencode(
            {"From": from_number, "To": to_number, "Body": message}
        ).encode("utf-8")
        auth = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status >= 400:
                raise RuntimeError(f"Twilio returned HTTP {response.status}.")

    def _send_telegram(self, device, message):
        settings = self.config_data["settings"]["telegram"]
        token = settings.get("bot_token", "").strip()
        chat_id = device.get("telegram_chat_id", "").strip()
        if not token:
            raise ValueError("Telegram bot token is empty.")
        if not chat_id:
            raise ValueError("Device Telegram chat ID is empty.")

        endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
        body = urllib.parse.urlencode(
            {
                "chat_id": chat_id,
                "text": message,
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = response.read().decode("utf-8", errors="replace")
            if response.status >= 400:
                raise RuntimeError(f"Telegram returned HTTP {response.status}: {payload}")
            try:
                data = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Telegram returned an invalid response.") from exc
            if not data.get("ok"):
                raise RuntimeError(data.get("description", "Telegram rejected the message."))

    def test_email(self):
        self.save_all()
        device = self._current_or_first_device()
        if not device:
            messagebox.showinfo("Test Email", "Add a device first.")
            return
        try:
            self._send_email(device, f"Test email alert for {device.get('name')}.")
            self._log("Test email sent.")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Test Email failed", str(exc))

    def test_whatsapp(self):
        self.save_all()
        device = self._current_or_first_device()
        if not device:
            messagebox.showinfo("Test WhatsApp", "Add a device first.")
            return
        try:
            sent_count = self._send_whatsapp(
                device,
                f"Test WhatsApp alert for {device.get('name')}.",
                now_text(),
            )
            self._log(f"Test WhatsApp sent to {sent_count} recipient(s).")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Test WhatsApp failed", str(exc))

    def test_telegram(self):
        self.save_all()
        device = self._current_or_first_device()
        if not device:
            messagebox.showinfo("Test Telegram", "Add a device first.")
            return
        device = dict(device)
        if self.selected_device_id and device.get("id") == self.selected_device_id:
            device["telegram_chat_id"] = self.device_telegram_chat_id_var.get().strip()
        try:
            self._send_telegram(device, f"Test Telegram alert for {device.get('name')}.")
            self._log("Test Telegram sent.")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Test Telegram failed", str(exc))

    def _current_or_first_device(self):
        if self.selected_device_id:
            device = self._device_by_id(self.selected_device_id)
            if device:
                return device
        return self.config_data["devices"][0] if self.config_data["devices"] else None

    def open_config_folder(self):
        config_folder = CONFIG_PATH.parent
        if os.name == "nt":
            os.startfile(config_folder)  # noqa: S606
        else:
            messagebox.showinfo("Config folder", str(config_folder))

    def open_logs_folder(self):
        log_dir = get_log_dir()
        if os.name == "nt":
            os.startfile(log_dir)  # noqa: S606
        else:
            messagebox.showinfo("Logs folder", str(log_dir))

    def clear_log_view(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _set_summary(self):
        total = len(self.config_data["devices"])
        enabled_devices = [
            d for d in self.config_data["devices"] if truthy(d.get("enabled", True))
        ]
        enabled_ids = {d.get("id") for d in enabled_devices}
        enabled = len(enabled_devices)
        online = len(
            [
                status
                for device_id, status in self.runtime.items()
                if device_id in enabled_ids and status.online is True
            ]
        )
        offline = len(
            [
                status
                for device_id, status in self.runtime.items()
                if device_id in enabled_ids and status.online is False
            ]
        )
        running = self.monitor_thread is not None and self.monitor_thread.is_alive()
        state = "Running" if running and not self.stop_event.is_set() else "Idle"
        self.running_state_var.set(state)
        self.online_count_var.set(f"Online: {online}")
        self.offline_count_var.set(f"Offline: {offline}")
        self.summary_var.set(
            f"{state} | Devices: {total} | Enabled: {enabled} | Online: {online} | Offline: {offline}"
        )

    def _log(self, text):
        timestamp = now_text()
        line = f"[{timestamp}] {text}\n"
        self._write_log_file(timestamp, text)
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        self._set_summary()

    def _write_log_file(self, timestamp, text):
        try:
            log_dir = get_log_dir()
            log_name = datetime.now().strftime("network-monitor-%Y-%m-%d.log")
            with (log_dir / log_name).open("a", encoding="utf-8") as handle:
                handle.write(f"[{timestamp}] {text}\n")
        except OSError:
            pass

    def _on_close(self):
        self.stop_event.set()
        self._stop_all_alert_sounds()
        try:
            self.save_all()
        finally:
            self.destroy()


if __name__ == "__main__":
    install_exception_logging()
    app = NetworkMonitorApp()
    app.mainloop()
