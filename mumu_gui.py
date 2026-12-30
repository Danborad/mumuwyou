# -*- coding: utf-8 -*-
"""无忧计划批量打开工具 - 现代图形界面（CustomTkinter）。"""
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import webbrowser

import customtkinter as ctk

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _resource_path(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)

from batch import (  # noqa: E402
    ST_FAIL, ST_OK, ST_PENDING, ST_RUNNING, ST_SKIP, Runner,
)
from config_store import (  # noqa: E402
    APP_DIR, CONFIG_PATH, export_accounts_file, get_active_account_pairs,
    import_accounts_file, load_config, save_config,
)
from mumu_core import (  # noqa: E402
    Adb, AdbError, MumuCli, auto_detect_mumu_dir, is_process_running,
    parse_accounts_text,
)
from updater import (  # noqa: E402
    ReleaseInfo, UpdateError, apply_source_update, check_for_updates,
    cleanup_old_update_files, current_exe_path, download_release_exe,
    is_frozen, launch_exe_updater, relaunch_source_app,
)
from version import APP_VERSION, GITHUB_REPO_URL  # noqa: E402

APP_TITLE = "无忧计划 · MuMu 批量助手"
FONT_FAMILY = "Microsoft YaHei UI"
MONO_FONT = "Consolas"

# 调色板（浅色, 深色）
PALETTE = {
    "bg": ("#F3F5F9", "#0F141E"),
    "sidebar": ("#FFFFFF", "#161C29"),
    "card": ("#FFFFFF", "#1B2333"),
    "card_alt": ("#F8FAFC", "#222C40"),
    "border": ("#E2E8F0", "#2A354A"),
    "text": ("#0F172A", "#F1F5F9"),
    "muted": ("#64748B", "#94A3B8"),
    "primary": ("#2563EB", "#3B82F6"),
    "primary_hover": ("#1D4ED8", "#2563EB"),
    "success": ("#16A34A", "#22C55E"),
    "success_bg": ("#DCFCE7", "#14532D"),
    "danger": ("#DC2626", "#EF4444"),
    "danger_hover": ("#B91C1C", "#DC2626"),
    "warn": ("#D97706", "#F59E0B"),
    "nav_active": ("#EFF6FF", "#1E3A5F"),
    "nav_hover": ("#F1F5F9", "#243047"),
}

# 分身卡片状态配色（浅色, 深色）
STATUS_STYLE = {
    ST_PENDING: {
        "border": ("#E2E8F0", "#2A354A"),
        "badge_bg": ("#E2E8F0", "#2A354A"),
        "badge_fg": ("#475569", "#CBD5E1"),
        "dot": ("#94A3B8", "#64748B"),
        "detail_fg": ("#64748B", "#94A3B8"),
    },
    ST_RUNNING: {
        "border": ("#3B82F6", "#3B82F6"),
        "badge_bg": ("#DBEAFE", "#1E3A5F"),
        "badge_fg": ("#1D4ED8", "#93C5FD"),
        "dot": ("#2563EB", "#60A5FA"),
        "detail_fg": ("#1D4ED8", "#93C5FD"),
    },
    ST_OK: {
        "border": ("#86EFAC", "#166534"),
        "badge_bg": ("#DCFCE7", "#14532D"),
        "badge_fg": ("#15803D", "#4ADE80"),
        "dot": ("#16A34A", "#22C55E"),
        "detail_fg": ("#15803D", "#4ADE80"),
    },
    ST_FAIL: {
        "border": ("#FCA5A5", "#7F1D1D"),
        "badge_bg": ("#FEE2E2", "#450A0A"),
        "badge_fg": ("#DC2626", "#FCA5A5"),
        "dot": ("#DC2626", "#EF4444"),
        "detail_fg": ("#DC2626", "#F87171"),
    },
    ST_SKIP: {
        "border": ("#E2E8F0", "#2A354A"),
        "badge_bg": ("#F1F5F9", "#1E293B"),
        "badge_fg": ("#64748B", "#94A3B8"),
        "dot": ("#94A3B8", "#64748B"),
        "detail_fg": ("#64748B", "#94A3B8"),
    },
}


def _clip_text(text, max_chars=24):
    s = (text or "").replace("\r", " ").replace("\n", " ").strip()
    if len(s) <= max_chars:
        return s
    return s[: max_chars - 1] + "…"


class _HoverTooltip:
    """轻量级鼠标悬停提示框，用于展示超长分身说明。"""

    def __init__(self, widget, text_fn):
        self.widget = widget
        self.text_fn = text_fn
        self._tip = None
        self._after_id = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(350, self._show)

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self):
        text = self.text_fn()
        if not text:
            return
        try:
            x = self.widget.winfo_rootx() + 14
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            dark = ctk.get_appearance_mode().lower() == "dark"
            lbl = tk.Label(
                tip, text=text, justify="left", wraplength=380,
                background="#0F172A" if dark else "#1E293B",
                foreground="#F8FAFC",
                relief="solid", borderwidth=1, padx=8, pady=5,
                font=(FONT_FAMILY, 9),
            )
            lbl.pack()
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def _hide(self, _event=None):
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


def mask_account(acc):
    if not acc:
        return "-"
    if len(acc) >= 7:
        return acc[:3] + "****" + acc[-4:]
    return acc[:2] + "***"


def mask_password(pwd):
    if not pwd:
        return ""
    return "•" * min(12, max(6, len(pwd)))


class BatchPasteDialog(ctk.CTkToplevel):
    """批量粘贴导入账号弹窗。"""

    def __init__(self, master, on_import):
        super().__init__(master)
        self.on_import = on_import
        self.title("批量粘贴导入账号")
        self.geometry("560x440")
        self.resizable(True, True)
        self.configure(fg_color=PALETTE["bg"])
        self.transient(master)
        self.grab_set()

        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=18, pady=16)

        ctk.CTkLabel(
            wrap, text="批量粘贴账号密码",
            font=(FONT_FAMILY, 16, "bold"), text_color=PALETTE["text"],
        ).pack(anchor="w")

        ctk.CTkLabel(
            wrap,
            text="支持格式：账号----密码[----备注]、账号,密码、账号 密码，或「账号:xxx 密码:yyy」/ 多行键值。",
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"], justify="left",
        ).pack(anchor="w", pady=(4, 10))

        self.box = ctk.CTkTextbox(
            wrap, font=(MONO_FONT, 12), corner_radius=10,
            border_width=1, border_color=PALETTE["border"],
            fg_color=PALETTE["card"], text_color=PALETTE["text"],
        )
        self.box.pack(fill="both", expand=True)

        self.preview_lbl = ctk.CTkLabel(
            wrap, text="等待粘贴…", font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        )
        self.preview_lbl.pack(anchor="w", pady=(8, 8))

        self.box.bind("<KeyRelease>", self._update_preview)

        btns = ctk.CTkFrame(wrap, fg_color="transparent")
        btns.pack(fill="x")
        ctk.CTkButton(
            btns, text="取消", width=90, height=34, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["border"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 13), command=self.destroy,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            btns, text="导入账号", width=110, height=34, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 13, "bold"), command=self._confirm,
        ).pack(side="right")

    def _update_preview(self, _event=None):
        items = parse_accounts_text(self.box.get("1.0", "end"))
        self.preview_lbl.configure(
            text=f"已识别 {len(items)} 组有效账号" if items else "暂未识别到有效账号",
            text_color=PALETTE["success"] if items else PALETTE["muted"],
        )

    def _confirm(self):
        items = parse_accounts_text(self.box.get("1.0", "end"))
        if not items:
            messagebox.showwarning(APP_TITLE, "未解析到有效账号，请检查格式。", parent=self)
            return
        self.on_import(items)
        self.destroy()


class EditAccountDialog(ctk.CTkToplevel):
    """编辑单条账号弹窗。"""

    def __init__(self, master, item, on_save):
        super().__init__(master)
        self.on_save = on_save
        self.title("编辑账号")
        self.geometry("420x285")
        self.resizable(False, False)
        self.configure(fg_color=PALETTE["bg"])
        self.transient(master)
        self.grab_set()

        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=20, pady=18)

        self.v_acc = tk.StringVar(value=item.get("account", ""))
        self.v_pwd = tk.StringVar(value=item.get("password", ""))
        self.v_rmk = tk.StringVar(value=item.get("remark", ""))

        for label, var, show in (("账号 / 手机号", self.v_acc, ""),
                                 ("密码", self.v_pwd, ""),
                                 ("备注（可选）", self.v_rmk, "")):
            ctk.CTkLabel(
                wrap, text=label, font=(FONT_FAMILY, 12, "bold"), text_color=PALETTE["text"],
            ).pack(anchor="w", pady=(6, 2))
            ctk.CTkEntry(
                wrap, textvariable=var, show=show, height=34, corner_radius=8,
                font=(FONT_FAMILY, 13), fg_color=PALETTE["card"],
                border_color=PALETTE["border"], text_color=PALETTE["text"],
            ).pack(fill="x")

        btns = ctk.CTkFrame(wrap, fg_color="transparent")
        btns.pack(fill="x", pady=(16, 0))
        ctk.CTkButton(
            btns, text="取消", width=84, height=34, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["border"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 13), command=self.destroy,
        ).pack(side="right", padx=(8, 0))
        ctk.CTkButton(
            btns, text="保存修改", width=104, height=34, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 13, "bold"), command=self._save,
        ).pack(side="right")

    def _save(self):
        acc = self.v_acc.get().strip()
        pwd = self.v_pwd.get().strip()
        rmk = self.v_rmk.get().strip()
        if not acc or not pwd:
            messagebox.showwarning(APP_TITLE, "账号和密码不能为空。", parent=self)
            return
        self.on_save({"account": acc, "password": pwd, "remark": rmk})
        self.destroy()


def _format_mb(size_bytes):
    if not size_bytes or size_bytes <= 0:
        return "未知大小"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class UpdateDialog(ctk.CTkToplevel):
    """在线更新详情与下载进度弹窗。"""

    def __init__(self, app, release: ReleaseInfo):
        super().__init__(app.root)
        self.app = app
        self.release = release
        self.dl_queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.downloading = False
        self._closing = False

        self.title("发现新版本")
        self.geometry("520x440")
        self.minsize(480, 390)
        self.resizable(True, True)
        self.configure(fg_color=PALETTE["bg"])
        self.transient(app.root)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._on_later)

        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=20, pady=16)

        hdr = ctk.CTkFrame(wrap, fg_color="transparent")
        hdr.pack(fill="x")
        ctk.CTkLabel(
            hdr, text="发现新版本", font=(FONT_FAMILY, 18, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        ctk.CTkLabel(
            hdr, text=f"v{APP_VERSION}  →  v{release.version}",
            font=(MONO_FONT, 13, "bold"), text_color=PALETTE["primary"],
            fg_color=PALETTE["nav_active"], corner_radius=7, padx=10, pady=3,
        ).pack(side="right")

        meta_parts = []
        if release.published_at:
            meta_parts.append(f"发布时间：{release.published_at[:10]}")
        if is_frozen():
            meta_parts.append(f"安装包：{_format_mb(release.exe_size)}")
        else:
            meta_parts.append("当前为源码运行模式")
        ctk.CTkLabel(
            wrap, text="  ·  ".join(meta_parts),
            font=(FONT_FAMILY, 11), text_color=PALETTE["muted"], anchor="w",
        ).pack(fill="x", pady=(6, 4))

        tip_text = (
            "将自动下载新版 exe、校验 SHA-256 并覆盖重启（保留全部本地账号与配置）。"
            if is_frozen()
            else "将自动同步最新源码并重启（保留本地 config.json 与账号配置）。"
        )
        ctk.CTkLabel(
            wrap, text=tip_text,
            font=(FONT_FAMILY, 11), text_color=PALETTE["success"], anchor="w",
            wraplength=470, justify="left",
        ).pack(fill="x", pady=(0, 8))

        self.notes_box = ctk.CTkTextbox(
            wrap, font=(FONT_FAMILY, 12), corner_radius=10,
            border_width=1, border_color=PALETTE["border"],
            fg_color=PALETTE["card"], text_color=PALETTE["text"], wrap="word",
        )
        self.notes_box.pack(fill="both", expand=True)
        self.notes_box.insert("1.0", release.body or "无更新说明")
        self.notes_box.configure(state="disabled")

        self.prog_bar = ctk.CTkProgressBar(
            wrap, height=6, corner_radius=3,
            fg_color=PALETTE["border"], progress_color=PALETTE["primary"],
        )
        self.prog_bar.pack(fill="x", pady=(10, 4))
        self.prog_bar.set(0)

        self.lbl_status = ctk.CTkLabel(
            wrap, text="准备就绪", font=(FONT_FAMILY, 11),
            text_color=PALETTE["muted"], anchor="w",
        )
        self.lbl_status.pack(fill="x", pady=(0, 10))

        btns = ctk.CTkFrame(wrap, fg_color="transparent")
        btns.pack(fill="x")

        self.btn_skip = ctk.CTkButton(
            btns, text="跳过此版本", width=88, height=34, corner_radius=8,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["muted"], font=(FONT_FAMILY, 12),
            command=self._on_skip,
        )
        self.btn_skip.pack(side="left")

        self.btn_open = ctk.CTkButton(
            btns, text="打开 Release 页面", width=116, height=34, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["border"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self._on_open_release,
        )
        self.btn_open.pack(side="left", padx=(6, 0))

        self.btn_update = ctk.CTkButton(
            btns, text="立即更新并重启", width=124, height=34, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 12, "bold"), command=self._on_start_update,
        )
        self.btn_update.pack(side="right", padx=(6, 0))

        self.btn_later = ctk.CTkButton(
            btns, text="稍后再说", width=80, height=34, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["border"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self._on_later,
        )
        self.btn_later.pack(side="right")

        self.after(80, self._poll_download)

    def _on_open_release(self):
        if self.release.html_url:
            webbrowser.open(self.release.html_url)

    def _on_skip(self):
        if self.downloading:
            return
        self.app.cfg["skipped_version"] = self.release.version
        self.app._save_cfg()
        self.app._reset_sidebar_update_btn()
        self.app.lbl_update_status.configure(
            text=f"已跳过 v{self.release.version}（当前 v{APP_VERSION}）",
            text_color=PALETTE["muted"],
        )
        self._close()

    def _on_later(self):
        if self.downloading:
            self.cancel_event.set()
            self.lbl_status.configure(text="正在取消下载…", text_color=PALETTE["warn"])
            return
        self._close()

    def _close(self):
        if self._closing:
            return
        self._closing = True
        if self.app._update_dialog is self:
            self.app._update_dialog = None
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _on_start_update(self):
        if self.downloading:
            return
        if self.app.worker and self.app.worker.is_alive():
            messagebox.showwarning(
                APP_TITLE, "当前仍有批量任务正在运行，请先停止任务后再更新。", parent=self,
            )
            return

        self.app._save_cfg()
        token = self.app.var_update_token.get().strip()
        mirror = self.app.var_update_mirror.get().strip()

        self.downloading = True
        self.cancel_event = threading.Event()
        self.btn_update.configure(state="disabled", text="更新中…")
        self.btn_skip.configure(state="disabled")
        self.btn_later.configure(text="取消下载")
        self.prog_bar.set(0)
        self.lbl_status.configure(text="正在连接下载源…", text_color=PALETTE["primary"])

        def _worker():
            try:
                def _prog(done, total):
                    self.dl_queue.put(("progress", (done, total)))

                if is_frozen():
                    new_exe = current_exe_path() + ".new"
                    download_release_exe(
                        self.release,
                        new_exe,
                        token=token,
                        mirror_prefix=mirror,
                        on_progress=_prog,
                        cancel_event=self.cancel_event,
                    )
                    self.dl_queue.put(("ready_exe", new_exe))
                else:
                    mode = apply_source_update(
                        APP_DIR,
                        self.release,
                        token=token,
                        mirror_prefix=mirror,
                        on_progress=_prog,
                        cancel_event=self.cancel_event,
                    )
                    self.dl_queue.put(("ready_src", mode))
            except UpdateError as e:
                self.dl_queue.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001
                self.dl_queue.put(("error", f"更新失败：{e}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _poll_download(self):
        if self._closing:
            return
        try:
            while True:
                kind, payload = self.dl_queue.get_nowait()
                if kind == "progress":
                    done, total = payload
                    if is_frozen():
                        if total and total > 0:
                            frac = min(1.0, done / total)
                            self.prog_bar.set(frac)
                            pct = int(frac * 100)
                            if frac >= 1.0:
                                self.lbl_status.configure(
                                    text="正在校验 SHA-256…", text_color=PALETTE["primary"],
                                )
                            else:
                                self.lbl_status.configure(
                                    text=f"正在下载 {_format_mb(done)} / {_format_mb(total)} ({pct}%)",
                                    text_color=PALETTE["primary"],
                                )
                        else:
                            self.lbl_status.configure(
                                text=f"正在下载 {_format_mb(done)}…", text_color=PALETTE["primary"],
                            )
                    else:
                        if total and total > 0:
                            frac = min(1.0, done / total)
                            self.prog_bar.set(frac)
                            self.lbl_status.configure(
                                text=f"正在同步源码 ({int(frac * 100)}%)…",
                                text_color=PALETTE["primary"],
                            )
                        else:
                            self.lbl_status.configure(
                                text=f"正在下载源码包 {_format_mb(done)}…",
                                text_color=PALETTE["primary"],
                            )
                elif kind == "ready_exe":
                    self.prog_bar.set(1.0)
                    self.lbl_status.configure(
                        text="校验通过，正在启动替换程序并重启…", text_color=PALETTE["success"],
                    )
                    try:
                        launch_exe_updater(payload)
                    except Exception as e:  # noqa: BLE001
                        self._reset_after_error(f"启动替换脚本失败：{e}")
                        return
                    self.app._save_cfg()
                    self._close()
                    self.app.root.destroy()
                    return
                elif kind == "ready_src":
                    self.prog_bar.set(1.0)
                    self.lbl_status.configure(
                        text=f"源码已更新（{payload}），正在重启…", text_color=PALETTE["success"],
                    )
                    try:
                        relaunch_source_app(os.path.abspath(__file__))
                    except Exception as e:  # noqa: BLE001
                        self._reset_after_error(f"更新已完成，但自动重启失败：{e}\n请手动重新打开软件。")
                        return
                    self.app._save_cfg()
                    self._close()
                    self.app.root.destroy()
                    return
                elif kind == "error":
                    self._reset_after_error(payload)
                    return
        except queue.Empty:
            pass
        if not self._closing:
            self.after(80, self._poll_download)

    def _reset_after_error(self, msg):
        self.downloading = False
        self.btn_update.configure(state="normal", text="立即更新并重启")
        self.btn_skip.configure(state="normal")
        self.btn_later.configure(text="稍后再说")
        self.lbl_status.configure(text=_clip_text(msg, 46), text_color=PALETTE["danger"])
        if msg != "已取消下载。":
            messagebox.showwarning(APP_TITLE, msg, parent=self)


class App:
    def __init__(self, root: ctk.CTk):
        self.root = root
        self.cfg = load_config()
        ctk.set_appearance_mode(self.cfg.get("appearance", "light"))
        ctk.set_default_color_theme("blue")

        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.vm_refreshing = False
        self.tasks = []
        self.last_icons_map = {}
        self.last_run_ads_only = False
        self.vm_info = {}       # {idx: dict}
        self.vm_vars = {}       # {idx: BooleanVar}
        self.vm_order = []
        self.vm_col_widgets = {}
        self.task_widgets = {}
        self._board_scrollable = False
        self.show_pwd_all = False
        self.active_page = "dashboard"
        self.latest_release = None
        self.update_checking = False
        self._update_dialog = None

        try:
            cleanup_old_update_files(app_dir=APP_DIR)
        except Exception:  # noqa: BLE001
            pass

        root.title(APP_TITLE)
        root.geometry("1200x800")
        root.minsize(1020, 680)
        root.configure(fg_color=PALETTE["bg"])
        ico = _resource_path("app.ico")
        if os.path.exists(ico):
            try:
                root.iconbitmap(ico)
            except Exception:  # noqa: BLE001
                pass
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._init_vars()
        self._build_layout()
        self._switch_page("dashboard")
        self._refresh_account_views()
        self._update_path_status()

        root.after(100, self._poll)
        self.refresh_vms()
        if self.var_auto_update.get():
            root.after(2000, lambda: self.check_updates(silent=True))

    # ---------------- 变量初始化 ----------------
    def _init_vars(self):
        self.var_mumu = tk.StringVar(value=self.cfg["mumu_dir"])
        self.var_adb = tk.StringVar(value=self.cfg["adb_path"])
        self.var_acc_file = tk.StringVar(value=self.cfg["acc_file"])
        self.var_acc_source = tk.StringVar(value=self.cfg["acc_source"])
        self.var_open_main = tk.BooleanVar(value=bool(self.cfg["open_main"]))
        self.var_keptlive = tk.BooleanVar(value=bool(self.cfg.get("auto_keptlive", True)))
        self.var_upgrade = tk.BooleanVar(value=bool(self.cfg["do_upgrade"]))
        self.var_ads = tk.BooleanVar(value=bool(self.cfg["do_ads"]))
        self.var_parallel = tk.BooleanVar(value=bool(self.cfg["parallel"]))
        self.var_dark = tk.BooleanVar(value=(self.cfg.get("appearance") == "dark"))
        self.var_auto_update = tk.BooleanVar(value=bool(self.cfg.get("auto_check_update", True)))
        self.var_update_mirror = tk.StringVar(value=str(self.cfg.get("update_mirror", "")))
        self.var_update_token = tk.StringVar(value=str(self.cfg.get("update_token", "")))

    def _save_cfg(self):
        self.cfg["mumu_dir"] = self.var_mumu.get().strip()
        self.cfg["adb_path"] = self.var_adb.get().strip()
        self.cfg["acc_file"] = self.var_acc_file.get().strip()
        self.cfg["acc_source"] = self.var_acc_source.get()
        self.cfg["open_main"] = bool(self.var_open_main.get())
        self.cfg["auto_keptlive"] = bool(self.var_keptlive.get())
        self.cfg["do_upgrade"] = bool(self.var_upgrade.get())
        self.cfg["do_ads"] = bool(self.var_ads.get())
        self.cfg["parallel"] = bool(self.var_parallel.get())
        self.cfg["appearance"] = "dark" if self.var_dark.get() else "light"
        self.cfg["auto_check_update"] = bool(self.var_auto_update.get())
        self.cfg["update_mirror"] = self.var_update_mirror.get().strip()
        self.cfg["update_token"] = self.var_update_token.get().strip()
        if self.vm_vars:
            self.cfg["selected_vms"] = [
                self.vm_info[i].get("name", f"实例{i}")
                for i, v in sorted(self.vm_vars.items()) if v.get() and i in self.vm_info
            ]
        try:
            save_config(self.cfg)
        except OSError as e:
            self.log(f"保存配置失败: {e}")

    # ---------------- 主框架 ----------------
    def _build_layout(self):
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)

        # 左侧导航栏
        self.sidebar = ctk.CTkFrame(
            self.root, width=216, corner_radius=0,
            fg_color=PALETTE["sidebar"], border_width=0,
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        # 右侧分隔线效果
        sep = ctk.CTkFrame(self.sidebar, width=1, fg_color=PALETTE["border"])
        sep.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")

        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(22, 18))

        logo_badge = ctk.CTkFrame(
            brand, width=38, height=38, corner_radius=10, fg_color=PALETTE["primary"],
        )
        logo_badge.pack(side="left")
        logo_badge.pack_propagate(False)
        ctk.CTkLabel(
            logo_badge, text="无", font=(FONT_FAMILY, 18, "bold"), text_color="#FFFFFF",
        ).place(relx=0.5, rely=0.5, anchor="center")

        brand_txt = ctk.CTkFrame(brand, fg_color="transparent")
        brand_txt.pack(side="left", padx=(10, 0))
        ctk.CTkLabel(
            brand_txt, text="无忧计划", font=(FONT_FAMILY, 16, "bold"),
            text_color=PALETTE["text"],
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand_txt, text=f"MuMu 批量助手 v{APP_VERSION}", font=(FONT_FAMILY, 11),
            text_color=PALETTE["muted"],
        ).pack(anchor="w")

        self.nav_btns = {}
        nav_items = [
            ("dashboard", "▶  批量控制台"),
            ("accounts", "🔑  账号密码管理"),
            ("settings", "⚙  路径与设置"),
        ]
        nav_wrap = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        nav_wrap.pack(fill="x", padx=12, pady=(4, 0))
        for key, text in nav_items:
            b = ctk.CTkButton(
                nav_wrap, text=text, anchor="w", height=40, corner_radius=10,
                font=(FONT_FAMILY, 13, "bold"),
                fg_color="transparent", hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["text"],
                command=lambda k=key: self._switch_page(k),
            )
            b.pack(fill="x", pady=3)
            self.nav_btns[key] = b

        # 底部状态与主题卡片
        side_bot = ctk.CTkFrame(
            self.sidebar, corner_radius=12, fg_color=PALETTE["card_alt"],
            border_width=1, border_color=PALETTE["border"],
        )
        side_bot.pack(side="bottom", fill="x", padx=14, pady=16)

        self.lbl_side_acc = ctk.CTkLabel(
            side_bot, text="内置账号: 0 组", font=(FONT_FAMILY, 12, "bold"),
            text_color=PALETTE["text"], anchor="w",
        )
        self.lbl_side_acc.pack(fill="x", padx=12, pady=(10, 2))
        self.lbl_side_src = ctk.CTkLabel(
            side_bot, text="来源: 内置账号库", font=(FONT_FAMILY, 11),
            text_color=PALETTE["muted"], anchor="w",
        )
        self.lbl_side_src.pack(fill="x", padx=12, pady=(0, 8))

        ctk.CTkSwitch(
            side_bot, text="深色模式", variable=self.var_dark,
            font=(FONT_FAMILY, 12), text_color=PALETTE["text"],
            progress_color=PALETTE["primary"],
            command=self._toggle_theme,
        ).pack(anchor="w", padx=12, pady=(0, 8))

        ctk.CTkFrame(side_bot, height=1, fg_color=PALETTE["border"]).pack(fill="x", padx=12, pady=(0, 7))
        ver_row = ctk.CTkFrame(side_bot, fg_color="transparent")
        ver_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(
            ver_row, text=f"v{APP_VERSION}", font=(MONO_FONT, 11),
            text_color=PALETTE["muted"],
        ).pack(side="left")
        self.btn_check_update = ctk.CTkButton(
            ver_row, text="检查更新", width=92, height=26, corner_radius=7,
            fg_color=PALETTE["card"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 11), command=self._on_sidebar_update_click,
        )
        self.btn_check_update.pack(side="right")

        # 右侧主内容区
        self.content = ctk.CTkFrame(self.root, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew", padx=18, pady=16)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self.pages = {}
        self.pages["dashboard"] = self._build_dashboard_page()
        self.pages["accounts"] = self._build_accounts_page()
        self.pages["settings"] = self._build_settings_page()

    def _switch_page(self, key):
        self.active_page = key
        for k, frame in self.pages.items():
            if k == key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()
        for k, btn in self.nav_btns.items():
            if k == key:
                btn.configure(fg_color=PALETTE["nav_active"], text_color=PALETTE["primary"])
            else:
                btn.configure(fg_color="transparent", text_color=PALETTE["text"])

    def _toggle_theme(self):
        mode = "dark" if self.var_dark.get() else "light"
        ctk.set_appearance_mode(mode)
        self._save_cfg()

    # ---------------- 页面 1：批量控制台 ----------------
    def _build_dashboard_page(self):
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=5)
        page.grid_rowconfigure(4, weight=1, minsize=95)

        # 1. 顶部标题与操作按钮栏
        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.pack(side="left")
        ctk.CTkLabel(
            title_box, text="批量控制台", font=(FONT_FAMILY, 20, "bold"),
            text_color=PALETTE["text"],
        ).pack(anchor="w")
        self.lbl_substatus = ctk.CTkLabel(
            title_box, text="就绪 — 请勾选模拟器实例后开始任务",
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        )
        self.lbl_substatus.pack(anchor="w")

        act_bar = ctk.CTkFrame(header, fg_color="transparent")
        act_bar.pack(side="right")

        self.btn_start = ctk.CTkButton(
            act_bar, text="▶ 开始批量打开", width=114, height=34, corner_radius=9,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 11, "bold"), command=self.start,
        )
        self.btn_start.pack(side="left", padx=(0, 5))

        self.btn_running = ctk.CTkButton(
            act_bar, text="仅处理已开机", width=92, height=34, corner_radius=9,
            fg_color=PALETTE["card"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 11), command=self.start_running,
        )
        self.btn_running.pack(side="left", padx=(0, 5))

        self.btn_ads_now = ctk.CTkButton(
            act_bar, text="一键开启看广告", width=104, height=34, corner_radius=9,
            fg_color=PALETTE["nav_active"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["primary"], border_width=1, border_color=PALETTE["primary"],
            font=(FONT_FAMILY, 11, "bold"), command=self.start_ads_only,
        )
        self.btn_ads_now.pack(side="left", padx=(0, 5))

        self.btn_check = ctk.CTkButton(
            act_bar, text="只打开检查", width=80, height=34, corner_radius=9,
            fg_color=PALETTE["card"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 11), command=self.start_check,
        )
        self.btn_check.pack(side="left", padx=(0, 5))

        self.btn_retry_fail = ctk.CTkButton(
            act_bar, text="重试失败项", width=80, height=34, corner_radius=9,
            fg_color=PALETTE["card"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["warn"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 11, "bold"), state="disabled",
            command=self.retry_failed,
        )
        self.btn_retry_fail.pack(side="left", padx=(0, 5))

        self.btn_stop = ctk.CTkButton(
            act_bar, text="■ 停止", width=62, height=34, corner_radius=9,
            fg_color=PALETTE["card"], hover_color=PALETTE["danger_hover"],
            text_color=PALETTE["muted"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 11, "bold"), state="disabled", command=self.stop,
        )
        self.btn_stop.pack(side="left")

        # 2. KPI 统计卡片 + 进度条
        kpi_row = ctk.CTkFrame(page, fg_color="transparent")
        kpi_row.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        for col in range(4):
            kpi_row.grid_columnconfigure(col, weight=1)

        self.kpi_labels = {}
        kpi_defs = [
            ("total", "总分身任务", "0", PALETTE["text"]),
            ("ok", "已完成", "0", PALETTE["success"]),
            ("run", "运行中", "0", PALETTE["primary"]),
            ("fail", "失败", "0", PALETTE["danger"]),
        ]
        for idx, (k, title, val, color) in enumerate(kpi_defs):
            card = ctk.CTkFrame(
                kpi_row, corner_radius=12, fg_color=PALETTE["card"],
                border_width=1, border_color=PALETTE["border"],
            )
            card.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else 8, 0))
            ctk.CTkLabel(
                card, text=title, font=(FONT_FAMILY, 11), text_color=PALETTE["muted"],
                height=16,
            ).pack(anchor="w", padx=14, pady=(5, 0))
            lbl = ctk.CTkLabel(
                card, text=val, font=(FONT_FAMILY, 18, "bold"), text_color=color,
                height=24,
            )
            lbl.pack(anchor="w", padx=14, pady=(0, 4))
            self.kpi_labels[k] = lbl

        # 3. 实例选择与运行选项卡片
        ctrl_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        ctrl_card.grid(row=2, column=0, sticky="ew", pady=(0, 8))

        vm_top = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        vm_top.pack(fill="x", padx=14, pady=(9, 4))
        ctk.CTkLabel(
            vm_top, text="MuMu 模拟器实例", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")

        self.lbl_vm_summary = ctk.CTkLabel(
            vm_top, text="正在自动识别…", font=(FONT_FAMILY, 12),
            text_color=PALETTE["primary"],
        )
        self.lbl_vm_summary.pack(side="left", padx=(10, 0))

        self.btn_refresh = ctk.CTkButton(
            vm_top, text="↻ 刷新实例", width=90, height=28, corner_radius=7,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self.refresh_vms,
        )
        self.btn_refresh.pack(side="right")

        self.btn_shutdown_all = ctk.CTkButton(
            vm_top, text="一键关闭所有虚拟机", width=132, height=28, corner_radius=7,
            fg_color=("#FEE2E2", "#450A0A"), hover_color=("#FECACA", "#7F1D1D"),
            text_color=PALETTE["danger"], border_width=1,
            border_color=("#FCA5A5", "#7F1D1D"),
            font=(FONT_FAMILY, 11, "bold"), command=self.shutdown_all_vms,
        )
        self.btn_shutdown_all.pack(side="right", padx=(0, 6))

        ctk.CTkButton(
            vm_top, text="仅选已开机", width=86, height=28, corner_radius=7,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["primary"], font=(FONT_FAMILY, 12),
            command=self._select_running_vms,
        ).pack(side="right", padx=(0, 4))

        ctk.CTkButton(
            vm_top, text="全不选", width=62, height=28, corner_radius=7,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["muted"], font=(FONT_FAMILY, 12),
            command=self._select_none_vms,
        ).pack(side="right", padx=(0, 2))

        ctk.CTkButton(
            vm_top, text="全选", width=52, height=28, corner_radius=7,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["muted"], font=(FONT_FAMILY, 12),
            command=self._select_all_vms,
        ).pack(side="right", padx=(0, 2))

        self.vm_frame = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        self.vm_frame.pack(fill="x", padx=14, pady=(0, 6))

        # 分隔线
        ctk.CTkFrame(ctrl_card, height=1, fg_color=PALETTE["border"]).pack(fill="x", padx=14)

        opt_row = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        opt_row.pack(fill="x", padx=14, pady=(8, 9))

        for txt, var in (
            ("先启动 MuMu", self.var_open_main),
            ("自动开启后台保活", self.var_keptlive),
            ("自动点「立即升级」", self.var_upgrade),
            ("AI 自动看广告", self.var_ads),
            ("多实例并行", self.var_parallel),
        ):
            ctk.CTkSwitch(
                opt_row, text=txt, variable=var, font=(FONT_FAMILY, 11),
                text_color=PALETTE["text"], progress_color=PALETTE["primary"],
                command=self._save_cfg,
            ).pack(side="left", padx=(0, 14))

        # 4. 任务看板卡片（4 列 × 每列 5 个一页全显）
        task_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        task_card.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
        task_card.grid_columnconfigure(0, weight=1)
        task_card.grid_rowconfigure(2, weight=1)

        task_hdr = ctk.CTkFrame(task_card, fg_color="transparent")
        task_hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 3))
        ctk.CTkLabel(
            task_hdr, text="分身任务进度（4列全显）", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        self.lbl_prog = ctk.CTkLabel(
            task_hdr, text="0 / 0", font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        )
        self.lbl_prog.pack(side="right")

        self.progress = ctk.CTkProgressBar(
            task_card, height=5, corner_radius=3,
            fg_color=PALETTE["border"], progress_color=PALETTE["primary"],
        )
        self.progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 6))
        self.progress.set(0)

        self.task_board_host = ctk.CTkFrame(task_card, fg_color="transparent")
        self.task_board_host.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 8))
        self.task_board_host.grid_columnconfigure(0, weight=1)
        self.task_board_host.grid_rowconfigure(0, weight=1)
        self._render_empty_board()

        # 5. 日志卡片
        log_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        log_card.grid(row=4, column=0, sticky="nsew")
        log_card.grid_columnconfigure(0, weight=1)
        log_card.grid_rowconfigure(1, weight=1)

        log_hdr = ctk.CTkFrame(log_card, fg_color="transparent")
        log_hdr.grid(row=0, column=0, sticky="ew", padx=14, pady=(6, 3))
        ctk.CTkLabel(
            log_hdr, text="运行日志", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")

        ctk.CTkButton(
            log_hdr, text="清空", width=56, height=24, corner_radius=6,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["muted"], font=(FONT_FAMILY, 11),
            command=self.clear_log,
        ).pack(side="right")
        ctk.CTkButton(
            log_hdr, text="复制日志", width=72, height=24, corner_radius=6,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["primary"], font=(FONT_FAMILY, 11),
            command=self._copy_log,
        ).pack(side="right", padx=(0, 4))

        self.txt = ctk.CTkTextbox(
            log_card, height=80, font=(MONO_FONT, 11), corner_radius=8,
            fg_color=PALETTE["card_alt"], text_color=PALETTE["text"],
            border_width=1, border_color=PALETTE["border"], wrap="word",
        )
        self.txt.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        self.txt.configure(state="disabled")

        return page

    # ---------------- 页面 2：内置账号密码管理 ----------------
    def _build_accounts_page(self):
        page = ctk.CTkFrame(self.content, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        # 顶栏
        hdr = ctk.CTkFrame(page, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 12))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left")
        ctk.CTkLabel(
            left, text="账号密码管理", font=(FONT_FAMILY, 20, "bold"),
            text_color=PALETTE["text"],
        ).pack(anchor="w")
        ctk.CTkLabel(
            left, text="内置管理登录账号密码，自动本地保存；分身数量大于账号数时按顺序循环分配。",
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        ).pack(anchor="w")

        self.seg_source = ctk.CTkSegmentedButton(
            hdr, values=["使用内置账号库", "使用外部 txt 文件"],
            font=(FONT_FAMILY, 12, "bold"), height=34, corner_radius=9,
            selected_color=PALETTE["primary"], selected_hover_color=PALETTE["primary_hover"],
            command=self._on_source_switch,
        )
        self.seg_source.set("使用内置账号库" if self.var_acc_source.get() == "builtin" else "使用外部 txt 文件")
        self.seg_source.pack(side="right")

        # 快速新增卡片
        add_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        add_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))

        ctk.CTkLabel(
            add_card, text="快速添加账号", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(anchor="w", padx=16, pady=(12, 8))

        form = ctk.CTkFrame(add_card, fg_color="transparent")
        form.pack(fill="x", padx=16, pady=(0, 10))
        form.grid_columnconfigure(0, weight=2)
        form.grid_columnconfigure(1, weight=2)
        form.grid_columnconfigure(2, weight=2)

        self.ent_new_acc = ctk.CTkEntry(
            form, placeholder_text="手机号 / 账号", height=36, corner_radius=8,
            font=(FONT_FAMILY, 13), fg_color=PALETTE["card_alt"],
            border_color=PALETTE["border"], text_color=PALETTE["text"],
        )
        self.ent_new_acc.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.ent_new_pwd = ctk.CTkEntry(
            form, placeholder_text="登录密码", show="•", height=36, corner_radius=8,
            font=(FONT_FAMILY, 13), fg_color=PALETTE["card_alt"],
            border_color=PALETTE["border"], text_color=PALETTE["text"],
        )
        self.ent_new_pwd.grid(row=0, column=1, sticky="ew", padx=(0, 8))

        self.ent_new_rmk = ctk.CTkEntry(
            form, placeholder_text="备注（可选，如 mumu1 主号）", height=36, corner_radius=8,
            font=(FONT_FAMILY, 13), fg_color=PALETTE["card_alt"],
            border_color=PALETTE["border"], text_color=PALETTE["text"],
        )
        self.ent_new_rmk.grid(row=0, column=2, sticky="ew", padx=(0, 8))

        self.ent_new_pwd.bind("<Return>", lambda _e: self._add_account_from_form())
        self.ent_new_rmk.bind("<Return>", lambda _e: self._add_account_from_form())

        self.var_show_new_pwd = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            form, text="显示", width=56, variable=self.var_show_new_pwd,
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
            command=lambda: self.ent_new_pwd.configure(
                show="" if self.var_show_new_pwd.get() else "•"
            ),
        ).grid(row=0, column=3, padx=(0, 8))

        ctk.CTkButton(
            form, text="+ 添加账号", width=106, height=36, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 13, "bold"), command=self._add_account_from_form,
        ).grid(row=0, column=4)

        # 工具操作栏
        tools = ctk.CTkFrame(add_card, fg_color="transparent")
        tools.pack(fill="x", padx=16, pady=(0, 12))

        ctk.CTkButton(
            tools, text="批量粘贴导入", height=30, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self._open_batch_paste,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            tools, text="从 txt 导入", height=30, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self._import_txt_to_builtin,
        ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            tools, text="导出为 txt", height=30, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=self._export_builtin_txt,
        ).pack(side="left", padx=(0, 8))

        self.btn_toggle_pwds = ctk.CTkButton(
            tools, text="显示全部密码", height=30, corner_radius=8,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["primary"], font=(FONT_FAMILY, 12),
            command=self._toggle_show_all_pwds,
        )
        self.btn_toggle_pwds.pack(side="left")

        ctk.CTkButton(
            tools, text="清空全部", width=80, height=30, corner_radius=8,
            fg_color="transparent", hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["danger"], font=(FONT_FAMILY, 12),
            command=self._clear_all_accounts,
        ).pack(side="right")

        # 账号列表卡片
        list_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        list_card.grid(row=2, column=0, sticky="nsew")
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(1, weight=1)

        list_hdr = ctk.CTkFrame(list_card, fg_color="transparent")
        list_hdr.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        self.lbl_acc_count = ctk.CTkLabel(
            list_hdr, text="内置账号列表（0 组）", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        )
        self.lbl_acc_count.pack(side="left")
        self.lbl_acc_mode_tip = ctk.CTkLabel(
            list_hdr, text="", font=(FONT_FAMILY, 11), text_color=PALETTE["muted"],
        )
        self.lbl_acc_mode_tip.pack(side="right")

        self.acc_scroll = ctk.CTkScrollableFrame(
            list_card, fg_color="transparent", corner_radius=8,
        )
        self.acc_scroll.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 12))

        return page

    # ---------------- 页面 3：系统设置 ----------------
    def _build_settings_page(self):
        outer = ctk.CTkFrame(self.content, fg_color="transparent")
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(0, weight=1)

        page = ctk.CTkScrollableFrame(outer, fg_color="transparent")
        page.grid(row=0, column=0, sticky="nsew")
        page.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            page, text="路径与系统设置", font=(FONT_FAMILY, 20, "bold"),
            text_color=PALETTE["text"],
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))
        ctk.CTkLabel(
            page, text="修改后会自动保存到本地 config.json，下次启动无需重复配置。",
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        ).grid(row=1, column=0, sticky="w", pady=(0, 12))

        card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        card.grid(row=2, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        rows = [
            ("MuMu 安装目录", self.var_mumu, self._pick_mumu, "mumu"),
            ("adb.exe 路径", self.var_adb, self._pick_adb, "adb"),
            ("外部账号文件", self.var_acc_file, self._pick_acc_file, "acc"),
        ]
        self.path_badges = {}
        for r, (label, var, cmd, key) in enumerate(rows):
            ctk.CTkLabel(
                card, text=label, font=(FONT_FAMILY, 13, "bold"),
                text_color=PALETTE["text"], width=120, anchor="w",
            ).grid(row=r, column=0, padx=(16, 8), pady=12, sticky="w")

            ent = ctk.CTkEntry(
                card, textvariable=var, height=36, corner_radius=8,
                font=(FONT_FAMILY, 12), fg_color=PALETTE["card_alt"],
                border_color=PALETTE["border"], text_color=PALETTE["text"],
            )
            ent.grid(row=r, column=1, sticky="ew", pady=12)
            ent.bind("<FocusOut>", lambda _e: self._on_path_changed())

            badge = ctk.CTkLabel(
                card, text="", width=64, font=(FONT_FAMILY, 11, "bold"),
            )
            badge.grid(row=r, column=2, padx=(8, 4), pady=12)
            self.path_badges[key] = badge

            ctk.CTkButton(
                card, text="浏览…", width=78, height=34, corner_radius=8,
                fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
                font=(FONT_FAMILY, 12), command=cmd,
            ).grid(row=r, column=3, padx=(4, 16), pady=12)

        # 快捷操作与配置路径信息
        info_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        info_card.grid(row=3, column=0, sticky="ew", pady=(12, 0))

        info_hdr = ctk.CTkFrame(info_card, fg_color="transparent")
        info_hdr.pack(fill="x", padx=16, pady=(12, 6))
        ctk.CTkLabel(
            info_hdr, text="跨电脑自适应与配置文件", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        ctk.CTkButton(
            info_hdr, text="自动探测本机 MuMu 路径", height=30, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 12, "bold"), command=self._auto_detect_paths,
        ).pack(side="right")

        ctk.CTkLabel(
            info_card,
            text=f"本地配置文件：{CONFIG_PATH}\n更换电脑时，直接复制整个工具目录即可自动带走内置账号，并自动探测新电脑的 MuMu 路径与设备数量。",
            font=(FONT_FAMILY, 11), text_color=PALETTE["muted"], justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 12))

        # 在线更新设置卡片
        upd_card = ctk.CTkFrame(
            page, corner_radius=12, fg_color=PALETTE["card"],
            border_width=1, border_color=PALETTE["border"],
        )
        upd_card.grid(row=4, column=0, sticky="ew", pady=(12, 4))

        upd_hdr = ctk.CTkFrame(upd_card, fg_color="transparent")
        upd_hdr.pack(fill="x", padx=16, pady=(12, 8))
        ctk.CTkLabel(
            upd_hdr, text="在线更新（GitHub）", font=(FONT_FAMILY, 13, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        self.lbl_update_status = ctk.CTkLabel(
            upd_hdr, text=f"当前版本：v{APP_VERSION}", font=(FONT_FAMILY, 12),
            text_color=PALETTE["muted"],
        )
        self.lbl_update_status.pack(side="left", padx=(12, 0))

        ctk.CTkButton(
            upd_hdr, text="GitHub 仓库", width=96, height=30, corner_radius=8,
            fg_color=PALETTE["card_alt"], hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
            font=(FONT_FAMILY, 12), command=lambda: webbrowser.open(GITHUB_REPO_URL),
        ).pack(side="right")

        self.btn_settings_check_update = ctk.CTkButton(
            upd_hdr, text="立即检查更新", width=112, height=30, corner_radius=8,
            fg_color=PALETTE["primary"], hover_color=PALETTE["primary_hover"],
            font=(FONT_FAMILY, 12, "bold"), command=lambda: self.check_updates(silent=False),
        )
        self.btn_settings_check_update.pack(side="right", padx=(0, 8))

        ctk.CTkSwitch(
            upd_card, text="启动时自动检查更新", variable=self.var_auto_update,
            font=(FONT_FAMILY, 12), text_color=PALETTE["text"],
            progress_color=PALETTE["primary"], command=self._save_cfg,
        ).pack(anchor="w", padx=16, pady=(0, 10))

        upd_form = ctk.CTkFrame(upd_card, fg_color="transparent")
        upd_form.pack(fill="x", padx=16, pady=(0, 12))
        upd_form.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            upd_form, text="下载镜像前缀", font=(FONT_FAMILY, 12, "bold"),
            text_color=PALETTE["text"], width=120, anchor="w",
        ).grid(row=0, column=0, padx=(0, 8), pady=6, sticky="w")
        ent_mirror = ctk.CTkEntry(
            upd_form, textvariable=self.var_update_mirror, height=34, corner_radius=8,
            placeholder_text="留空直连/走系统代理，无代理可填如 https://ghfast.top/",
            font=(FONT_FAMILY, 12), fg_color=PALETTE["card_alt"],
            border_color=PALETTE["border"], text_color=PALETTE["text"],
        )
        ent_mirror.grid(row=0, column=1, sticky="ew", pady=6)
        ent_mirror.bind("<FocusOut>", lambda _e: self._save_cfg())

        ctk.CTkLabel(
            upd_form, text="GitHub Token", font=(FONT_FAMILY, 12, "bold"),
            text_color=PALETTE["text"], width=120, anchor="w",
        ).grid(row=1, column=0, padx=(0, 8), pady=6, sticky="w")
        ent_token = ctk.CTkEntry(
            upd_form, textvariable=self.var_update_token, show="•", height=34, corner_radius=8,
            placeholder_text="公开仓库留空即可；遇 API 限流或私有仓库时填写",
            font=(FONT_FAMILY, 12), fg_color=PALETTE["card_alt"],
            border_color=PALETTE["border"], text_color=PALETTE["text"],
        )
        ent_token.grid(row=1, column=1, sticky="ew", pady=6)
        ent_token.bind("<FocusOut>", lambda _e: self._save_cfg())

        ctk.CTkLabel(
            upd_form,
            text="镜像前缀：留空直连/走系统代理，无代理可填如 https://ghfast.top/\nGitHub Token：公开仓库留空即可，仅在 API 限流或私有仓库时填写。",
            font=(FONT_FAMILY, 11), text_color=PALETTE["muted"], justify="left", anchor="w",
        ).grid(row=2, column=1, sticky="w", pady=(2, 0))

        return outer

    # ---------------- 账号管理操作 ----------------
    def _on_source_switch(self, val):
        self.var_acc_source.set("builtin" if val == "使用内置账号库" else "file")
        self._save_cfg()
        self._refresh_account_views()

    def _add_account_from_form(self):
        acc = self.ent_new_acc.get().strip()
        pwd = self.ent_new_pwd.get().strip()
        rmk = self.ent_new_rmk.get().strip()
        if not acc or not pwd:
            messagebox.showwarning(APP_TITLE, "请输入账号和密码。")
            return
        self.cfg["accounts"].append({"account": acc, "password": pwd, "remark": rmk})
        self.var_acc_source.set("builtin")
        self.seg_source.set("使用内置账号库")
        self._save_cfg()
        self.ent_new_acc.delete(0, "end")
        self.ent_new_pwd.delete(0, "end")
        self.ent_new_rmk.delete(0, "end")
        self._refresh_account_views()
        self.log(f"已添加内置账号：{mask_account(acc)}")

    def _open_batch_paste(self):
        def _on_items(items):
            self.cfg["accounts"].extend(items)
            self.var_acc_source.set("builtin")
            self.seg_source.set("使用内置账号库")
            self._save_cfg()
            self._refresh_account_views()
            self.log(f"已批量导入 {len(items)} 组账号到内置账号库")

        BatchPasteDialog(self.root, _on_items)

    def _import_txt_to_builtin(self):
        p = filedialog.askopenfilename(
            title="选择要导入的账号文本文件",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not p:
            return
        try:
            items = import_accounts_file(p)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_TITLE, f"读取失败：\n{e}")
            return
        if not items:
            messagebox.showwarning(APP_TITLE, "文件中未解析到有效账号。")
            return
        self.cfg["accounts"].extend(items)
        self.var_acc_source.set("builtin")
        self.seg_source.set("使用内置账号库")
        self._save_cfg()
        self._refresh_account_views()
        self.log(f"已从文件导入 {len(items)} 组账号")

    def _export_builtin_txt(self):
        if not self.cfg["accounts"]:
            messagebox.showinfo(APP_TITLE, "当前内置账号库为空。")
            return
        p = filedialog.asksaveasfilename(
            title="导出账号为文本文件",
            defaultextension=".txt",
            initialfile="无忧账号密码_导出.txt",
            filetypes=[("文本文件", "*.txt")],
        )
        if not p:
            return
        try:
            export_accounts_file(self.cfg["accounts"], p)
            messagebox.showinfo(APP_TITLE, f"已导出 {len(self.cfg['accounts'])} 组账号。")
        except OSError as e:
            messagebox.showerror(APP_TITLE, f"导出失败：\n{e}")

    def _toggle_show_all_pwds(self):
        self.show_pwd_all = not self.show_pwd_all
        self.btn_toggle_pwds.configure(text="隐藏全部密码" if self.show_pwd_all else "显示全部密码")
        self._refresh_account_views()

    def _clear_all_accounts(self):
        if not self.cfg["accounts"]:
            return
        if not messagebox.askyesno(APP_TITLE, "确定清空内置账号库中的所有账号吗？"):
            return
        self.cfg["accounts"] = []
        self._save_cfg()
        self._refresh_account_views()

    def _edit_account(self, idx):
        item = self.cfg["accounts"][idx]

        def _on_save(new_item):
            self.cfg["accounts"][idx] = new_item
            self._save_cfg()
            self._refresh_account_views()

        EditAccountDialog(self.root, item, _on_save)

    def _move_account(self, idx, delta):
        accs = self.cfg["accounts"]
        ni = idx + delta
        if 0 <= ni < len(accs):
            accs[idx], accs[ni] = accs[ni], accs[idx]
            self._save_cfg()
            self._refresh_account_views()

    def _delete_account(self, idx):
        self.cfg["accounts"].pop(idx)
        self._save_cfg()
        self._refresh_account_views()

    def _refresh_account_views(self):
        accs = self.cfg.get("accounts") or []
        active_pairs = get_active_account_pairs(self.cfg)
        is_builtin = (self.var_acc_source.get() == "builtin")

        self.lbl_side_acc.configure(text=f"可用账号: {len(active_pairs)} 组")
        self.lbl_side_src.configure(text="来源: 内置账号库" if is_builtin else "来源: 外部 txt 文件")
        self.lbl_acc_count.configure(text=f"内置账号列表（{len(accs)} 组）")
        self.lbl_acc_mode_tip.configure(
            text="当前运行使用：内置账号库" if is_builtin
            else f"当前运行使用：外部文件（已解析 {len(active_pairs)} 组）",
            text_color=PALETTE["success"] if active_pairs else PALETTE["warn"],
        )

        for w in self.acc_scroll.winfo_children():
            w.destroy()

        if not accs:
            empty = ctk.CTkLabel(
                self.acc_scroll,
                text="暂无内置账号\n请在上方输入框添加，或点击「批量粘贴导入」/「从 txt 导入」",
                font=(FONT_FAMILY, 13), text_color=PALETTE["muted"], justify="center",
            )
            empty.pack(pady=48)
            return

        for idx, item in enumerate(accs):
            row = ctk.CTkFrame(
                self.acc_scroll, corner_radius=10, fg_color=PALETTE["card_alt"],
                border_width=1, border_color=PALETTE["border"],
            )
            row.pack(fill="x", pady=4, padx=2)

            ctk.CTkLabel(
                row, text=f"#{idx + 1}", width=38, font=(MONO_FONT, 12, "bold"),
                text_color=PALETTE["primary"],
            ).pack(side="left", padx=(10, 4), pady=10)

            ctk.CTkLabel(
                row, text=item.get("account", ""), width=170, anchor="w",
                font=(MONO_FONT, 12, "bold"), text_color=PALETTE["text"],
            ).pack(side="left", padx=6)

            pwd_txt = item.get("password", "") if self.show_pwd_all else mask_password(item.get("password", ""))
            ctk.CTkLabel(
                row, text=pwd_txt, width=150, anchor="w",
                font=(MONO_FONT, 12), text_color=PALETTE["muted"],
            ).pack(side="left", padx=6)

            ctk.CTkLabel(
                row, text=item.get("remark", "") or "—", anchor="w",
                font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
            ).pack(side="left", fill="x", expand=True, padx=6)

            btn_box = ctk.CTkFrame(row, fg_color="transparent")
            btn_box.pack(side="right", padx=8)

            ctk.CTkButton(
                btn_box, text="↑", width=28, height=26, corner_radius=6,
                fg_color="transparent", hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["muted"], font=(FONT_FAMILY, 12),
                state="normal" if idx > 0 else "disabled",
                command=lambda i=idx: self._move_account(i, -1),
            ).pack(side="left", padx=1)

            ctk.CTkButton(
                btn_box, text="↓", width=28, height=26, corner_radius=6,
                fg_color="transparent", hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["muted"], font=(FONT_FAMILY, 12),
                state="normal" if idx < len(accs) - 1 else "disabled",
                command=lambda i=idx: self._move_account(i, 1),
            ).pack(side="left", padx=1)

            ctk.CTkButton(
                btn_box, text="编辑", width=48, height=26, corner_radius=6,
                fg_color=PALETTE["card"], hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["text"], border_width=1, border_color=PALETTE["border"],
                font=(FONT_FAMILY, 11), command=lambda i=idx: self._edit_account(i),
            ).pack(side="left", padx=(4, 4))

            ctk.CTkButton(
                btn_box, text="删除", width=48, height=26, corner_radius=6,
                fg_color="transparent", hover_color=PALETTE["nav_hover"],
                text_color=PALETTE["danger"], font=(FONT_FAMILY, 11),
                command=lambda i=idx: self._delete_account(i),
            ).pack(side="left")

    # ---------------- 路径选择 ----------------
    def _on_path_changed(self):
        self._save_cfg()
        self._update_path_status()
        self._refresh_account_views()

    def _update_path_status(self):
        mumu_cli = os.path.join(self.var_mumu.get().strip(), "nx_main", "mumu-cli.exe")
        checks = {
            "mumu": os.path.exists(mumu_cli),
            "adb": os.path.exists(self.var_adb.get().strip()),
            "acc": os.path.exists(self.var_acc_file.get().strip()),
        }
        for k, ok in checks.items():
            lbl = self.path_badges.get(k)
            if lbl:
                lbl.configure(
                    text="● 有效" if ok else "● 未找到",
                    text_color=PALETTE["success"] if ok else PALETTE["danger"],
                )

    def _pick_mumu(self):
        p = filedialog.askdirectory(title="选择 MuMu 安装目录")
        if p:
            self.var_mumu.set(p)
            self.var_adb.set(os.path.join(p, "nx_main", "adb.exe"))
            self._on_path_changed()

    def _pick_adb(self):
        p = filedialog.askopenfilename(title="选择 adb.exe", filetypes=[("adb", "adb.exe")])
        if p:
            self.var_adb.set(p)
            self._on_path_changed()

    def _pick_acc_file(self):
        p = filedialog.askopenfilename(
            title="选择账号文本文件",
            filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")],
        )
        if p:
            self.var_acc_file.set(p)
            self._on_path_changed()

    def _auto_detect_paths(self):
        mumu_dir, adb_path = auto_detect_mumu_dir(None)
        self.var_mumu.set(mumu_dir)
        self.var_adb.set(adb_path)
        self._on_path_changed()
        if os.path.exists(os.path.join(mumu_dir, "nx_main", "mumu-cli.exe")):
            self.log(f"已自动探测到 MuMu 目录：{mumu_dir}")
            self.refresh_vms()
            messagebox.showinfo(APP_TITLE, f"已自动探测到本机 MuMu 路径：\n{mumu_dir}")
        else:
            messagebox.showwarning(APP_TITLE, "未自动找到 MuMu 安装目录，请点击「浏览…」手动选择。")

    # ---------------- 实例异步刷新 ----------------
    def _cli(self):
        exe = os.path.join(self.var_mumu.get().strip(), "nx_main", "mumu-cli.exe")
        if not os.path.exists(exe):
            det_dir, det_adb = auto_detect_mumu_dir(None)
            det_exe = os.path.join(det_dir, "nx_main", "mumu-cli.exe")
            if os.path.exists(det_exe):
                self.var_mumu.set(det_dir)
                self.var_adb.set(det_adb)
                exe = det_exe
        if not os.path.exists(exe):
            raise AdbError(f"找不到 mumu-cli: {exe}")
        return MumuCli(exe)

    def _adb(self):
        p = self.var_adb.get().strip()
        if not os.path.exists(p):
            raise AdbError(f"找不到 adb: {p}")
        return Adb(p)

    def refresh_vms(self):
        if self.vm_refreshing:
            return
        self.vm_refreshing = True
        self.btn_refresh.configure(state="disabled", text="刷新中…")
        self.lbl_vm_summary.configure(text="正在自动识别本机设备…", text_color=PALETTE["muted"])

        def _worker():
            try:
                info = self._cli().info("all", timeout=20)
                self.q.put(("vms_ok", info))
            except Exception as e:  # noqa: BLE001
                self.q.put(("vms_err", str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_vms(self, info):
        self.vm_refreshing = False
        self.btn_refresh.configure(state="normal", text="↻ 刷新实例")
        self.vm_info = info or {}
        self._update_path_status()

        all_names = [v.get("name", f"实例{i}") for i, v in sorted(self.vm_info.items())]
        if self.vm_vars:
            prev_checked = {
                self.vm_info[i].get("name") for i, v in self.vm_vars.items()
                if v.get() and i in self.vm_info
            }
        else:
            saved = self.cfg.get("selected_vms")
            if saved is None:
                # 首次运行：自动全选本机识别到的所有设备
                prev_checked = set(all_names)
            else:
                matched = set(saved) & set(all_names)
                # 换到另一台电脑后旧配置名字一个都匹配不到时，也自动全选新电脑的全部设备
                prev_checked = matched if matched else set(all_names)

        self.vm_vars = {}
        for i, v in sorted(self.vm_info.items()):
            name = v.get("name", f"实例{i}")
            self.vm_vars[i] = tk.BooleanVar(value=(name in prev_checked))

        self._render_vms()

    def _render_vms(self):
        for w in self.vm_frame.winfo_children():
            w.destroy()
        total = len(self.vm_vars)
        running_cnt = sum(
            1 for i in self.vm_vars
            if self.vm_info.get(i, {}).get("is_android_started")
            and self.vm_info.get(i, {}).get("adb_port")
        )
        if not total:
            self.lbl_vm_summary.configure(text="未识别到实例", text_color=PALETTE["warn"])
            ctk.CTkLabel(
                self.vm_frame, text="未发现 MuMu 实例（请检查本机是否安装了 MuMu 或到「路径与设置」自动探测）",
                font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
            ).pack(anchor="w", pady=4)
            return

        self.lbl_vm_summary.configure(
            text=f"已自动识别 {total} 个设备（已开机 {running_cnt} 个）",
            text_color=PALETTE["success"] if running_cnt else PALETTE["primary"],
        )

        # 自动换行网格（每行 4 个，兼容 1~20+ 个实例）
        cols_per_row = 4
        grid_box = ctk.CTkFrame(self.vm_frame, fg_color="transparent")
        grid_box.pack(fill="x")
        for c in range(cols_per_row):
            grid_box.grid_columnconfigure(c, weight=1, uniform="vmcol")

        for pos, (i, var) in enumerate(sorted(self.vm_vars.items())):
            info = self.vm_info.get(i, {})
            name = info.get("name", f"实例{i}")
            running = bool(info.get("is_android_started") and info.get("adb_port"))
            r, c = divmod(pos, cols_per_row)

            chip = ctk.CTkFrame(
                grid_box, corner_radius=9, fg_color=PALETTE["card_alt"],
                border_width=1, border_color=PALETTE["border"],
            )
            chip.grid(row=r, column=c, sticky="ew", padx=(0 if c == 0 else 8, 0), pady=4)

            ctk.CTkCheckBox(
                chip, text=f"#{i} {name}", variable=var,
                font=(FONT_FAMILY, 12, "bold"), text_color=PALETTE["text"],
                checkbox_width=18, checkbox_height=18, corner_radius=5,
                command=self._save_cfg,
            ).pack(side="left", padx=(10, 4), pady=7)

            dot_color = PALETTE["success"] if running else PALETTE["muted"]
            dot_text = "● 已开机" if running else "○ 未开机"
            ctk.CTkLabel(
                chip, text=dot_text, font=(FONT_FAMILY, 11), text_color=dot_color,
            ).pack(side="right", padx=(4, 10), pady=7)

    def _select_all_vms(self):
        for var in self.vm_vars.values():
            var.set(True)
        self._save_cfg()

    def _select_none_vms(self):
        for var in self.vm_vars.values():
            var.set(False)
        self._save_cfg()

    def _select_running_vms(self):
        for i, var in self.vm_vars.items():
            info = self.vm_info.get(i, {})
            var.set(bool(info.get("is_android_started") and info.get("adb_port")))
        self._save_cfg()

    def _selected_vms(self):
        return [(i, self.vm_info.get(i, {}).get("name", f"实例{i}"))
                for i, var in sorted(self.vm_vars.items()) if var.get()]

    # ---------------- 日志与任务渲染 ----------------
    def log(self, msg):
        ts = time.strftime("%H:%M:%S")
        self.q.put(("log", f"[{ts}] {msg}"))

    def clear_log(self):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")

    def _copy_log(self):
        content = self.txt.get("1.0", "end").strip()
        if content:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self.lbl_substatus.configure(text="日志已复制到剪贴板")

    # ---------------- 4 列 × 5 项分身任务看板 ----------------
    def _clear_task_board(self):
        self.vm_order = []
        self.vm_col_widgets = {}
        self.task_widgets = {}
        self._board_scrollable = False
        self._render_empty_board()

    def _render_empty_board(self):
        for w in self.task_board_host.winfo_children():
            w.destroy()
        empty = ctk.CTkLabel(
            self.task_board_host,
            text="点击「开始批量打开」后，将按 4 列卡片平铺展示所有实例与分身进度",
            font=(FONT_FAMILY, 12), text_color=PALETTE["muted"],
        )
        empty.grid(row=0, column=0, sticky="nsew")

    def _rebuild_task_board(self):
        for w in self.task_board_host.winfo_children():
            w.destroy()
        self.vm_order = []
        self.vm_col_widgets = {}
        self.task_widgets = {}
        if not self.tasks:
            self._board_scrollable = False
            self._render_empty_board()
            return

        groups = {}
        for t in self.tasks:
            if t.vm_index not in groups:
                groups[t.vm_index] = []
                self.vm_order.append(t.vm_index)
            groups[t.vm_index].append(t)

        vm_cnt = len(self.vm_order)
        max_per_vm = max(len(v) for v in groups.values())
        use_scroll = (vm_cnt > 4 or max_per_vm > 6)
        self._board_scrollable = use_scroll

        if use_scroll:
            grid = ctk.CTkScrollableFrame(self.task_board_host, fg_color="transparent")
            grid.grid(row=0, column=0, sticky="nsew")
        else:
            grid = ctk.CTkFrame(self.task_board_host, fg_color="transparent")
            grid.grid(row=0, column=0, sticky="nsew")

        cols = min(4, max(1, vm_cnt))
        for c in range(cols):
            grid.grid_columnconfigure(c, weight=1, uniform="taskcol")

        for pos, vm_idx in enumerate(self.vm_order):
            col_tasks = groups[vm_idx]
            r, c = divmod(pos, 4)
            if not use_scroll:
                grid.grid_rowconfigure(r, weight=1)

            col_card = ctk.CTkFrame(
                grid, corner_radius=10, fg_color=PALETTE["card_alt"],
                border_width=1, border_color=PALETTE["border"],
            )
            col_card.grid(
                row=r, column=c, sticky="nsew",
                padx=3,
                pady=(0 if r == 0 else 6, 0),
            )
            col_card.grid_columnconfigure(0, weight=1)
            col_card.grid_rowconfigure(1, weight=1)

            # 列头（实例名 + 进度胶囊）
            col_hdr = ctk.CTkFrame(
                col_card, height=28, corner_radius=7,
                fg_color=("#E8EEF6", "#161E2E"),
            )
            col_hdr.grid(row=0, column=0, sticky="ew", padx=5, pady=(5, 4))
            col_hdr.grid_propagate(False)

            raw_title = f"#{vm_idx} {col_tasks[0].vm_name}"
            title_lbl = ctk.CTkLabel(
                col_hdr, text=_clip_text(raw_title, 18),
                font=(FONT_FAMILY, 11, "bold"), text_color=PALETTE["text"],
                anchor="w",
            )
            title_lbl.pack(side="left", padx=(8, 4), pady=2)
            _HoverTooltip(title_lbl, lambda txt=raw_title: txt)

            badge_lbl = ctk.CTkLabel(
                col_hdr, text=f"0/{len(col_tasks)}",
                font=(MONO_FONT, 10, "bold"), text_color=PALETTE["muted"],
                fg_color=PALETTE["card"], corner_radius=6, width=42, height=20,
            )
            badge_lbl.pack(side="right", padx=(2, 5), pady=4)

            items_wrap = ctk.CTkFrame(col_card, fg_color="transparent")
            items_wrap.grid(row=1, column=0, sticky="nsew", padx=5, pady=(0, 5))
            items_wrap.grid_columnconfigure(0, weight=1)

            self.vm_col_widgets[vm_idx] = {
                "col_card": col_card,
                "title_lbl": title_lbl,
                "badge_lbl": badge_lbl,
                "items_wrap": items_wrap,
                "tasks": list(col_tasks),
            }

            for row_i, task in enumerate(col_tasks):
                if not use_scroll:
                    items_wrap.grid_rowconfigure(row_i, weight=1)
                self._create_task_card(items_wrap, row_i, task)
            self._update_vm_badge(vm_idx)

    def _create_task_card(self, parent, row_i, task):
        st = STATUS_STYLE.get(task.status, STATUS_STYLE[ST_PENDING])
        card = ctk.CTkFrame(
            parent, corner_radius=7, fg_color=PALETTE["card"],
            border_width=1, border_color=st["border"],
        )
        card.grid(row=row_i, column=0, sticky="nsew", pady=(0 if row_i == 0 else 4, 0))
        card.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=7, pady=(4, 1))

        dot = ctk.CTkLabel(
            top, text="●", font=(FONT_FAMILY, 9), text_color=st["dot"], width=10, height=18,
        )
        dot.pack(side="left", padx=(0, 3))

        icon_txt = _clip_text(task.icon, 10)
        name_lbl = ctk.CTkLabel(
            top, text=icon_txt, font=(FONT_FAMILY, 11, "bold"),
            text_color=PALETTE["text"], anchor="w", height=18,
        )
        name_lbl.pack(side="left")

        uid_lbl = ctk.CTkLabel(
            top, text=f"u{task.user}", font=(MONO_FONT, 10),
            text_color=PALETTE["muted"], height=18,
        )
        uid_lbl.pack(side="left", padx=(4, 0))

        status_lbl = ctk.CTkLabel(
            top, text=task.status, font=(FONT_FAMILY, 9, "bold"),
            text_color=st["badge_fg"], fg_color=st["badge_bg"],
            corner_radius=5, width=42, height=18,
        )
        status_lbl.pack(side="right")

        acc_lbl = ctk.CTkLabel(
            top, text=mask_account(task.account), font=(MONO_FONT, 9),
            text_color=PALETTE["muted"], height=18,
        )
        acc_lbl.pack(side="right", padx=(2, 5))

        detail_text = task.detail or "等待执行"
        detail_lbl = ctk.CTkLabel(
            card, text=_clip_text(detail_text, 18),
            font=(FONT_FAMILY, 10), text_color=st["detail_fg"], anchor="w", height=16,
        )
        detail_lbl.grid(row=1, column=0, sticky="ew", padx=9, pady=(0, 3))

        meta = {
            "card": card,
            "dot": dot,
            "name_lbl": name_lbl,
            "acc_lbl": acc_lbl,
            "status_lbl": status_lbl,
            "detail_lbl": detail_lbl,
            "task": task,
        }
        self.task_widgets[task.iid] = meta

        def _tip_text(t=task):
            d = t.detail or "等待执行"
            return f"#{t.vm_index} {t.vm_name} / {t.icon} (u{t.user})\n账号：{mask_account(t.account)}  状态：{t.status}\n说明：{d}"

        def _on_click(_e=None, t=task):
            d = t.detail or "等待执行"
            self.lbl_substatus.configure(
                text=f"[{t.vm_name}/{t.icon} u{t.user}] {t.status}：{d}"
            )

        for w in (card, top, dot, name_lbl, uid_lbl, acc_lbl, status_lbl, detail_lbl):
            w.bind("<Button-1>", _on_click, add="+")
            _HoverTooltip(w, _tip_text)

    def _update_vm_badge(self, vm_idx):
        col = self.vm_col_widgets.get(vm_idx)
        if not col:
            return
        tasks = col["tasks"]
        total = len(tasks)
        ok_cnt = sum(1 for t in tasks if t.status == ST_OK)
        fail_cnt = sum(1 for t in tasks if t.status == ST_FAIL)
        run_cnt = sum(1 for t in tasks if t.status == ST_RUNNING)
        if fail_cnt:
            color = PALETTE["danger"]
        elif run_cnt:
            color = PALETTE["primary"]
        elif total and ok_cnt == total:
            color = PALETTE["success"]
        else:
            color = PALETTE["muted"]
        col["badge_lbl"].configure(text=f"{ok_cnt}/{total}", text_color=color)

    def _add_task(self, task):
        self.tasks.append(task)
        self._update_kpis()

    def _render_task(self, task):
        meta = self.task_widgets.get(task.iid)
        if meta:
            st = STATUS_STYLE.get(task.status, STATUS_STYLE[ST_PENDING])
            meta["card"].configure(border_color=st["border"])
            meta["dot"].configure(text_color=st["dot"])
            meta["status_lbl"].configure(
                text=task.status, text_color=st["badge_fg"], fg_color=st["badge_bg"],
            )
            detail_text = task.detail or "等待执行"
            meta["detail_lbl"].configure(
                text=_clip_text(detail_text, 18), text_color=st["detail_fg"],
            )
            self._update_vm_badge(task.vm_index)
        self._update_kpis()

    def _update_kpis(self):
        total = len(self.tasks)
        ok = sum(1 for t in self.tasks if t.status == ST_OK)
        run = sum(1 for t in self.tasks if t.status == ST_RUNNING)
        fail = sum(1 for t in self.tasks if t.status == ST_FAIL)
        done = sum(1 for t in self.tasks if t.status in (ST_OK, ST_FAIL, ST_SKIP))

        self.kpi_labels["total"].configure(text=str(total))
        self.kpi_labels["ok"].configure(text=str(ok))
        self.kpi_labels["run"].configure(text=str(run))
        self.kpi_labels["fail"].configure(text=str(fail))
        self.lbl_prog.configure(text=f"{done} / {total}")
        self.progress.set((done / total) if total > 0 else 0)

    # ---------------- 消息队列轮询 ----------------
    def _poll(self):
        new_added = False
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self.txt.configure(state="normal")
                    self.txt.insert("end", payload + "\n")
                    self.txt.see("end")
                    self.txt.configure(state="disabled")
                elif kind == "newtask":
                    self._add_task(payload)
                    new_added = True
                elif kind == "task":
                    self._render_task(payload)
                elif kind == "vms_ok":
                    self._apply_vms(payload)
                elif kind == "vms_err":
                    self.vm_refreshing = False
                    self.btn_refresh.configure(state="normal", text="↻ 刷新实例")
                    self.log(f"读取实例失败: {payload}")
                    self._render_vms()
                elif kind == "done":
                    self._on_done(payload)
                elif kind == "shutdown_done":
                    self.btn_shutdown_all.configure(state="normal", text="一键关闭所有虚拟机")
                    self.lbl_substatus.configure(text=payload)
                    self.log(payload)
                    self.refresh_vms()
                elif kind == "update_checked":
                    self._on_update_checked(*payload)
        except queue.Empty:
            pass
        if new_added:
            self._rebuild_task_board()
        self.root.after(100, self._poll)

    # ---------------- 在线更新检查 ----------------
    def _reset_sidebar_update_btn(self):
        self.btn_check_update.configure(
            state="normal",
            text="检查更新",
            fg_color=PALETTE["card"],
            hover_color=PALETTE["nav_hover"],
            text_color=PALETTE["text"],
            border_width=1,
            border_color=PALETTE["border"],
        )

    def _on_sidebar_update_click(self):
        if self.latest_release and self.latest_release.has_update:
            self._open_update_dialog(self.latest_release)
        else:
            self.check_updates(silent=False)

    def _open_update_dialog(self, release: ReleaseInfo):
        if self._update_dialog is not None:
            try:
                self._update_dialog.focus_force()
                self._update_dialog.lift()
                return
            except tk.TclError:
                self._update_dialog = None
        self._update_dialog = UpdateDialog(self, release)

    def check_updates(self, silent=False):
        if self.update_checking:
            return
        self._save_cfg()
        self.update_checking = True
        token = self.var_update_token.get().strip()
        mirror = self.var_update_mirror.get().strip()

        if not silent:
            self.btn_check_update.configure(state="disabled", text="检查中…")
            self.btn_settings_check_update.configure(state="disabled", text="检查中…")
        self.lbl_update_status.configure(text="正在检查更新…", text_color=PALETTE["muted"])

        def _worker():
            try:
                rel = check_for_updates(
                    current_version=APP_VERSION,
                    token=token,
                    mirror_prefix=mirror,
                )
                self.q.put(("update_checked", (silent, rel, None)))
            except Exception as e:  # noqa: BLE001
                self.q.put(("update_checked", (silent, None, str(e))))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_update_checked(self, silent, release, err):
        self.update_checking = False
        self.btn_settings_check_update.configure(state="normal", text="立即检查更新")

        if err:
            self._reset_sidebar_update_btn()
            self.lbl_update_status.configure(
                text=f"检查失败（当前 v{APP_VERSION}）", text_color=PALETTE["danger"],
            )
            self.log(f"检查更新失败：{err}")
            if not silent:
                messagebox.showwarning(APP_TITLE, f"检查更新失败：\n{err}")
            return

        if release and release.has_update:
            self.latest_release = release
            self.btn_check_update.configure(
                state="normal",
                text=f"⬆ 更新 v{release.version}",
                fg_color=PALETTE["primary"],
                hover_color=PALETTE["primary_hover"],
                text_color="#FFFFFF",
                border_width=0,
            )
            self.lbl_update_status.configure(
                text=f"发现新版本：v{release.version}（当前 v{APP_VERSION}）",
                text_color=PALETTE["primary"],
            )
            self.log(f"发现新版本 v{release.version}（当前 v{APP_VERSION}）")
            should_popup = (not silent) or (
                release.version != self.cfg.get("skipped_version")
                and not (self.worker and self.worker.is_alive())
            )
            if should_popup:
                self._open_update_dialog(release)
        else:
            self.latest_release = release
            self._reset_sidebar_update_btn()
            self.lbl_update_status.configure(
                text=f"已是最新版本 (v{APP_VERSION})", text_color=PALETTE["success"],
            )
            if not silent:
                messagebox.showinfo(APP_TITLE, f"当前已是最新版本（v{APP_VERSION}）。")

    # ---------------- 执行控制 ----------------
    def _ensure_main(self):
        if not self.var_open_main.get():
            return
        if is_process_running("MuMuNxMain.exe"):
            self.log("MuMu 主程序已在运行")
            return
        exe = os.path.join(self.var_mumu.get().strip(), "nx_main", "MuMuNxMain.exe")
        if not os.path.exists(exe):
            self.log("未找到 MuMuNxMain.exe，跳过启动主程序")
            return
        self.log("启动 MuMu 主程序")
        try:
            os.startfile(exe)
        except OSError as e:
            self.log(f"启动主程序失败: {e}")

    def _set_running_ui(self, running):
        state = "disabled" if running else "normal"
        for b in (self.btn_start, self.btn_check, self.btn_running, self.btn_ads_now, self.btn_refresh):
            b.configure(state=state)
        if running:
            self.btn_stop.configure(
                state="normal", fg_color=PALETTE["danger"],
                text_color="#FFFFFF", border_width=0,
            )
        else:
            self.btn_stop.configure(
                state="disabled", fg_color=PALETTE["card"],
                text_color=PALETTE["muted"], border_width=1,
            )
        has_fail = any(t.status == ST_FAIL for t in self.tasks)
        self.btn_retry_fail.configure(state="normal" if (not running and has_fail) else "disabled")

    def start(self):
        self._start(do_login=True, running_only=False)

    def start_check(self):
        self._start(do_login=False, running_only=False)

    def start_running(self):
        self._start(do_login=True, running_only=True)

    def _can_reuse_tasks_for_ads(self, vms):
        """判断当前已有任务列表是否覆盖本次勾选的全部已开机实例，可用于原地复用看板。"""
        if not self.tasks or not vms:
            return False
        target_ids = {i for i, _ in vms}
        task_ids = {t.vm_index for t in self.tasks}
        if task_ids != target_ids:
            return False
        for t in self.tasks:
            info = self.vm_info.get(t.vm_index, {})
            if not (info.get("is_android_started") and info.get("adb_port")):
                return False
            if not t.serial:
                return False
        return True

    def start_ads_only(self):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(APP_TITLE, "任务正在运行中。")
            return
        self._save_cfg()
        vms = self._selected_vms()
        if not vms:
            messagebox.showwarning(APP_TITLE, "请先勾选至少一个 MuMu 实例。")
            return
        if not self._can_reuse_tasks_for_ads(vms):
            self._start(do_login=True, running_only=True, force_ads=True, ads_only=True)
            return

        # 补齐新配置的账号信息（若上一轮无账号而用户后来补录了）
        accounts = [a for a in get_active_account_pairs(self.cfg) if a and len(a) >= 2]
        if accounts:
            for idx, t in enumerate(self.tasks):
                if not t.account or not t.password:
                    t.account, t.password = accounts[idx % len(accounts)]

        self.last_run_ads_only = True
        self.stop_event = threading.Event()
        self._set_running_ui(True)
        self.lbl_substatus.configure(text="正在复用已打开窗口开启 AI 自动看广告…")
        self.log(f"原地复用已打开的 {len(self.tasks)} 个分身窗口，直接开启 AI 自动看广告")

        cached_icons = dict(self.last_icons_map)
        parallel = len(vms) if self.var_parallel.get() else 1

        def _reuse_ads_worker():
            try:
                runner = Runner(
                    self._cli(), self._adb(), self.log,
                    on_update=lambda t: self.q.put(("task", t)),
                    stop_event=self.stop_event,
                    do_login=True,
                    do_upgrade=False,
                    do_ads=True,
                    parallel=parallel,
                    auto_keptlive=False,
                    ads_only=True,
                )
                runner.run_existing_tasks(self.tasks, icons_map=cached_icons)
                self.last_icons_map.update({k: v for k, v in runner.last_icons_map.items() if v})
                self.q.put(("done", f"全部结束：{Runner.summary(self.tasks)}"))
            except Exception as e:  # noqa: BLE001
                self.log(f"运行异常: {e}")
                self.q.put(("done", f"运行异常: {e}"))

        self.worker = threading.Thread(target=_reuse_ads_worker, daemon=True)
        self.worker.start()

    def shutdown_all_vms(self):
        running_cnt = sum(
            1 for v in self.vm_info.values()
            if v.get("is_process_started") or v.get("is_android_started")
        )
        has_worker = bool(self.worker and self.worker.is_alive())
        if has_worker:
            prompt = f"当前有任务正在运行。\n确定停止任务并关闭全部已开机的 MuMu 虚拟机（当前识别到 {running_cnt} 台运行中）吗？"
        else:
            prompt = f"确定一键关闭所有已开机的 MuMu 虚拟机吗？（当前识别到 {running_cnt} 台运行中）"
        if not messagebox.askyesno(APP_TITLE, prompt):
            return
        if has_worker:
            self.stop_event.set()
        self.btn_shutdown_all.configure(state="disabled", text="关闭中…")
        self.lbl_substatus.configure(text="正在关闭所有已开机的 MuMu 虚拟机…")
        self.log("收到指令：一键关闭所有已开机的 MuMu 虚拟机")

        def _worker():
            try:
                cli = self._cli()
                info = cli.info("all", timeout=20)
                running_ids = [
                    i for i, v in sorted(info.items())
                    if v.get("is_process_started") or v.get("is_android_started")
                ]
                if not running_ids:
                    self.q.put(("shutdown_done", "当前没有运行中的 MuMu 虚拟机"))
                    return
                cli.shutdown(running_ids)
                closed = 0
                failed = []
                for i in running_ids:
                    try:
                        cli.wait_stopped(i, timeout=30)
                        closed += 1
                    except Exception as e:  # noqa: BLE001
                        failed.append(f"#{i}({e})")
                if failed:
                    msg = f"已关闭 {closed}/{len(running_ids)} 台虚拟机，未确认停止：{', '.join(failed)}"
                else:
                    msg = f"已一键关闭全部 {closed} 台 MuMu 虚拟机"
                self.q.put(("shutdown_done", msg))
            except Exception as e:  # noqa: BLE001
                self.q.put(("shutdown_done", f"关闭虚拟机失败: {e}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _start(self, do_login, running_only, force_ads=False, ads_only=False):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(APP_TITLE, "任务正在运行中。")
            return
        self._save_cfg()
        vms = self._selected_vms()
        if not vms:
            messagebox.showwarning(APP_TITLE, "请先勾选至少一个 MuMu 实例。")
            return
        accounts = get_active_account_pairs(self.cfg)
        if do_login and not accounts and not ads_only:
            if messagebox.askyesno(
                APP_TITLE,
                "当前还没有配置可用账号。\n是否现在跳转到「账号密码管理」填写账号？",
            ):
                self._switch_page("accounts")
                return
            accounts = [("", "")]

        self.tasks = []
        self._clear_task_board()
        self._update_kpis()
        self.last_run_ads_only = bool(ads_only)
        self.stop_event = threading.Event()
        self._set_running_ui(True)

        if ads_only:
            mode = "一键开启 AI 自动看广告（仅已开机）"
        elif not do_login:
            mode = "检查模式（不登录）"
        elif running_only:
            mode = "仅已开机实例"
        else:
            mode = "全流程"
        self.lbl_substatus.configure(text=f"正在运行：{mode}…")
        if not running_only:
            self._ensure_main()

        self.worker = threading.Thread(
            target=self._run_worker,
            args=(vms, accounts, do_login, running_only, force_ads, ads_only),
            daemon=True,
        )
        self.worker.start()

    def retry_failed(self):
        if self.worker and self.worker.is_alive():
            return
        failed = [t for t in self.tasks if t.status == ST_FAIL]
        if not failed:
            return
        self.stop_event = threading.Event()
        self._set_running_ui(True)
        self.lbl_substatus.configure(text=f"正在重试 {len(failed)} 个失败项…")

        def _retry_worker():
            try:
                ads_only = bool(self.last_run_ads_only)
                runner = Runner(
                    self._cli(), self._adb(), self.log,
                    on_update=lambda t: self.q.put(("task", t)),
                    stop_event=self.stop_event,
                    do_login=True,
                    do_upgrade=(False if ads_only else self.var_upgrade.get()),
                    do_ads=(True if ads_only else self.var_ads.get()),
                    parallel=len({t.vm_index for t in failed}) if self.var_parallel.get() else 1,
                    auto_keptlive=(False if ads_only else self.var_keptlive.get()),
                    ads_only=ads_only,
                )
                runner.run_existing_tasks(failed, icons_map=dict(self.last_icons_map))
                self.last_icons_map.update({k: v for k, v in runner.last_icons_map.items() if v})
                self.q.put(("done", f"重试结束：{Runner.summary(self.tasks)}"))
            except Exception as e:  # noqa: BLE001
                self.log(f"重试异常: {e}")
                self.q.put(("done", f"重试异常: {e}"))

        self.worker = threading.Thread(target=_retry_worker, daemon=True)
        self.worker.start()

    def _run_worker(self, vms, accounts, do_login, running_only, force_ads=False, ads_only=False):
        try:
            runner = Runner(
                self._cli(), self._adb(), self.log,
                on_update=lambda t: self.q.put(("task", t)),
                on_task=lambda t: self.q.put(("newtask", t)),
                stop_event=self.stop_event,
                do_login=do_login,
                do_upgrade=(False if ads_only else (do_login and self.var_upgrade.get())),
                do_ads=(True if (force_ads or ads_only) else (do_login and self.var_ads.get())),
                parallel=len(vms) if self.var_parallel.get() else 1,
                auto_keptlive=(False if ads_only else (do_login and self.var_keptlive.get())),
                ads_only=ads_only,
            )
            tasks = runner.run(
                vms, accounts, running_only=running_only,
                cached_icons_map=dict(self.last_icons_map),
            )
            self.last_icons_map.update({k: v for k, v in runner.last_icons_map.items() if v})
            text = f"全部结束：{Runner.summary(tasks)}" if tasks else "未生成任务（请查看日志）"
            self.q.put(("done", text))
        except Exception as e:  # noqa: BLE001
            self.log(f"运行异常: {e}")
            self.q.put(("done", f"运行异常: {e}"))

    def _on_done(self, text):
        self._set_running_ui(False)
        self.lbl_substatus.configure(text=text)
        self.log(text)
        self.refresh_vms()

    def stop(self):
        self.stop_event.set()
        self.lbl_substatus.configure(text="正在停止，等待当前步骤完成…")
        self.log("收到停止指令，等待当前步骤结束")

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_TITLE, "当前仍有任务在运行，确定停止并退出吗？"):
                return
            self.stop_event.set()
        self._save_cfg()
        self.root.destroy()


def main():
    root = ctk.CTk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
