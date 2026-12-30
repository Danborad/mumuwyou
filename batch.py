# -*- coding: utf-8 -*-
"""无忧计划批量打开工具 - 任务编排（与界面解耦，可单独调用）。"""
import re
import threading
import time

from mumu_core import (
    ACC_FIELD, ACC_RECT, AD_SWITCH, AGREE_BOX, AGREE_RECT, AI_BANNER,
    HOME_TAB, LOGIN_BTN, MINE_TAB, PKG, PWD_FIELD, PWD_RECT, SETTING_GEAR,
    ST_AD_PLAYING, ST_AI, ST_HOME, ST_LOGIN, ST_MINE, ST_NOTICE, ST_SETTINGS,
    ST_UNKNOWN, ST_UPGRADE, UPGRADE_BTN,
    AdbError, agree_is_checked, ai_page_status, app_display, app_display_info,
    app_process, classify, clear_input, desktop_icons, find_ai_start_button,
    find_login_layout, find_notice_layout, find_settings_switch_y,
    find_upgrade_layout, force_stop, hide_ime, input_text, is_ad_activity,
    is_transient, keyevent, list_displays, open_clone, region_diff, screenshot,
    switch_is_on, tap,
)

# 任务状态
ST_PENDING = "待处理"
ST_RUNNING = "运行中"
ST_OK = "已完成"
ST_FAIL = "失败"
ST_SKIP = "跳过"

ICON_MAIN = "无忧计划"
ICON_RE = r"^#N(\d+)无忧计划$"
MAX_REOPEN = 3


class AppGone(AdbError):
    """分身窗口或进程消失（闪退）。"""


def icon_for_user(user):
    """user 0 -> 「无忧计划」；user 10 -> 「#N1」… user 13 -> 「#N4」。"""
    return ICON_MAIN if user == 0 else f"#N{user - 9}无忧计划"


def user_for_icon(icon):
    if icon == ICON_MAIN:
        return 0
    m = re.match(ICON_RE, icon)
    return int(m.group(1)) + 9 if m else None


class Task:
    """一个分身任务。"""

    def __init__(self, vm_index, vm_name, user, account, password):
        self.vm_index = vm_index
        self.vm_name = vm_name
        self.user = user
        self.account = account
        self.password = password
        self.serial = None
        self.display = None
        self.screen_size = None
        self.top_inset = 0
        self.bottom_inset = 0
        self.status = ST_PENDING
        self.detail = ""

    @property
    def label(self):
        return f"{self.vm_name}/{self.icon}"

    @property
    def icon(self):
        return icon_for_user(self.user)

    @property
    def iid(self):
        return f"{self.vm_index}_{self.user}"


def build_tasks(vms, users_map, accounts):
    """vms: [(index, name)]；users_map: {index: [user,...]}；accounts: [(acc, pwd)]。

    账号按顺序分配给各分身；账号数不足时循环使用；无账号时回退为空字符串。
    """
    tasks = []
    n = 0
    valid_accounts = [a for a in (accounts or []) if a and len(a) >= 2]
    for idx, name in vms:
        for u in users_map.get(idx, []):
            if valid_accounts:
                acc, pwd = valid_accounts[n % len(valid_accounts)]
            else:
                acc, pwd = "", ""
            n += 1
            tasks.append(Task(idx, name, u, acc, pwd))
    return tasks


class Runner:
    """批量执行器。

    do_login=False 时只打开应用并报告状态，不输入任何账号。
    do_upgrade=False 时检测到升级弹窗只报告、不点击。
    """

    def __init__(self, cli, adb, log, on_update=None, on_task=None,
                 stop_event=None, do_login=True, do_upgrade=True, do_ads=True,
                 parallel=1, auto_keptlive=True, ads_only=False):
        self.cli = cli
        self.adb = adb
        self.log = log
        self.on_update = on_update or (lambda t: None)
        self.on_task = on_task or (lambda t: None)
        self.stop = stop_event or threading.Event()
        self.ads_only = bool(ads_only)
        self.do_login = do_login
        self.do_upgrade = do_upgrade
        self.do_ads = True if self.ads_only else do_ads
        self.parallel = max(1, int(parallel))
        self.auto_keptlive = bool(auto_keptlive)
        self.errors = []
        self.last_icons_map = {}
        self._lock = threading.Lock()

    # ---- 基础 ----
    def _check_stop(self):
        if self.stop.is_set():
            raise InterruptedError("用户已停止")

    def _sleep(self, sec):
        end = time.time() + sec
        while time.time() < end:
            self._check_stop()
            time.sleep(min(0.25, max(0.01, end - time.time())))

    def _set(self, task, status=None, detail=None):
        if status:
            task.status = status
        if detail is not None:
            task.detail = detail
        self.on_update(task)

    def _log(self, msg):
        with self._lock:
            self.log(msg)

    def _record_error(self, label, msg):
        with self._lock:
            self.errors.append((label, msg))

    def _clear_error(self, label):
        with self._lock:
            self.errors = [(k, v) for k, v in self.errors if k != label]

    def _tap(self, task, pt):
        tap(self.adb, task.serial, pt[0], pt[1], display=task.display, size=task.screen_size)

    # ---- 阶段 1：启动实例 ----
    def _ensure_keptlive(self, vms, running_only=False):
        """确保目标实例开启「后台挂机保活」以启用独立 HDMI 分身窗口，返回已重启的实例 index 集合。"""
        if not self.auto_keptlive:
            return set()
        need_restart = []
        for i, name in vms:
            self._check_stop()
            info = self.cli.info(i).get(i, {})
            is_running = bool(info.get("is_android_started") and info.get("adb_port"))
            if running_only and not is_running:
                continue
            val = self.cli.get_setting(i, "app_keptlive")
            if val is None or str(val).lower() == "true":
                continue
            if not is_running:
                self._log(f"实例 #{i}（{info.get('name', name)}）未开启「后台挂机保活」，正在自动开启")
                self.cli.set_setting(i, "app_keptlive", "true")
            else:
                need_restart.append((i, info.get("name", name)))

        if not need_restart:
            return set()

        names = "、".join(f"#{i} {n}" for i, n in need_restart)
        self._log(f"以下实例未开启「后台挂机保活」，正在自动开启并重启以启用多开独立标签页：{names}")
        idxs = [i for i, _ in need_restart]
        try:
            self.cli.shutdown(idxs)
        except Exception as e:  # noqa: BLE001
            self._log(f"关闭实例失败（跳过保活重启）: {e}")
            return set()

        stopped = []
        for i, n in need_restart:
            self._check_stop()
            try:
                self.cli.wait_stopped(i, timeout=60, stop=self.stop)
                self.cli.set_setting(i, "app_keptlive", "true")
                stopped.append(i)
            except InterruptedError:
                raise
            except AdbError as e:
                self._log(f"实例 #{i}（{n}）关机等待超时，跳过重启: {e}")
        if stopped:
            self.cli.launch(stopped)
        return set(stopped)

    def ensure_instances(self, vms, timeout=420):
        """启动未开机的实例并等待就绪，返回 {index: serial}。单个实例失败不影响其他实例。"""
        restarted = self._ensure_keptlive(vms, running_only=False)
        indexes = [i for i, _ in vms]
        names = dict(vms)
        need = []
        for i in indexes:
            self._check_stop()
            if i in restarted:
                continue
            info = self.cli.info(i).get(i, {})
            if info.get("is_android_started") and info.get("adb_port"):
                self._log(f"实例 #{i}（{info.get('name', names.get(i))}）已在运行")
            else:
                need.append(i)
        if need:
            self._log(f"启动实例: {need}")
            self.cli.launch(need)

        serials = {}
        pending = list(indexes)
        deadline = time.time() + timeout
        while pending and time.time() < deadline:
            self._check_stop()
            still = []
            for i in pending:
                info = self.cli.info(i).get(i, {})
                err = info.get("launch_err_msg")
                if err:
                    self._log(f"实例 #{i}（{names.get(i)}）启动失败，跳过: {err}")
                    self._record_error(f"实例#{i}", f"启动失败: {err}")
                    serials[i] = None
                    continue
                if info.get("is_android_started") and info.get("adb_port"):
                    serial = f"127.0.0.1:{info['adb_port']}"
                    try:
                        self._ready(serial)
                        serials[i] = serial
                        self._log(f"实例 #{i}（{info.get('name', names.get(i))}）就绪 -> {serial}")
                    except InterruptedError:
                        raise
                    except AdbError as e:
                        self._log(f"实例 #{i}（{names.get(i)}）连接失败，跳过: {e}")
                        self._record_error(f"实例#{i}", str(e))
                        serials[i] = None
                else:
                    still.append(i)
            pending = still
            if pending:
                self._sleep(3)

        for i in pending:
            self._log(f"实例 #{i}（{names.get(i)}）启动超时，跳过")
            self._record_error(f"实例#{i}", "启动超时")
            serials[i] = None
        return serials

    def _ready(self, serial):
        """确认 adb 连接可用且 Android 已启动完成。"""
        self.adb.ensure_online(serial, timeout=120, stop=self.stop)
        self.adb.wait_boot(serial, timeout=180, stop=self.stop)

    def running_serials(self, vms):
        """只收集已开机实例的 serial，未开机的返回 None。"""
        running_vms = []
        for i, name in vms:
            self._check_stop()
            info = self.cli.info(i).get(i, {})
            if info.get("is_android_started") and info.get("adb_port"):
                running_vms.append((i, name))
        restarted = self._ensure_keptlive(running_vms, running_only=True) if running_vms else set()

        serials = {}
        running_ids = {i for i, _ in running_vms}
        for i, name in vms:
            self._check_stop()
            if i not in running_ids:
                serials[i] = None
                self._log(f"实例 #{i}（{name}）未开机，跳过")
                continue
            try:
                if i in restarted:
                    serial, _ = self.cli.wait_started(i, timeout=240, stop=self.stop)
                    self._ready(serial)
                    self._log(f"实例 #{i}（{name}）保活重启就绪 -> {serial}")
                else:
                    info = self.cli.info(i).get(i, {})
                    if not (info.get("is_android_started") and info.get("adb_port")):
                        serials[i] = None
                        self._log(f"实例 #{i}（{name}）未开机，跳过")
                        continue
                    serial = f"127.0.0.1:{info['adb_port']}"
                    self._ready(serial)
                serials[i] = serial
            except InterruptedError:
                raise
            except AdbError as e:
                serials[i] = None
                self._log(f"实例 #{i}（{name}）连接失败，跳过: {e}")
                self._record_error(f"实例#{i}", str(e))
        return serials

    # ---- 阶段 2：读取桌面图标 ----
    def scan_icons(self, vms, serials):
        """读取每个实例桌面上的分身图标，返回 {index: {图标: (x, y)}}。单实例失败不影响其他实例。"""
        icons_map = {}
        for i, name in vms:
            self._check_stop()
            serial = serials.get(i)
            if not serial:
                icons_map[i] = {}
                continue
            last = None
            icons = {}
            for attempt in range(3):
                self._check_stop()
                try:
                    icons = desktop_icons(self.adb, serial)
                except AdbError as e:
                    last = e
                    self._log(f"实例 #{i} {name} 读取桌面失败（第 {attempt + 1} 次）: {e}")
                    self.adb.reconnect(serial)
                    self._sleep(4)
                    continue
                if icons:
                    break
                self._sleep(4)
            if not icons:
                msg = f"实例 #{i} {name} 桌面上没有「无忧计划」图标，已跳过"
                if last:
                    msg += f"（{last}）"
                self._log(msg)
                self._record_error(f"实例#{i}", msg)
                icons_map[i] = {}
                continue
            icons_map[i] = icons
            self._log(f"实例 #{i} {name}: 桌面图标 {sorted(icons)}（{len(icons)} 个）")
        return icons_map

    # ---- 阶段 3：单个分身 ----
    def _ensure_vm_icons(self, task, icons_map):
        """按需懒加载某实例的桌面图标（仅在分身未打开或需重开时调用）。"""
        with self._lock:
            cached = icons_map.get(task.vm_index)
            if cached:
                return cached
        icon_pos = desktop_icons(self.adb, task.serial)
        with self._lock:
            icons_map[task.vm_index] = icon_pos
            if icon_pos:
                self.last_icons_map[task.vm_index] = icon_pos
        return icon_pos

    def _discover_tasks(self, vms, serials, accounts, cached_icons_map=None):
        """智能发现分身任务：优先复用缓存与已打开窗口，避免不必要的回桌面扫描。"""
        cached = cached_icons_map or {}
        icons_map = {}
        users_map = {}
        for i, name in vms:
            self._check_stop()
            serial = serials.get(i)
            if not serial:
                icons_map[i] = {}
                users_map[i] = []
                continue
            try:
                open_users = sorted({
                    d["user"] for d in list_displays(self.adb, serial)
                    if d["pkg"] == PKG and d["user"] is not None
                })
            except AdbError:
                open_users = []

            if cached.get(i):
                icon_users = [u for u in (user_for_icon(ic) for ic in cached[i]) if u is not None]
                users = sorted(set(icon_users) | set(open_users))
                icons_map[i] = dict(cached[i])
                users_map[i] = users
                self._log(
                    f"实例 #{i} {name}: 复用已缓存分身列表（{len(users)} 个，"
                    f"已打开 {len(open_users)} 个，跳过扫描桌面）"
                )
                continue

            if open_users:
                try:
                    installed = self.cli.clone_users(self.adb, serial)
                except AdbError:
                    installed = None
                if installed and set(installed).issubset(set(open_users)):
                    icons_map[i] = {}
                    users_map[i] = open_users
                    self._log(
                        f"实例 #{i} {name}: 复用已打开的 {len(open_users)} 个分身窗口（跳过扫描桌面）"
                    )
                    continue

            scanned = self.scan_icons([(i, name)], {i: serial})
            vm_icons = scanned.get(i, {})
            icons_map[i] = vm_icons
            icon_users = [u for u in (user_for_icon(ic) for ic in vm_icons) if u is not None]
            users_map[i] = sorted(set(icon_users) | set(open_users))

        merged = {k: dict(v) for k, v in cached.items() if v}
        for k, v in icons_map.items():
            if v:
                merged[k] = dict(v)
        self.last_icons_map = merged

        tasks = build_tasks(vms, users_map, accounts)
        for t in tasks:
            t.serial = serials.get(t.vm_index)
            self.on_task(t)
        return tasks, icons_map

    def _open(self, task, icons_map, force=False):
        """确保分身窗口已打开，返回 (display_id, reused)。

        注意：已经打开的分身再点图标会被 MuMu 关掉，所以只在窗口不存在时才点击。
        """
        s = task.serial
        if not force:
            d = app_display(self.adb, s, task.user)
            if d is not None and app_process(self.adb, s, task.user):
                task.display = d
                return d, True
        icon_pos = self._ensure_vm_icons(task, icons_map)
        if task.icon not in icon_pos:
            raise AdbError(f"桌面上没有图标「{task.icon}」")
        if not force:
            self._set(task, detail="点击图标打开")
        force_stop(self.adb, s, task.user)
        self._sleep(2)
        task.display = open_clone(self.adb, s, icon_pos[task.icon], task.user, stop=self.stop)
        self._sleep(6)
        return task.display, False

    def run_task(self, task, icons_map):
        self.adb.ensure_online(task.serial, timeout=45, stop=self.stop)
        self._set(task, ST_RUNNING, "检查已打开窗口")
        _, reused = self._open(task, icons_map)
        if reused:
            self._set(task, detail=f"复用已打开窗口（窗口 {task.display}），识别界面")
        else:
            self._set(task, detail=f"已打开（窗口 {task.display}），识别界面")
        return self._settle_and_handle(task, icons_map, retry=0, reused=reused)

    def _state(self, task):
        """截图并判断界面状态；窗口或进程消失则抛 AppGone。"""
        s = task.serial
        dp = app_display_info(self.adb, s, task.user)
        if dp is None:
            raise AppGone("窗口消失")
        if not app_process(self.adb, s, task.user):
            raise AppGone("进程已退出")
        d = dp["id"]
        task.display = d
        task.top_inset = dp["top_inset_norm"]
        task.bottom_inset = dp["bottom_inset_norm"]
        if is_ad_activity(dp.get("activity")):
            return None, ST_AD_PLAYING
        img = screenshot(self.adb, s, d)
        task.screen_size = img.size
        return img, classify(img, top_inset=task.top_inset, bottom_inset=task.bottom_inset)

    def _settle_and_handle(self, task, icons_map, retry, reused=False):
        """等待界面稳定再按状态处理；复用已打开窗口时优先秒判与返回键恢复，避免强杀重开。"""
        try:
            img, state = self._state(task)
            if reused:
                if state == ST_UNKNOWN:
                    for _ in range(2):
                        self._check_stop()
                        self._log(f"[{task.label}] 已打开窗口停在未知页面，先尝试按返回键恢复")
                        keyevent(self.adb, task.serial, 4, display=task.display)
                        self._sleep(1.2)
                        img, state = self._state(task)
                        if state != ST_UNKNOWN:
                            break
            else:
                for _ in range(6):
                    self._check_stop()
                    self._sleep(1.5)
                    img2, state2 = self._state(task)
                    if state2 == state and state2 != ST_UNKNOWN:
                        img, state = img2, state2
                        break
                    img, state = img2, state2
        except AppGone as e:
            state, img = ST_UNKNOWN, None
            self._log(f"[{task.label}] 打开后{e}（闪退）")
        if state == ST_UNKNOWN:
            if retry >= MAX_REOPEN - 1:
                raise AdbError(f"界面无法识别，重开 {MAX_REOPEN} 次仍失败")
            self._log(f"[{task.label}] 重新打开（第 {retry + 1} 次）")
            self._set(task, detail=f"重新打开（第 {retry + 1} 次）")
            self._open(task, icons_map, force=True)
            return self._settle_and_handle(task, icons_map, retry + 1, reused=False)
        return self._handle(task, img, state, icons_map, retry, reused=reused)

    def _dismiss_notice(self, task, img):
        """关闭公告/广告弹窗：优先勾选「今日不再提醒」再点「我已知晓」，未消失则点右上角 × 或重试。"""
        lay = find_notice_layout(img, top_inset=task.top_inset)
        if not lay:
            return img, ST_UNKNOWN
        if lay.get("dont_remind"):
            self._tap(task, lay["dont_remind"])
            self._sleep(0.4)
        self._tap(task, lay["confirm_btn"])
        self._sleep(1.8)
        try:
            img2, state2 = self._state(task)
        except AppGone as e:
            self._log(f"[{task.label}] 关闭公告期间{e}")
            return None, ST_UNKNOWN
        if state2 == ST_NOTICE:
            lay2 = find_notice_layout(img2, top_inset=task.top_inset) or lay
            retry_pt = lay2.get("close_btn") or lay2["confirm_btn"]
            self._log(f"[{task.label}] 公告仍在，尝试点{'右上角 ×' if lay2.get('close_btn') else '确认按钮'}")
            self._tap(task, retry_pt)
            self._sleep(1.5)
            try:
                img2, state2 = self._state(task)
            except AppGone as e:
                self._log(f"[{task.label}] 重试关闭公告期间{e}")
                return None, ST_UNKNOWN
        return img2, state2

    def _handle_popups(self, task, img, state, notes, wait_sec=0):
        """处理当前及延迟弹出的公告/升级弹窗（最多 3 层连续弹窗）。"""
        def _note(msg):
            if msg not in notes:
                notes.append(msg)

        if wait_sec > 0 and state == ST_HOME:
            self._set(task, detail=f"等待 {wait_sec} 秒检查弹窗")
            self._sleep(wait_sec)
            try:
                img, state = self._state(task)
            except AppGone as e:
                self._log(f"[{task.label}] 等待期间{e}（闪退）")
                return None, ST_UNKNOWN

        for _ in range(3):
            if state == ST_NOTICE:
                if not self.do_login and not self.ads_only:
                    _note("有公告弹窗（未点击）")
                    break
                self._set(task, detail="关闭公告弹窗")
                img, state = self._dismiss_notice(task, img)
                _note("已关公告")
                continue
            if state == ST_UPGRADE:
                if not self.do_upgrade:
                    _note("有新版本（未点击）")
                    break
                _note(self._do_upgrade(task, img=img))
                try:
                    img, state = self._state(task)
                except AppGone as e:
                    self._log(f"[{task.label}] 升级后{e}（闪退）")
                    return None, ST_UNKNOWN
                continue
            break
        return img, state

    def _handle(self, task, img, state, icons_map, retry, reused=False):
        if state == ST_LOGIN:
            if not self.do_login:
                self._set(task, ST_OK, "需要登录（检查模式未登录）")
                return True
            if not task.account or not task.password:
                raise AdbError("需要登录，但未配置可用账号密码")
            return self._do_login(task, img, icons_map, retry)
        notes = ["已登录"]
        if state == ST_AD_PLAYING:
            self._set(task, ST_OK, "已登录，AI看广告运行中")
            self._clear_error(task.label)
            return True
        # 已经在 AI 页面时无需傻等弹窗
        if state == ST_AI:
            return self._finish(task, notes, icons_map)

        if self.ads_only or (
            reused and self.do_ads
            and state in (ST_HOME, ST_MINE, ST_SETTINGS, ST_AI, ST_AD_PLAYING)
        ):
            wait_sec = 0
        else:
            wait_sec = 5
        img, state = self._handle_popups(task, img, state, notes, wait_sec=wait_sec)

        if state == ST_LOGIN:
            if not self.do_login:
                self._set(task, ST_OK, "需要登录（检查模式未登录）")
                return True
            if not task.account or not task.password:
                raise AdbError("需要登录，但未配置可用账号密码")
            return self._do_login(task, img, icons_map, retry)
        if state == ST_UNKNOWN:
            if retry >= MAX_REOPEN - 1:
                raise AdbError(f"应用闪退，重开 {MAX_REOPEN} 次仍失败")
            self._log(f"[{task.label}] 重新打开（第 {retry + 1} 次）")
            self._set(task, detail=f"重新打开（第 {retry + 1} 次）")
            self._open(task, icons_map, force=True)
            return self._settle_and_handle(task, icons_map, retry + 1, reused=False)

        if not self.do_login and not self.ads_only:
            if ("有新版本（未点击）" in notes) or ("有公告弹窗（未点击）" in notes):
                self._set(task, ST_OK, "，".join(notes))
                return True

        if not self.ads_only and "已点升级" not in notes and "有新版本（未点击）" not in notes:
            notes.append("无升级")
        return self._finish(task, notes, icons_map)

    def _do_login(self, task, img, icons_map, retry):
        s, d = task.serial, task.display
        self._set(task, detail="填写账号密码")

        dy = int(task.top_inset)
        fallback = {
            "login_btn": (LOGIN_BTN[0], LOGIN_BTN[1] + dy),
            "acc_field": (ACC_FIELD[0], ACC_FIELD[1] + dy),
            "pwd_field": (PWD_FIELD[0], PWD_FIELD[1] + dy),
            "acc_rect": (ACC_RECT[0], ACC_RECT[1] + dy, ACC_RECT[2], ACC_RECT[3] + dy),
            "pwd_rect": (PWD_RECT[0], PWD_RECT[1] + dy, PWD_RECT[2], PWD_RECT[3] + dy),
            "agree_box": AGREE_BOX,
            "agree_rect": AGREE_RECT,
        }
        layout = find_login_layout(img) or fallback

        # 先清空再输入，避免重试或残留文本导致拼接错误；每项输入后立即同键盘状态对比
        self._tap(task, layout["acc_field"])
        self._sleep(0.5)
        clear_input(self.adb, s, display=d)
        self._sleep(0.4)
        img_acc_empty = screenshot(self.adb, s, d)
        input_text(self.adb, s, task.account, display=d)
        self._sleep(0.6)
        img_acc_after = screenshot(self.adb, s, d)
        if region_diff(img_acc_empty, img_acc_after, layout["acc_rect"]) < 0.8:
            raise AdbError("账号填写后界面无变化（输入未生效）")

        self._tap(task, layout["pwd_field"])
        self._sleep(0.5)
        clear_input(self.adb, s, display=d)
        self._sleep(0.4)
        img_pwd_empty = screenshot(self.adb, s, d)
        input_text(self.adb, s, task.password, display=d)
        self._sleep(0.6)
        img_pwd_after = screenshot(self.adb, s, d)
        if region_diff(img_pwd_empty, img_pwd_after, layout["pwd_rect"]) < 0.5:
            raise AdbError("密码填写后界面无变化（输入未生效）")

        # 若软键盘弹起遮挡底部协议勾选框或登录按钮，先收起键盘再重新定位
        if hide_ime(self.adb, s, display=d):
            self._sleep(0.5)
        img2 = screenshot(self.adb, s, d)
        post_layout = find_login_layout(img2) or layout

        # 只有未勾选时才点击协议复选框，避免重试时误把协议取消勾选
        if not agree_is_checked(img2, box=post_layout["agree_box"]):
            self._set(task, detail="勾选协议")
            self._tap(task, post_layout["agree_box"])
            self._sleep(1.0)
            img3 = screenshot(self.adb, s, d)
            if (not agree_is_checked(img3, box=post_layout["agree_box"])
                    and region_diff(img2, img3, post_layout["agree_rect"]) < 1.0):
                self._log(f"[{task.label}] 协议勾选无变化，重试一次")
                bx, by = post_layout["agree_box"]
                self._tap(task, (bx + 2, by + 2))
                self._sleep(1.0)

        self._set(task, detail="点击登录")
        self._tap(task, post_layout["login_btn"])
        self._sleep(5)
        try:
            img4, state = self._state(task)
        except AppGone as e:
            self._log(f"[{task.label}] 登录后{e}（闪退）")
            state = ST_UNKNOWN
        if state == ST_LOGIN:
            if retry < 1:
                self._log(f"[{task.label}] 仍停在登录页，清空后重试一次")
                return self._do_login(task, img4, icons_map, retry + 1)
            raise AdbError("登录失败，仍停留在登录页（请检查账号密码是否正确）")
        if state == ST_UNKNOWN:
            if retry >= MAX_REOPEN - 1:
                raise AdbError(f"登录后界面异常，重开 {MAX_REOPEN} 次仍失败")
            self._open(task, icons_map, force=True)
            return self._settle_and_handle(task, icons_map, retry + 1, reused=False)
        notes = ["登录成功"]
        img4, state = self._handle_popups(task, img4, state, notes, wait_sec=3)
        if not self.do_upgrade and "有新版本（未点击）" in notes:
            self._set(task, ST_OK, "，".join(notes))
            return True
        if state == ST_UNKNOWN:
            if retry >= MAX_REOPEN - 1:
                raise AdbError(f"登录后界面异常，重开 {MAX_REOPEN} 次仍失败")
            self._open(task, icons_map, force=True)
            return self._settle_and_handle(task, icons_map, retry + 1, reused=False)
        if "已点升级" not in notes and "有新版本（未点击）" not in notes:
            notes.append("无升级")
        return self._finish(task, notes, icons_map)

    def _do_upgrade(self, task, img=None):
        """点击「立即升级」，返回结果说明。"""
        def _btn(cur_img):
            if cur_img is not None:
                upg = find_upgrade_layout(cur_img, top_inset=task.top_inset)
                if upg:
                    return upg["upgrade_btn"]
            return (UPGRADE_BTN[0], UPGRADE_BTN[1] + int(task.top_inset) // 2)

        self._set(task, detail="点击立即升级")
        self._tap(task, _btn(img))
        self._sleep(5)
        img2 = None
        try:
            img2, state = self._state(task)
        except AdbError:
            state = ST_UNKNOWN
        if state == ST_UPGRADE:
            self._log(f"[{task.label}] 升级弹窗仍在，再点一次")
            self._tap(task, _btn(img2))
            self._sleep(5)
        return "已点升级"

    def _finish(self, task, notes, icons_map):
        """收尾：按需开启 AI 自动看广告，写最终状态。"""
        if self.do_ads:
            notes.append(self._enable_ads(task, icons_map))
        self._set(task, ST_OK, "，".join(notes))
        self._clear_error(task.label)
        return True

    def _ensure_ai_started(self, task, img):
        """处于 AI 自动看广告页时，区分运行中/已达上限/待机态，仅待机态自动点击起播。"""
        if img is None:
            return "AI看广告运行中"
        sub = ai_page_status(img, top_inset=task.top_inset)
        if sub == "running":
            return "AI看广告运行中"
        if sub == "limit":
            return "AI看广告已达今日上限"

        cur = img
        for _ in range(2):
            btn = find_ai_start_button(cur, top_inset=task.top_inset)
            if btn is None:
                return "AI看广告运行中"
            self._set(task, detail="点击开启 AI 自动看广告")
            self._tap(task, btn)
            self._sleep(3.5)
            try:
                img2, state2 = self._state(task)
            except AppGone:
                return "已开启AI看广告"
            if state2 == ST_AD_PLAYING:
                return "已开启AI看广告"
            if state2 == ST_AI:
                sub2 = ai_page_status(img2, top_inset=task.top_inset)
                if sub2 == "running":
                    return "已开启AI看广告"
                if sub2 == "limit":
                    return "AI看广告已达今日上限"
                cur = img2
                continue
            if state2 == ST_NOTICE:
                self._dismiss_notice(task, img2)
            return "已开启AI看广告"
        return "AI看广告页已打开（未自动起播）"

    def _enable_ads(self, task, icons_map, attempt=0):
        """我的 -> 右上角设置 -> AI 自动看广告开关。返回结果说明。"""
        s = task.serial
        self._set(task, detail="进入「我的」")
        try:
            img, state = self._state(task)
            # 不认识的页面（例如误入用户协议）：按返回键退出来
            for _ in range(3):
                if state in (ST_AD_PLAYING, ST_AI, ST_SETTINGS, ST_MINE, ST_HOME, ST_LOGIN):
                    break
                if state == ST_NOTICE:
                    self._set(task, detail="关闭公告弹窗")
                    img, state = self._dismiss_notice(task, img)
                    continue
                if state == ST_UPGRADE and self.do_upgrade:
                    self._do_upgrade(task, img=img)
                else:
                    self._log(f"[{task.label}] 当前页面 {state}，按返回键")
                    keyevent(self.adb, s, 4, display=task.display)
                    self._sleep(2)
                img, state = self._state(task)

            if state == ST_AD_PLAYING:
                return "AI看广告运行中"
            if state == ST_AI:
                return self._ensure_ai_started(task, img)
            if state == ST_LOGIN:
                if self.do_login and task.account and task.password and attempt < 1:
                    self._log(f"[{task.label}] 检测到掉登录，重新执行登录")
                    self._do_login(task, img, icons_map, retry=0)
                    return "重登后已处理"
                raise AdbError("进入广告页时掉回登录页")
            if state == ST_SETTINGS:
                return self._toggle_ads(task, img)

            if state != ST_MINE:
                if state != ST_HOME:
                    if attempt >= 1:
                        raise AdbError(f"页面无法识别（当前 {state}）")
                    self._log(f"[{task.label}] 页面无法识别，重新打开后再试")
                    self._open(task, icons_map, force=True)
                    return self._enable_ads(task, icons_map, attempt + 1)
                mine_pt = (MINE_TAB[0], max(0, MINE_TAB[1] - int(task.bottom_inset)))
                taps = 0
                notices = 0
                while taps < 2 and notices < 4:
                    self._tap(task, mine_pt)
                    self._sleep(3)
                    img, state = self._state(task)
                    if state == ST_NOTICE:
                        self._set(task, detail="关闭公告弹窗")
                        img, state = self._dismiss_notice(task, img)
                        notices += 1
                        continue
                    taps += 1
                    if state in (ST_MINE, ST_SETTINGS, ST_AI, ST_AD_PLAYING):
                        break
                if state == ST_AD_PLAYING:
                    return "AI看广告运行中"
                if state == ST_AI:
                    return self._ensure_ai_started(task, img)
                if state == ST_SETTINGS:
                    return self._toggle_ads(task, img)
                if state != ST_MINE:
                    raise AdbError(f"进不去「我的」页（当前 {state}）")

            self._set(task, detail="进入设置")
            gear_pt = (SETTING_GEAR[0], SETTING_GEAR[1] + int(task.top_inset))
            taps = 0
            notices = 0
            while taps < 2 and notices < 4:
                self._tap(task, gear_pt)
                self._sleep(3)
                img, state = self._state(task)
                if state == ST_NOTICE:
                    self._set(task, detail="关闭公告弹窗")
                    img, state = self._dismiss_notice(task, img)
                    notices += 1
                    continue
                taps += 1
                if state in (ST_SETTINGS, ST_AI, ST_AD_PLAYING):
                    break
            if state == ST_AD_PLAYING:
                return "AI看广告运行中"
            if state == ST_AI:
                return self._ensure_ai_started(task, img)
            if state != ST_SETTINGS:
                raise AdbError(f"进不去设置页（当前 {state}）")
            return self._toggle_ads(task, img)

        except AppGone as e:
            self._log(f"[{task.label}] 开启广告期间{e}（闪退）")
            if attempt >= 1:
                raise AdbError(f"开启 AI 看广告期间反复闪退: {e}")
            self._open(task, icons_map, force=True)
            return self._enable_ads(task, icons_map, attempt + 1)

    def _toggle_ads(self, task, img):
        """点开 AI 自动看广告开关；若页面卡在设置页未跳转，自动先关再开（最多 3 轮）及首页卡片兜底。"""
        cur = img
        for attempt in range(3):
            sw_y = find_settings_switch_y(cur, top_inset=task.top_inset)
            if sw_y is None:
                sw_y = AD_SWITCH[1] + int(task.top_inset)

            # 若开关已处于开启态但仍停在设置页，说明页面卡住，必须先关再开
            if switch_is_on(cur, top_inset=task.top_inset):
                self._log(f"[{task.label}] 开关已开启但仍停在设置页，先关闭再重新开启")
                self._set(task, detail="重新开关 AI 看广告（先关）")
                self._tap(task, (AD_SWITCH[0], sw_y))
                self._sleep(1.8)
                img_off, st_off = self._state(task)
                if st_off == ST_NOTICE:
                    self._set(task, detail="关闭公告弹窗")
                    img_off, st_off = self._dismiss_notice(task, img_off)
                if st_off == ST_AD_PLAYING:
                    return "已开启AI看广告"
                if st_off == ST_AI:
                    return self._ensure_ai_started(task, img_off)
                if st_off == ST_SETTINGS:
                    cur = img_off
                    sw_y = find_settings_switch_y(cur, top_inset=task.top_inset) or sw_y
                elif st_off in (ST_LOGIN, ST_MINE, ST_HOME):
                    raise AdbError(f"关闭开关后到了 {st_off} 页面")

            detail = "开启 AI 自动看广告" if attempt == 0 else f"重试开启 AI 自动看广告（第 {attempt + 1} 次）"
            self._set(task, detail=detail)
            self._tap(task, (AD_SWITCH[0], sw_y))
            self._sleep(5.0)
            img2, state = self._state(task)

            if state == ST_NOTICE:
                self._set(task, detail="关闭公告弹窗")
                img2, state = self._dismiss_notice(task, img2)
            if state == ST_AD_PLAYING:
                return "已开启AI看广告"
            if state == ST_AI:
                return self._ensure_ai_started(task, img2)
            if state == ST_UNKNOWN:
                # 可能仍在页面跳转动画中，额外等待复查一次
                self._sleep(1.5)
                img2, state = self._state(task)
                if state == ST_NOTICE:
                    self._set(task, detail="关闭公告弹窗")
                    img2, state = self._dismiss_notice(task, img2)
                if state == ST_AD_PLAYING:
                    return "已开启AI看广告"
                if state == ST_AI:
                    return self._ensure_ai_started(task, img2)
                if state != ST_SETTINGS:
                    self._log(f"[{task.label}] 已离开设置页（识别为 {state}），视为进入 AI 页面")
                    return "已开启AI看广告"
            if state == ST_SETTINGS:
                self._log(f"[{task.label}] 点开关后仍停在设置页（页面卡住），准备重新开关（第 {attempt + 1} 次）")
                cur = img2
                continue
            if state == ST_UPGRADE and self.do_upgrade:
                self._do_upgrade(task, img=img2)
                continue
            if state in (ST_LOGIN, ST_MINE, ST_HOME):
                raise AdbError(f"点开关后到了 {state} 页面")

        # 兜底恢复：3 轮重开关仍卡在设置页时，退回首页改点「AI自动广告连播」卡片
        self._log(f"[{task.label}] 重新开关 3 次仍卡在设置页，尝试退回首页改走 AI 卡片入口")
        self._set(task, detail="改走首页 AI 广告入口")
        for _ in range(2):
            keyevent(self.adb, task.serial, 4, display=task.display)
            self._sleep(1.5)
            img_b, st_b = self._state(task)
            if st_b == ST_AD_PLAYING:
                return "已开启AI看广告"
            if st_b == ST_AI:
                return self._ensure_ai_started(task, img_b)
            if st_b == ST_MINE:
                home_pt = (HOME_TAB[0], max(0, HOME_TAB[1] - int(task.bottom_inset)))
                self._tap(task, home_pt)
                self._sleep(2.0)
                img_b, st_b = self._state(task)
            if st_b == ST_HOME:
                self._tap(task, AI_BANNER)
                self._sleep(3.0)
                img_b, st_b = self._state(task)
                if st_b == ST_AD_PLAYING:
                    return "已开启AI看广告"
                if st_b == ST_AI:
                    return self._ensure_ai_started(task, img_b)
                break
        raise AdbError("重新开关 3 次后仍卡在设置页")

    # ---- 全流程 ----
    def run(self, vms, accounts, running_only=False, cached_icons_map=None):
        """完整流程：启动实例 -> 发现/复用分身 -> 逐个处理。

        返回任务列表。
        """
        try:
            if self.adb.start_server():
                self._log(f"adb 服务端已启动（端口 {self.adb.server_port}，与 MuMu 互不干扰）")
            if running_only:
                serials = self.running_serials(vms)
            else:
                serials = self.ensure_instances(vms)
            tasks, icons_map = self._discover_tasks(
                vms, serials, accounts, cached_icons_map=cached_icons_map,
            )
            mode = "并行" if self.parallel > 1 else "顺序"
            self._log(f"共 {len(tasks)} 个分身待处理（{mode}）")
        except InterruptedError:
            self._log("已停止")
            return []
        except Exception as e:  # noqa: BLE001
            self._log(f"准备阶段失败: {e}")
            self._record_error("准备阶段", str(e))
            return []

        self._execute_tasks(tasks, icons_map)
        return tasks

    def run_existing_tasks(self, tasks, icons_map=None):
        """对已有任务列表原地重新执行，直接复用已打开窗口与图标缓存（按需懒加载）。"""
        icons_map = {k: dict(v) for k, v in (icons_map or {}).items() if v}
        try:
            self.adb.start_server()
            missing = sorted({(t.vm_index, t.vm_name) for t in tasks if not t.serial})
            if missing:
                serials = self.running_serials(missing)
                for t in tasks:
                    if not t.serial:
                        t.serial = serials.get(t.vm_index)
            self.last_icons_map = dict(icons_map)
        except InterruptedError:
            self._log("已停止")
            return tasks
        except Exception as e:  # noqa: BLE001
            self._log(f"重试准备失败: {e}")
            self._record_error("重试准备", str(e))
            return tasks

        init_detail = "等待开启看广告" if self.ads_only else "等待重试"
        for t in tasks:
            self._set(t, ST_PENDING, init_detail)
        self._execute_tasks(tasks, icons_map)
        return tasks

    def _execute_tasks(self, tasks, icons_map):
        groups = {}
        for t in tasks:
            groups.setdefault(t.vm_index, []).append(t)
        if self.parallel <= 1 or len(groups) <= 1:
            for ts in groups.values():
                self._run_group(ts, icons_map)
        else:
            threads = []
            for ts in groups.values():
                th = threading.Thread(target=self._run_group, args=(ts, icons_map), daemon=True)
                th.start()
                threads.append(th)
                time.sleep(1.2)  # 错开启动
            for th in threads:
                th.join()

    def _run_group(self, tasks, icons_map):
        """处理一个实例的全部分身，最后再整体复查一遍是否都还开着。"""
        for t in tasks:
            if self.stop.is_set():
                self._set(t, ST_SKIP, "已停止")
                continue
            self._run_one(t, icons_map)
        self._verify(tasks, icons_map)

    def _run_one(self, task, icons_map):
        """处理一个任务（含连接异常重试），返回是否成功。"""
        if not task.serial:
            self._set(task, ST_SKIP, "实例未开机")
            return False
        try:
            self.run_task(task, icons_map)
            self._log(f"[{task.label}] {task.status}: {task.detail}")
            return True
        except InterruptedError:
            self._set(task, ST_SKIP, "已停止")
            return False
        except Exception as e:  # noqa: BLE001
            if is_transient(str(e)):
                self._log(f"[{task.label}] 连接异常，重连后重试: {e}")
                try:
                    self.adb.reconnect(task.serial)
                    self._sleep(3)
                    self.run_task(task, icons_map)
                    self._log(f"[{task.label}] {task.status}: {task.detail}")
                    return True
                except InterruptedError:
                    self._set(task, ST_SKIP, "已停止")
                    return False
                except Exception as e2:  # noqa: BLE001
                    e = e2
            self._record_error(task.label, str(e))
            self._log(f"[{task.label}] 失败: {e}")
            self._set(task, ST_FAIL, str(e)[:80])
            return False

    def _verify(self, tasks, icons_map):
        """收尾复查：确保每个分身窗口都在、进程活着；不在就重开。"""
        if self.stop.is_set():
            return
        d0_ok = [t for t in tasks if t.status == ST_OK and t.display == 0]
        single_display_mode = len(d0_ok) >= 2
        if single_display_mode:
            self._log("提示：当前实例处于单屏模式（未开启后台保活），复查仅校验进程存活")
        for _ in range(2):
            bad = []
            for t in tasks:
                if self.stop.is_set() or not t.serial or t.status not in (ST_OK, ST_FAIL):
                    continue
                try:
                    if single_display_mode:
                        if not app_process(self.adb, t.serial, t.user):
                            bad.append(t)
                    else:
                        if app_display(self.adb, t.serial, t.user) is None \
                                or not app_process(self.adb, t.serial, t.user):
                            bad.append(t)
                except AdbError:
                    bad.append(t)
            if not bad:
                return
            self._log(f"复查：{len(bad)} 个分身已不在运行，重新打开 -> "
                      + "、".join(t.label for t in bad))
            for t in bad:
                if self.stop.is_set():
                    return
                try:
                    self._set(t, ST_RUNNING, "复查重开")
                    self._open(t, icons_map, force=True)
                    self._settle_and_handle(t, icons_map, retry=0, reused=False)
                    self._clear_error(t.label)
                    self._log(f"[{t.label}] 复查重开完成: {t.detail}")
                except InterruptedError:
                    self._set(t, ST_SKIP, "已停止")
                    return
                except Exception as e:  # noqa: BLE001
                    self._record_error(t.label, f"复查重开失败: {e}")
                    self._set(t, ST_FAIL, f"复查重开失败: {str(e)[:60]}")

    @staticmethod
    def summary(tasks):
        return (f"成功 {sum(1 for t in tasks if t.status == ST_OK)}，"
                f"失败 {sum(1 for t in tasks if t.status == ST_FAIL)}，"
                f"跳过 {sum(1 for t in tasks if t.status == ST_SKIP)}")
