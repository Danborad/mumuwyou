# -*- coding: utf-8 -*-
"""
MuMu 模拟器「无忧计划」批量打开 / 自动登录 / 自动升级 核心模块。

分身机制（MuMu 12）：
  - 原生桌面（display 0）上有分身图标：「无忧计划」「#N1 无忧计划」…「#N4 无忧计划」。
  - 点击某个图标后，对应分身（Android 次级用户）在**自己的窗口（独立 display）**里打开，
    当前用户不变，所有分身可以同时开着（MuMu 窗口里表现为多个标签页）。
  - 分身窗口不在默认 display 上，`uiautomator dump` 读不到它的控件树，
    所以界面识别用 `screencap -d <display>` 截图 + 像素特征，点击/输入用 `input -d <display>`。
"""
import io
import json
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

PKG = "com.dgccvi.app"
LAUNCH_ACT = "com.dgccvi.app/.SplashActivity"

DEFAULT_MUMU_DIR = r"C:\Program Files\Netease\MuMu"
DEFAULT_ADB = r"C:\Program Files\Netease\MuMu\nx_main\adb.exe"
DEFAULT_ACC_FILE = os.path.join(os.path.expanduser("~"), "Desktop", "无忧账号密码.txt")
# 独立 adb 服务端口，避开 MuMu 使用的 5037
DEFAULT_ADB_PORT = 5039

# 基准分辨率（所有预设坐标均基于 900x1600）
BASE_SIZE = (900, 1600)

# 登录页固定坐标（900x1600）
ACC_FIELD = (472, 705)
PWD_FIELD = (472, 793)
AGREE_BOX = (64, 1501)
LOGIN_BTN = (450, 962)
UPGRADE_BTN = (450, 977)
ACC_RECT = (188, 680, 756, 730)
PWD_RECT = (188, 768, 756, 818)
AGREE_RECT = (46, 1478, 84, 1522)

# AI 自动看广告：我的 -> 右上角设置 -> AI 自动看广告开关（900x1600）
HOME_TAB = (90, 1550)
MINE_TAB = (810, 1550)
SETTING_GEAR = (836, 79)
AD_SWITCH = (791, 830)
AI_BANNER = (232, 846)

# 界面状态
ST_LOGIN = "login"
ST_UPGRADE = "upgrade"
ST_NOTICE = "notice"
ST_HOME = "home"
ST_MINE = "mine"
ST_SETTINGS = "settings"
ST_AI = "ai"
ST_AD_PLAYING = "ad_playing"
ST_UNKNOWN = "unknown"

AD_ACTIVITY_KEYS = (
    "openadsdk", "msdk", "byazt", "reward", "fullscreenvideo", "ttvideo",
    "ttdelegate", "kwad", "sigmob", "mbridge", "gromore", "ksad", "adactivity",
)

# 界面用 pythonw 启动时没有控制台，子进程不加这个标志会各弹一个终端窗口
CREATE_NO_WINDOW = 0x08000000


def run_hidden(cmd, timeout=60, env=None):
    """运行外部命令，不弹出控制台窗口。"""
    return subprocess.run(
        cmd, capture_output=True, timeout=timeout, env=env,
        creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def is_process_running(image_name):
    """检查指定 Windows 进程是否正在运行。"""
    if os.name != "nt":
        return False
    try:
        p = run_hidden(["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH"], timeout=10)
        txt = p.stdout.decode("gb18030", "replace").lower()
        return image_name.lower() in txt
    except Exception:  # noqa: BLE001
        return False


def _is_valid_mumu_dir(path):
    if not path or not os.path.isdir(path):
        return False
    return os.path.exists(os.path.join(path, "nx_main", "mumu-cli.exe"))


def auto_detect_mumu_dir(preferred=None):
    """跨电脑自动探测 MuMu 安装目录。

    优先级：
      1) preferred（已有配置且有效）
      2) 正在运行的 MuMuNxMain.exe 进程路径
      3) Windows 注册表卸载项 / Netease 项
      4) 常见盘符与常见安装目录
    返回 (mumu_dir, adb_path)
    """
    if _is_valid_mumu_dir(preferred):
        return preferred, os.path.join(preferred, "nx_main", "adb.exe")

    candidates = []

    # 1) 正在运行的进程路径
    if os.name == "nt":
        try:
            p = run_hidden([
                "powershell", "-NoProfile", "-Command",
                "(Get-Process -Name MuMuNxMain -ErrorAction SilentlyContinue | Select-Object -First 1).Path"
            ], timeout=6)
            exe = p.stdout.decode("utf-8", "replace").strip()
            if exe and os.path.exists(exe):
                candidates.append(os.path.dirname(os.path.dirname(exe)))
        except Exception:  # noqa: BLE001
            pass

        # 2) 注册表查找
        try:
            import winreg
            reg_paths = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            ]
            for root_key, sub_path in reg_paths:
                try:
                    with winreg.OpenKey(root_key, sub_path) as k:
                        count = winreg.QueryInfoKey(k)[0]
                        for idx in range(count):
                            try:
                                name = winreg.EnumKey(k, idx)
                                with winreg.OpenKey(k, name) as sk:
                                    disp = ""
                                    try:
                                        disp = str(winreg.QueryValueEx(sk, "DisplayName")[0])
                                    except OSError:
                                        pass
                                    if "mumu" not in disp.lower() and "mumu" not in name.lower():
                                        continue
                                    for val_name in ("InstallLocation", "DisplayIcon"):
                                        try:
                                            v = str(winreg.QueryValueEx(sk, val_name)[0]).strip().strip('"')
                                            if not v:
                                                continue
                                            v = v.split(",")[0].strip().strip('"')
                                            if os.path.isfile(v):
                                                v = os.path.dirname(v)
                                            candidates.append(v)
                                            candidates.append(os.path.dirname(v))
                                        except OSError:
                                            pass
                            except OSError:
                                continue
                except OSError:
                    continue
        except Exception:  # noqa: BLE001
            pass

        # 3) 常见盘符扫描
        for drive in ("C:", "D:", "E:", "F:", "G:", "H:"):
            if not os.path.exists(drive + "\\"):
                continue
            for rel in (
                r"Program Files\Netease\MuMu",
                r"Program Files\Netease\MuMuPlayer-12.0",
                r"Program Files (x86)\Netease\MuMu",
                r"Netease\MuMu",
                r"MuMu",
                r"MuMuPlayer-12.0",
            ):
                candidates.append(os.path.join(drive + "\\", rel))

    for c in candidates:
        if _is_valid_mumu_dir(c):
            return c, os.path.join(c, "nx_main", "adb.exe")

    fallback = preferred or DEFAULT_MUMU_DIR
    return fallback, os.path.join(fallback, "nx_main", "adb.exe")


class AdbError(Exception):
    pass


# 连接类错误关键字（冷启动时 adb 连接常被模拟器侧断开）
TRANSIENT_KEYS = (
    "closed", "device offline", "not found", "cannot connect", "connection reset",
    "protocol fault", "no devices", "unauthorized", "still connecting", "transport",
)


def is_transient(text):
    t = (text or "").lower()
    return any(k in t for k in TRANSIENT_KEYS)


class Adb:
    """adb 封装。

    默认使用独立的 adb 服务端口（ANDROID_ADB_SERVER_PORT），避免与 MuMu 自身使用的
    5037 端口上的 adb 服务端互相踢掉连接。
    """

    def __init__(self, path=DEFAULT_ADB, retries=4, server_port=DEFAULT_ADB_PORT):
        self.path = path
        self.retries = retries
        self.server_port = server_port
        self._env = dict(os.environ, ANDROID_ADB_SERVER_PORT=str(server_port)) if server_port else None

    def run(self, serial, *args, timeout=60, binary=False):
        cmd = [self.path]
        if serial:
            cmd += ["-s", serial]
        cmd += [str(a) for a in args]
        try:
            p = run_hidden(cmd, timeout=timeout, env=self._env)
        except subprocess.TimeoutExpired:
            raise AdbError(f"adb 超时: {' '.join(cmd)}")
        out = p.stdout if binary else p.stdout.decode("utf-8", "replace")
        return out, p.stderr.decode("utf-8", "replace"), p.returncode

    def shell(self, serial, cmd, timeout=60, retries=None):
        """执行 shell 命令；遇到连接类错误自动重连并重试。"""
        n = self.retries if retries is None else retries
        last = ""
        for attempt in range(n + 1):
            out, err, rc = self.run(serial, "shell", cmd, timeout=timeout)
            text = (out or "") + (err or "")
            if self._is_adb_error(text, rc):
                last = text.strip() or f"(无输出, rc={rc})"
                if attempt < n:
                    time.sleep(1.5 * (attempt + 1))
                    self.reconnect(serial)
                    continue
                raise AdbError(f"shell 失败: {cmd} -> {last}")
            if rc != 0 and "error" in text.lower():
                raise AdbError(f"shell 失败: {cmd} -> {text.strip()}")
            return out.strip()

    @staticmethod
    def _is_adb_error(text, rc):
        t = (text or "").strip().lower()
        if t.startswith("adb: error") or t.startswith("error:"):
            return True
        if rc != 0 and not t:
            return True  # 连接被断开时常见：没有输出、返回码非 0
        return rc != 0 and any(k in t for k in TRANSIENT_KEYS)

    def start_server(self):
        """确认 adb 服务端可用；独立端口被占用时回退到默认端口。"""
        _, err, rc = self.run(None, "start-server", timeout=60)
        if rc == 0:
            return True
        self.server_port = None
        self._env = None
        _, err2, rc2 = self.run(None, "start-server", timeout=60)
        if rc2 != 0:
            raise AdbError(f"adb 服务端启动失败: {err.strip()} / {err2.strip()}")
        return False

    def connect(self, serial):
        out, _, _ = self.run(None, "connect", serial, timeout=30)
        return out.strip()

    def reconnect(self, serial):
        """断开后重新连接（失败不抛，供重试用）。"""
        try:
            self.run(None, "disconnect", serial, timeout=20)
        except AdbError:
            pass
        time.sleep(0.5)
        try:
            self.connect(serial)
        except AdbError:
            pass

    def state(self, serial):
        out, err, _ = self.run(serial, "get-state", timeout=20)
        return (out or err).strip()

    def ensure_online(self, serial, timeout=90, interval=2, stop=None):
        """确保设备处于 device 状态。"""
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            if stop and stop.is_set():
                raise InterruptedError("已停止")
            try:
                self.connect(serial)
                st = self.state(serial)
                if st == "device":
                    return True
                last = st
            except AdbError as e:
                last = str(e)
            try:
                self.run(None, "disconnect", serial, timeout=20)
            except AdbError:
                pass
            time.sleep(interval)
        raise AdbError(f"{serial} 无法连接（{last}）")

    def wait_boot(self, serial, timeout=120, interval=2, stop=None):
        """等待 Android 系统启动完成。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if stop and stop.is_set():
                raise InterruptedError("已停止")
            try:
                if self.shell(serial, "getprop sys.boot_completed", retries=1).strip() == "1":
                    return True
            except AdbError:
                pass
            time.sleep(interval)
        raise AdbError(f"{serial} 等待系统启动完成超时")

    def devices(self):
        out, _, _ = self.run(None, "devices")
        res = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                res.append((parts[0], parts[1]))
        return res


class MumuCli:
    """mumu-cli.exe 封装。"""

    def __init__(self, path):
        self.path = path

    def _json(self, *args, timeout=300):
        try:
            p = run_hidden([self.path, *[str(a) for a in args]], timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"errcode": -1, "errmsg": "mumu-cli 超时"}
        txt = p.stdout.decode("utf-8", "replace").strip()
        if not txt:
            return {"errcode": p.returncode or -1,
                    "errmsg": p.stderr.decode("utf-8", "replace").strip()}
        try:
            return json.loads(txt)
        except json.JSONDecodeError:
            return {"errcode": -1, "errmsg": txt}

    def info(self, vmindex="all", timeout=60):
        data = self._json("info", "--vmindex", str(vmindex), timeout=timeout)
        if "errcode" in data:
            return {}
        if vmindex == "all":
            return {int(k): v for k, v in data.items() if isinstance(v, dict)}
        return {int(vmindex): data}

    def launch(self, indexes):
        return self._json("control", "--vmindex", _idx(indexes), "launch")

    def shutdown(self, indexes):
        return self._json("control", "--vmindex", _idx(indexes), "shutdown")

    def restart(self, indexes):
        return self._json("control", "--vmindex", _idx(indexes), "restart")

    def get_setting(self, index, key, timeout=30):
        data = self._json("setting", "--vmindex", str(index), "--key", str(key), timeout=timeout)
        if not isinstance(data, dict) or "errcode" in data:
            return None
        return data.get(key)

    def set_setting(self, index, key, value, timeout=30):
        return self._json(
            "setting", "--vmindex", str(index), "--key", str(key), "--value", str(value),
            timeout=timeout,
        )

    def wait_stopped(self, index, timeout=60, interval=1.5, stop=None):
        """等待实例完全停止（进程与 Android 均退出）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if stop and stop.is_set():
                raise InterruptedError("已停止")
            info = self.info(index).get(int(index), {})
            if not info.get("is_process_started") and not info.get("is_android_started"):
                return True
            time.sleep(interval)
        raise AdbError(f"实例 {index} 等待关机超时")

    def wait_started(self, index, timeout=300, interval=3, stop=None):
        """等待实例 Android 启动完成，返回 (serial, info)。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if stop and stop.is_set():
                raise InterruptedError("已停止")
            info = self.info(index).get(int(index), {})
            if info.get("is_android_started") and info.get("adb_port"):
                return f"127.0.0.1:{info['adb_port']}", info
            err = info.get("launch_err_msg")
            if err:
                raise AdbError(f"实例 {index} 启动失败: {err}")
            time.sleep(interval)
        raise AdbError(f"实例 {index} 启动超时")

    def users(self, adb, serial):
        """返回实例内的用户 id 列表（按 id 升序）。"""
        out = adb.shell(serial, "pm list users")
        res = sorted(int(m) for m in re.findall(r"UserInfo\{(\d+):", out))
        if not res:
            raise AdbError(f"未读到用户列表（可能 Android 尚未就绪）: {out.strip()[:80]!r}")
        return res

    def clone_users(self, adb, serial, pkg=PKG, attempts=3):
        """返回装有指定包名的用户 id 列表；系统刚启动时重试。"""
        last = None
        for i in range(attempts):
            try:
                res = []
                for u in self.users(adb, serial):
                    out = adb.shell(serial, f"pm list packages --user {u} {pkg}")
                    if pkg in out:
                        res.append(u)
                return res
            except AdbError as e:
                last = e
                if i < attempts - 1:
                    time.sleep(5)
        raise AdbError(f"扫描分身失败: {last}")


def _idx(indexes):
    if isinstance(indexes, (list, tuple, set)):
        return ",".join(str(i) for i in indexes)
    return str(indexes)


# ---------- display / 窗口 ----------

def list_displays(adb, serial):
    """返回实例内所有 display：[{id, focus, app, user, pkg, activity, size, top_inset, bottom_inset}]。"""
    out = adb.shell(serial, "dumpsys window displays")
    res, cur = [], None
    for line in out.splitlines():
        m = re.match(r"\s*Display: mDisplayId=(\d+)", line)
        if m:
            cur = {
                "id": int(m.group(1)), "focus": "", "app": "", "user": None,
                "pkg": "", "activity": "", "size": None, "top_inset": 0, "bottom_inset": 0,
            }
            res.append(cur)
        elif cur is not None:
            if not cur["focus"]:
                m = re.search(r"mCurrentFocus=(.+)$", line)
                if m:
                    cur["focus"] = m.group(1).strip()
            if not cur["app"]:
                m = re.search(r"mFocusedApp=(.+)$", line)
                if m:
                    cur["app"] = m.group(1).strip()
            if cur["size"] is None:
                m = re.search(r"\bcur=(\d+)x(\d+)", line) or re.search(r"\binit=(\d+)x(\d+)", line)
                if m:
                    cur["size"] = (int(m.group(1)), int(m.group(2)))
            m_sb = re.search(
                r"InsetsSource type=ITYPE_STATUS_BAR frame=\[\d+,(\d+)\]\[\d+,(\d+)\] visible=true",
                line,
            )
            if m_sb:
                h = max(0, int(m_sb.group(2)) - int(m_sb.group(1)))
                if h > cur["top_inset"]:
                    cur["top_inset"] = h
            m_nb = re.search(
                r"InsetsSource type=ITYPE_NAVIGATION_BAR frame=\[\d+,(\d+)\]\[\d+,(\d+)\] visible=true",
                line,
            )
            if m_nb:
                h = max(0, int(m_nb.group(2)) - int(m_nb.group(1)))
                if h > cur["bottom_inset"]:
                    cur["bottom_inset"] = h
    for d in res:
        # mFocusedApp 经常是 "null"，不能用 `app or focus` 短路，必须逐个做正则匹配
        for src in (d["app"], d["focus"]):
            if not src or src == "null":
                continue
            m = re.search(r"\bu(\d+)\s+([\w.]+)/([\w.$]+)", src)
            if m:
                d["user"] = int(m.group(1))
                d["pkg"] = m.group(2)
                d["activity"] = m.group(3)
                break
            m = re.search(r"\bu(\d+)\s+([\w.]+)", src)
            if m:
                d["user"] = int(m.group(1))
                d["pkg"] = m.group(2)
                break
    return res


def is_ad_activity(activity):
    """根据前台 Activity 名称判断是否正在播放全屏广告。"""
    act = (activity or "").strip()
    if not act:
        return False
    low = act.lower()
    if low in (".mainactivity", "mainactivity", ".splashactivity", "splashactivity"):
        return False
    return any(k in low for k in AD_ACTIVITY_KEYS)


def app_display_info(adb, serial, user, pkg=PKG):
    """返回指定用户应用所在 display 的完整信息（含归一化 inset）；不存在返回 None。"""
    for d in list_displays(adb, serial):
        if d["pkg"] == pkg and d["user"] == user:
            size = d.get("size")
            scale = (BASE_SIZE[1] / size[1]) if (size and size[1] > 0) else 1.0
            info = dict(d)
            info["top_inset_norm"] = int(round(d.get("top_inset", 0) * scale))
            info["bottom_inset_norm"] = int(round(d.get("bottom_inset", 0) * scale))
            return info
    return None


def display_insets(adb, serial, display):
    """返回指定 display 换算到 900x1600 基准坐标系后的 (top_inset, bottom_inset)。"""
    try:
        for d in list_displays(adb, serial):
            if d["id"] == int(display):
                size = d.get("size")
                scale = (BASE_SIZE[1] / size[1]) if (size and size[1] > 0) else 1.0
                top = int(round(d.get("top_inset", 0) * scale))
                bot = int(round(d.get("bottom_inset", 0) * scale))
                return top, bot
    except AdbError:
        pass
    return 0, 0


def app_display(adb, serial, user, pkg=PKG):
    """返回指定用户应用所在的 display id；窗口不存在返回 None。"""
    for d in list_displays(adb, serial):
        if d["pkg"] == pkg and d["user"] == user:
            return d["id"]
    return None


def app_process(adb, serial, user, pkg=PKG):
    """指定用户的应用进程是否存活。

    注意：grep 找不到匹配时会返回 rc=1，必须用 `|| true` 防止 adb.shell 误判为断连。
    """
    out = adb.shell(serial, f"ps -A | grep -F {pkg} || true")
    user_re = re.compile(rf"\bu{int(user)}_a\d+\b")
    for line in out.splitlines():
        if pkg in line and "grep" not in line and user_re.search(line):
            return True
    return False


def force_stop(adb, serial, user, pkg=PKG):
    adb.shell(serial, f"am force-stop --user {int(user)} {pkg}")


# ---------- 桌面图标（display 0，可用 uiautomator） ----------

NODE_ATTRS = ("text", "resource-id", "class", "bounds", "clickable",
              "checked", "password", "enabled", "content-desc", "package")


def dump_ui(adb, serial, retries=4):
    """导出 display 0 的界面节点列表（仅默认 display 可用）。"""
    last_err = None
    for attempt in range(retries):
        try:
            adb.shell(serial, "uiautomator dump /sdcard/ui.xml", timeout=40)
            raw, err, rc = adb.run(serial, "exec-out", "cat", "/sdcard/ui.xml",
                                   binary=True, timeout=40)
            if rc != 0 or not raw:
                raise AdbError((err or "").strip() or f"读取界面文件失败 rc={rc}")
            txt = raw.decode("utf-8", "replace")
            root = ET.fromstring(txt.encode("utf-8"))
            nodes = []
            for n in root.iter("node"):
                d = {k: n.get(k, "") for k in NODE_ATTRS}
                d["norm"] = re.sub(r"\s+", "", d["text"])
                d["rect"] = _rect(d["bounds"])
                nodes.append(d)
            return nodes
        except Exception as e:  # noqa: BLE001
            last_err = e
            if is_transient(str(e)) and attempt < retries - 1:
                adb.reconnect(serial)
            time.sleep(1.5)
    raise AdbError(f"界面导出失败: {last_err}")


def _rect(bounds):
    m = re.match(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)


def center(node):
    x1, y1, x2, y2 = node["rect"]
    return (x1 + x2) // 2, (y1 + y2) // 2


def go_home(adb, serial, display=0):
    adb.shell(serial, f"input -d {int(display)} keyevent 3")


def desktop_icons(adb, serial, attempts=3):
    """回桌面并读取分身图标，返回 {图标文字(去空格): (x, y)}。"""
    for i in range(attempts):
        try:
            go_home(adb, serial, 0)
            time.sleep(2)
            nodes = dump_ui(adb, serial)
        except AdbError:
            if i == attempts - 1:
                raise
            time.sleep(2)
            continue
        icons = {}
        for n in nodes:
            if not n["rect"] or n["clickable"] != "true":
                continue
            if re.fullmatch(r"(#N\d+)?无忧计划", n["norm"]):
                icons[n["norm"]] = center(n)
        if icons:
            return icons
        time.sleep(2)
    raise AdbError("桌面上找不到无忧计划图标")


# ---------- 截图与界面识别 ----------

def screenshot(adb, serial, display=None, retries=3):
    """截取指定 display 的画面，返回 PIL.Image(RGB)。"""
    if Image is None:
        raise AdbError("缺少 Pillow，无法做界面识别（请安装 pillow）")
    args = ["exec-out", "screencap"]
    if display is not None:
        args += ["-d", str(display)]
    args += ["-p"]
    last = ""
    for attempt in range(retries):
        raw, err, rc = adb.run(serial, *args, binary=True, timeout=60)
        if rc == 0 and raw[:4] == b"\x89PNG":
            try:
                return Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception as e:  # noqa: BLE001
                last = str(e)
        else:
            last = (err or "").strip() or f"rc={rc}"
        if is_transient(last) and attempt < retries - 1:
            adb.reconnect(serial)
        time.sleep(1.5)
    raise AdbError(f"截图失败: {last}")


def _norm_img(img):
    return img.resize(BASE_SIZE) if img.size != BASE_SIZE else img


def scale_point(x, y, size=None):
    """将 900x1600 基准坐标按实际截图分辨率等比缩放。"""
    if not size or size == BASE_SIZE:
        return int(x), int(y)
    w, h = size
    return int(round(x * w / BASE_SIZE[0])), int(round(y * h / BASE_SIZE[1]))


def _patch(img, x, y, r=4):
    w, h = img.size
    x = max(r, min(w - 1 - r, int(x)))
    y = max(r, min(h - 1 - r, int(y)))
    px = [img.getpixel((x + dx, y + dy)) for dx in range(-r, r + 1) for dy in range(-r, r + 1)]
    n = len(px)
    return tuple(sum(c[i] for c in px) // n for i in range(3))


def _is_blue(c):
    r, g, b = c
    return b >= 200 and r <= 150 and (b - r) >= 70


def _is_dark(c):
    return max(c) <= 135


def _is_dark_navy(c):
    """AI 页面深海军蓝头卡特征（区别于纯黑或升级弹窗的灰暗遮罩）。"""
    r, g, b = c
    return max(c) <= 120 and b >= r + 8


def _is_lightblue(c):
    r, g, b = c
    return 215 <= r <= 248 and 220 <= g <= 252 and b >= 245 and (b - r) >= 8


def _is_white(c):
    return min(c) >= 235


def _is_gray(c):
    r, g, b = c
    return abs(r - g) <= 12 and abs(g - b) <= 12 and 190 <= r <= 245


def _top_white_bar(im, top_inset=0):
    """白色顶部导航栏检测（优先避开居中标题文字）。"""
    y_side = 55 + int(top_inset)
    if _is_white(_patch(im, 200, y_side)) and _is_white(_patch(im, 700, y_side)):
        return True
    return _is_white(_patch(im, 450, 80 + int(top_inset)))


def is_ai_page(img, top_inset=0):
    """判断是否为「AI 自动看广告」页面（兼容运行态与待机/达上限态）。"""
    im = _norm_img(img)
    if _has_dark_side_backdrop(im):
        return False
    if not _top_white_bar(im, top_inset=top_inset):
        return False
    y_hdr = 200 + int(top_inset)
    pts = (
        _patch(im, 150, y_hdr),
        _patch(im, 450, y_hdr),
        _patch(im, 750, y_hdr),
    )
    return all(_is_dark(c) for c in pts) and sum(1 for c in pts if _is_dark_navy(c)) >= 2


def find_ai_start_button(img, top_inset=0):
    """在 AI 自动看广告页定位蓝色「开启 AI 自动看广告」按钮；运行中返回 None。"""
    im = _norm_img(img)
    bands = _find_wide_blue_bands(im, 1000 + int(top_inset), 1320 + int(top_inset), min_h=42)
    if bands:
        y1, y2 = bands[0]
        return (450, (y1 + y2) // 2)
    return None


def ai_page_status(img, top_inset=0):
    """识别 AI 自动看广告页子状态：running / limit / idle。"""
    im = _norm_img(img)
    r, g, b = _patch(im, 71, 447 + int(top_inset), r=4)
    if g >= 150 and (g - r) >= 50 and (g - b) >= 35:
        return "running"
    if find_ai_start_button(im, top_inset=top_inset) is None:
        return "running"
    if r >= 200 and 110 <= g <= 195 and b <= 65:
        return "limit"
    return "idle"


def find_login_layout(img):
    """动态识别登录页并定位关键控件坐标（900x1600 基准空间），兼容有无状态栏与不同 DPI。"""
    im = _norm_img(img)
    if _is_dark(_patch(im, 450, 1300)):
        return None
    if is_ai_page(im) or _is_dark(_patch(im, 450, 200)) or _is_dark(_patch(im, 150, 200)):
        return None
    tab1 = _patch(im, 90, 1540)
    tab2 = _patch(im, 270, 1540)
    if not (_is_lightblue(tab1) and _is_lightblue(tab2)):
        # 软键盘弹起遮挡底部时，允许回退检查顶部两侧浅蓝背景
        top_lb = _is_lightblue(_patch(im, 120, 120)) and _is_lightblue(_patch(im, 780, 120))
        if not top_lb:
            return None

    # 扫描宽幅实心蓝色「登录」按钮带
    ys = [
        y for y in range(680, 1300, 2)
        if all(_is_blue(im.getpixel((x, y))) for x in (200, 300, 600, 700))
    ]
    runs = []
    for y in ys:
        if not runs or y > runs[-1][1] + 4:
            runs.append([y, y])
        else:
            runs[-1][1] = y

    btn_run = None
    for y1, y2 in runs:
        if (y2 - y1) >= 40:
            if y1 >= 40 and _is_white(_patch(im, 200, y1 - 22)) and _is_white(_patch(im, 450, y1 - 22)):
                btn_run = (y1, y2)
                break
    if not btn_run:
        return None

    btn_y1, btn_y2 = btn_run
    btn_cy = (btn_y1 + btn_y2) // 2
    dy = btn_cy - LOGIN_BTN[1]

    # 在按钮上方白色卡片左侧扫描账号/密码深色小图标聚类
    scan_top = max(350, btn_y1 - 360)
    scan_bot = max(scan_top + 10, btn_y1 - 55)
    icon_rows = []
    for y in range(scan_top, scan_bot, 2):
        dark_cnt = sum(1 for x in range(125, 205, 2) if max(im.getpixel((x, y))) < 110)
        if dark_cnt >= 2:
            icon_rows.append(y)

    clusters = []
    for y in icon_rows:
        if not clusters or y > clusters[-1][1] + 14:
            clusters.append([y, y])
        else:
            clusters[-1][1] = y

    valid_clusters = []
    for cy1, cy2 in clusters:
        ch = cy2 - cy1
        cy = (cy1 + cy2) // 2
        if 12 <= ch <= 65 and min(_patch(im, 450, cy)) >= 210:
            valid_clusters.append((cy1, cy2, cy))

    if len(valid_clusters) >= 2 and 55 <= (valid_clusters[-1][2] - valid_clusters[-2][2]) <= 150:
        acc_y, pwd_y = valid_clusters[-2][2], valid_clusters[-1][2]
    else:
        acc_y, pwd_y = ACC_FIELD[1] + dy, PWD_FIELD[1] + dy

    # 扫描左下角协议勾选框
    bg_ref = _patch(im, 25, 1545)
    cb_rows = []
    for y in range(1360, 1565, 2):
        xs = []
        for x in range(36, 92, 2):
            c = im.getpixel((x, y))
            if _is_blue(c) or sum(abs(c[i] - bg_ref[i]) for i in range(3)) > 45:
                xs.append(x)
        if xs and (max(xs) - min(xs)) >= 14:
            cb_rows.append((y, min(xs), max(xs)))

    cb_clusters = []
    for y, x1, x2 in cb_rows:
        if not cb_clusters or y > cb_clusters[-1][1] + 6:
            cb_clusters.append([y, y, x1, x2])
        else:
            cb_clusters[-1][1] = y
            cb_clusters[-1][2] = min(cb_clusters[-1][2], x1)
            cb_clusters[-1][3] = max(cb_clusters[-1][3], x2)

    agree_box = AGREE_BOX
    for ay1, ay2, ax1, ax2 in reversed(cb_clusters):
        if 14 <= (ay2 - ay1) <= 52 and 14 <= (ax2 - ax1) <= 52:
            agree_box = ((ax1 + ax2) // 2, (ay1 + ay2) // 2)
            break

    return {
        "login_btn": (450, btn_cy),
        "acc_field": (472, acc_y),
        "pwd_field": (472, pwd_y),
        "acc_rect": (188, acc_y - 26, 756, acc_y + 26),
        "pwd_rect": (188, pwd_y - 26, 756, pwd_y + 26),
        "agree_box": agree_box,
        "agree_rect": (agree_box[0] - 20, agree_box[1] - 22, agree_box[0] + 20, agree_box[1] + 22),
        "btn_band": (btn_y1, btn_y2),
        "dy": dy,
    }


def find_upgrade_layout(img, top_inset=0):
    """动态识别升级弹窗并定位「立即升级」按钮坐标（900x1600 基准空间）。"""
    im = _norm_img(img)
    if not (_is_dark(_patch(im, 450, 1300)) or _is_dark(_patch(im, 450, 1440))):
        return None

    for dy in (0, int(top_inset) // 2, int(top_inset)):
        if _is_blue(_patch(im, 125, 560 + dy)) and _is_blue(_patch(im, 200, 977 + dy)):
            return {"upgrade_btn": (450, 977 + dy)}

    has_blue_hdr = any(
        sum(1 for x in (140, 450, 760) if _is_blue(im.getpixel((x, y)))) >= 2
        for y in range(440, 720, 4)
    )
    if not has_blue_hdr:
        return None

    ys = [
        y for y in range(840, 1220, 2)
        if all(_is_blue(im.getpixel((x, y))) for x in (200, 300, 600, 700))
    ]
    runs = []
    for y in ys:
        if not runs or y > runs[-1][1] + 4:
            runs.append([y, y])
        else:
            runs[-1][1] = y
    for y1, y2 in runs:
        if (y2 - y1) >= 36:
            return {"upgrade_btn": (450, (y1 + y2) // 2)}
    return None


def find_settings_switch_y(img, top_inset=0):
    """定位设置页「AI 自动看广告」开关的 Y 坐标（900x1600 基准空间）。"""
    im = _norm_img(img)

    def _matches(y):
        sw_l = _patch(im, 765, y)
        sw_r = _patch(im, 830, y)
        sw_off_like = _is_white(sw_l) and _is_gray(sw_r) and (sw_l[0] - sw_r[0]) >= 10
        sw_on_like = _is_blue(sw_l) and _is_white(sw_r)
        return sw_off_like or sw_on_like

    y0 = 830 + int(top_inset)
    if _matches(y0):
        return y0
    for y in range(max(700, y0 - 48), min(980, y0 + 54), 6):
        if _matches(y):
            return y
    return None


def _has_dark_side_backdrop(im):
    """弹窗半透明暗色遮罩检测：检查屏幕左右外缘 6 点。"""
    pts = ((8, 300), (891, 300), (8, 800), (891, 800), (8, 1300), (891, 1300))
    return sum(1 for x, y in pts if _is_dark(_patch(im, x, y, r=2))) >= 5


def _find_wide_blue_bands(im, y_start=0, y_end=1580, min_h=38):
    """扫描横跨 x=(200,300,600,700) 的宽幅蓝色色带，返回 [(y1, y2), ...]。"""
    ys = [
        y for y in range(max(0, int(y_start)), min(1600, int(y_end)), 2)
        if all(_is_blue(im.getpixel((x, y))) for x in (200, 300, 600, 700))
    ]
    runs = []
    for y in ys:
        if not runs or y > runs[-1][1] + 4:
            runs.append([y, y])
        else:
            runs[-1][1] = y
    return [(y1, y2) for y1, y2 in runs if (y2 - y1) >= min_h]


def find_notice_layout(img, top_inset=0):
    """动态识别公告/广告弹窗并定位「我已知晓」「今日不再提醒」「×」坐标（900x1600）。"""
    im = _norm_img(img)
    if not _has_dark_side_backdrop(im):
        return None
    bands = _find_wide_blue_bands(im, max(0, int(top_inset)), 1580, min_h=38)
    if not bands:
        return None

    # 形态 A：顶部蓝头 + 底部蓝按钮（「我已知晓」）
    if len(bands) >= 2:
        hdr_y1, hdr_y2 = bands[0]
        btn_y1, btn_y2 = bands[-1]
        if (btn_y1 - hdr_y2) >= 120:
            tall_modal = not _is_dark(_patch(im, 450, 1300))
            hdr_cy = (hdr_y1 + hdr_y2) // 2
            wide_hdr = (
                _is_blue(_patch(im, 60, hdr_cy, r=2))
                and _is_blue(_patch(im, 840, hdr_cy, r=2))
            )

            has_footer_radio = False
            dont_remind = None
            if btn_y2 + 60 < 1600:
                top_ok = (
                    _is_white(_patch(im, 150, btn_y2 + 16, r=2))
                    and _is_white(_patch(im, 750, btn_y2 + 16, r=2))
                )
                bot_ok = (
                    _is_white(_patch(im, 150, btn_y2 + 56, r=2))
                    and _is_white(_patch(im, 750, btn_y2 + 56, r=2))
                    and _is_white(_patch(im, 450, btn_y2 + 56, r=2))
                )
                if top_ok and bot_ok:
                    gray_cnt = sum(
                        1
                        for y in range(btn_y2 + 16, min(1598, btn_y2 + 55), 4)
                        for x in range(320, 580, 6)
                        if 100 <= min(im.getpixel((x, y))) < 225
                    )
                    if gray_cnt >= 8:
                        has_footer_radio = True
                        dont_remind = (450, btn_y2 + 36)

            close_btn = None
            x_pts = [
                (x, y)
                for y in range(hdr_y1 + 10, max(hdr_y1 + 12, hdr_y2 - 10), 2)
                for x in range(760, 865, 2)
                if _is_white(im.getpixel((x, y)))
            ]
            if len(x_pts) >= 6:
                xs = [p[0] for p in x_pts]
                yss = [p[1] for p in x_pts]
                if (max(xs) - min(xs)) <= 45 and (max(yss) - min(yss)) <= 45:
                    close_btn = ((min(xs) + max(xs)) // 2, (min(yss) + max(yss)) // 2)

            if tall_modal or wide_hdr or has_footer_radio or close_btn is not None:
                return {
                    "confirm_btn": (450, (btn_y1 + btn_y2) // 2),
                    "dont_remind": dont_remind,
                    "close_btn": close_btn,
                    "hdr_band": (hdr_y1, hdr_y2),
                    "btn_band": (btn_y1, btn_y2),
                }

    # 形态 B：无蓝头的通用暗遮罩广告/公告弹窗（底部一条宽蓝按钮）
    if len(bands) == 1:
        btn_y1, btn_y2 = bands[0]
        if btn_y1 >= 650 and (btn_y2 - btn_y1) <= 135:
            if not _is_dark(_patch(im, 450, max(100, btn_y1 - 150))):
                return {
                    "confirm_btn": (450, (btn_y1 + btn_y2) // 2),
                    "dont_remind": None,
                    "close_btn": None,
                    "hdr_band": None,
                    "btn_band": (btn_y1, btn_y2),
                }
    return None


def classify(img, top_inset=0, bottom_inset=0):
    """根据截图判断界面状态。

    notice / upgrade / ai / login / home / mine / settings / unknown
    """
    im = _norm_img(img)
    if find_notice_layout(im, top_inset=top_inset) is not None:
        return ST_NOTICE
    if find_upgrade_layout(im, top_inset=top_inset) is not None:
        return ST_UPGRADE
    if is_ai_page(im, top_inset=top_inset):
        return ST_AI
    if find_login_layout(im) is not None:
        return ST_LOGIN

    t_home = _patch(im, 60, 1540 - bottom_inset)  # 底部「首页」图标左缘（选中时为蓝）
    t_mine = _patch(im, 780, 1540 - bottom_inset) # 底部「我的」图标左缘（选中时为蓝）
    bar_y = 1540 - bottom_inset
    white_tab_bar = sum(1 for x in (200, 360, 540, 700) if _is_white(_patch(im, x, bar_y))) >= 3
    if white_tab_bar and _is_blue(t_mine) and not _is_blue(t_home):
        return ST_MINE
    if white_tab_bar and _is_blue(t_home) and not _is_blue(t_mine):
        return ST_HOME

    # 设置页：白色顶部导航栏 + 无底部蓝 tab + 开关左右有白/灰或蓝/白对比特征
    if _top_white_bar(im, top_inset=top_inset) and not _is_blue(t_home) and not _is_blue(t_mine):
        if find_settings_switch_y(im, top_inset=top_inset) is not None:
            return ST_SETTINGS
    return ST_UNKNOWN


def switch_is_on(img, top_inset=0):
    """设置页「AI 自动看广告」开关是否已打开。"""
    im = _norm_img(img)
    sw_y = find_settings_switch_y(im, top_inset=top_inset)
    if sw_y is None:
        sw_y = 830 + int(top_inset)
    return _is_blue(_patch(im, 765, sw_y))


def agree_is_checked(img, box=None):
    """登录页协议勾选框是否已勾选。"""
    im = _norm_img(img)
    bx, by = box or AGREE_BOX
    c = _patch(im, bx, by, r=6)
    r, g, b = c
    return b >= 200 and r <= 195 and (b - r) >= 50


def region_diff(img_a, img_b, rect):
    """两块区域（x1,y1,x2,y2）的平均像素差，0 表示完全相同。"""
    img_a = _norm_img(img_a)
    img_b = _norm_img(img_b)
    a = img_a.crop(rect).tobytes()
    b = img_b.crop(rect).tobytes()
    if len(a) != len(b) or not a:
        return 0.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


# ---------- 动作 ----------

def tap(adb, serial, x, y, display=None, size=None):
    sx, sy = scale_point(x, y, size)
    d = f"-d {int(display)} " if display is not None else ""
    adb.shell(serial, f"input {d}tap {sx} {sy}")


def keyevent(adb, serial, code, display=None):
    d = f"-d {int(display)} " if display is not None else ""
    adb.shell(serial, f"input {d}keyevent {code}")


def clear_input(adb, serial, display=None, count=28):
    """清空当前聚焦的输入框（移到末尾后连续退格，兼容全部 Android 版本）。"""
    d = f"-d {int(display)} " if display is not None else ""
    dels = " ".join(["67"] * int(count))
    adb.shell(serial, f"input {d}keyevent 123 && input {d}keyevent {dels}")


def _shell_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def input_text(adb, serial, text, display=None):
    """输入文本（adb input text：空格转 %s，转义 shell 特殊字符）。"""
    if not text:
        return
    d = f"-d {int(display)} " if display is not None else ""
    # adb shell 传给设备端 sh，再用单引号保护整串，避免 & ; ( ) $ 等被 shell 解释
    encoded = text.replace(" ", "%s")
    adb.shell(serial, f"input {d}text {_shell_quote(encoded)}")


def is_ime_shown(adb, serial):
    """判断设备当前是否弹起了软键盘。"""
    try:
        out = adb.shell(
            serial,
            "dumpsys input_method | grep -E 'mInputShown|mIsInputViewShown' || true",
            retries=1,
        )
        return ("mInputShown=true" in out) or ("mIsInputViewShown=true" in out)
    except AdbError:
        return False


def hide_ime(adb, serial, display=None):
    """仅当确认软键盘已弹起时发送返回键收起，避免误退出当前页面。"""
    if is_ime_shown(adb, serial):
        keyevent(adb, serial, 4, display=display)
        time.sleep(0.5)
        return True
    return False


def _ensure_desktop(adb, serial, timeout=6, stop=None):
    """点击桌面图标前，确保 display 0 当前停留在桌面（避免点进全屏 App 里）。"""
    deadline = time.time() + timeout
    pressed = False
    while time.time() < deadline:
        if stop and stop.is_set():
            raise InterruptedError("已停止")
        try:
            d0 = next((d for d in list_displays(adb, serial) if d["id"] == 0), None)
        except AdbError:
            return
        if not d0:
            return
        pkg = (d0.get("pkg") or "").lower()
        if not pkg or any(k in pkg for k in ("launcher", "lawnchair", "home")):
            return
        if not pressed:
            go_home(adb, serial, 0)
            pressed = True
        time.sleep(0.8)


def open_clone(adb, serial, pos, user, timeout=30, stop=None):
    """点击桌面图标打开分身，返回其所在 display id。"""
    _ensure_desktop(adb, serial, stop=stop)
    tap(adb, serial, pos[0], pos[1], display=0)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if stop and stop.is_set():
            raise InterruptedError("已停止")
        d = app_display(adb, serial, user)
        if d is not None:
            return d
        time.sleep(1.5)
    raise AdbError(f"点击图标后 user {user} 的窗口没有出现")


# ---------- 账号文本解析 ----------

def parse_accounts_text(text):
    """解析多格式账号文本，返回 [{"account": ..., "password": ..., "remark": ...}, ...]。

    支持格式：
      1) 同行键值：账号:13800000000 密码:xxx
      2) 多行键值：账号:13800000000 / 密码:xxx（中间可有或无空行，顺序不限）
      3) 分隔符每行一组：账号----密码 [----备注]（支持 ---- / , / ， / | / Tab / 空白）
    """
    items = []
    cur_acc = None
    cur_pwd = None
    cur_remark = ""

    def flush():
        nonlocal cur_acc, cur_pwd, cur_remark
        if cur_acc and cur_pwd:
            items.append({"account": cur_acc, "password": cur_pwd, "remark": cur_remark})
        cur_acc = cur_pwd = None
        cur_remark = ""

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            flush()
            continue

        # 1) 同一行同时包含 账号 与 密码
        m_both = re.search(
            r"(?:账|帐)号\s*[:：]\s*(\S+)\s+密码\s*[:：]\s*(\S+)(?:\s+(?:备注\s*[:：]\s*)?(.+))?$",
            line,
        )
        if m_both:
            flush()
            items.append({
                "account": m_both.group(1).strip(),
                "password": m_both.group(2).strip(),
                "remark": (m_both.group(3) or "").strip(),
            })
            continue

        # 2) 单行键值对（账号 / 密码 / 备注）
        m_kv = re.match(r"^([^:：]+)[:：]\s*(.*)$", line)
        if m_kv:
            k, v = m_kv.group(1).strip(), m_kv.group(2).strip()
            if "账号" in k or "帐号" in k:
                if cur_acc is not None:
                    flush()
                cur_acc = v
                if cur_acc and cur_pwd:
                    flush()
                continue
            if "密码" in k:
                if cur_pwd is not None:
                    flush()
                cur_pwd = v
                if cur_acc and cur_pwd:
                    flush()
                continue
            if "备注" in k and (cur_acc or cur_pwd):
                cur_remark = v
                continue

        # 3) 分隔符格式：---- / , / ， / | / Tab
        if re.search(r"----|[,，|\t]", line):
            parts = [p.strip() for p in re.split(r"\s*(?:----|[,，|\t])\s*", line, maxsplit=2)]
            if len(parts) >= 2 and parts[0] and parts[1]:
                flush()
                items.append({
                    "account": parts[0],
                    "password": parts[1],
                    "remark": parts[2] if len(parts) >= 3 else "",
                })
                continue

        # 4) 纯空格分隔的两列或三列
        parts = line.split()
        if len(parts) >= 2:
            flush()
            items.append({
                "account": parts[0].strip(),
                "password": parts[1].strip(),
                "remark": " ".join(parts[2:]).strip(),
            })

    flush()
    return items


def read_accounts(path):
    """读取账号文件，返回 [(账号, 密码), ...]。"""
    with open(path, "rb") as f:
        data = f.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030", errors="replace")
    return [(it["account"], it["password"]) for it in parse_accounts_text(text)]
