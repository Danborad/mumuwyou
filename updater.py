# -*- coding: utf-8 -*-
"""在线检查更新、下载校验与自替换更新模块（仅依赖 Python 标准库）。"""
from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from version import (
    APP_VERSION,
    CHECKSUM_ASSET_NAME,
    GITHUB_OWNER,
    GITHUB_REPO,
    RELEASE_ASSET_NAME,
)

# 仅允许向 GitHub 官方域名发送 Authorization 头（生产环境严格受限）
_ALLOWED_AUTH_HOSTS = ("api.github.com", "github.com")

_SAFE_SOURCE_EXTS = {".py", ".bat", ".md", ".ico"}
_SAFE_SOURCE_FILES = {"requirements.txt", ".gitignore", ".gitattributes"}
_EXCLUDED_DIR_PARTS = {".git", "dist", "_build", "build", "__pycache__", ".venv", "venv"}

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)


class UpdateError(RuntimeError):
    """在线更新流程中可向用户展示的错误。"""


@dataclass
class ReleaseInfo:
    tag_name: str
    version: str
    name: str
    body: str
    html_url: str
    published_at: str
    exe_asset_name: str = ""
    exe_download_url: str = ""
    exe_api_url: str = ""
    exe_size: int = 0
    exe_digest: str = ""
    checksum_url: str = ""
    checksum_api_url: str = ""
    zipball_url: str = ""
    has_update: bool = False


def parse_version(ver: str):
    """解析版本号为 (numeric_tuple, is_final, prerelease_str)。"""
    s = (ver or "").strip()
    if s.lower().startswith("v"):
        s = s[1:].strip()
    if not s:
        return ((0,), 0, "")

    # 去掉 build metadata（+...）
    s = s.split("+", 1)[0]
    if "-" in s:
        core, pre = s.split("-", 1)
        is_final = 0
        pre = pre.strip().lower()
    else:
        core, pre = s, ""
        is_final = 1

    nums = []
    for part in core.split("."):
        m = re.match(r"(\d+)", part.strip())
        if m:
            nums.append(int(m.group(1)))
        else:
            break
    if not nums:
        return ((0,), 0, pre)
    return (tuple(nums), is_final, pre)


def is_newer_version(remote_ver: str, local_ver: str = APP_VERSION) -> bool:
    """判断 remote_ver 是否严格高于 local_ver。"""
    r_nums, r_final, r_pre = parse_version(remote_ver)
    l_nums, l_final, l_pre = parse_version(local_ver)
    max_len = max(len(r_nums), len(l_nums))
    r_pad = r_nums + (0,) * (max_len - len(r_nums))
    l_pad = l_nums + (0,) * (max_len - len(l_nums))
    if r_pad != l_pad:
        return r_pad > l_pad
    if r_final != l_final:
        return r_final > l_final
    if r_final == 0 and r_pre != l_pre:
        # 简易自然序比较预发布标签（如 beta.2 > beta.1, beta.10 > beta.2）
        def _nat_key(txt):
            return [
                (0, int(tok)) if tok.isdigit() else (1, tok)
                for tok in re.split(r"(\d+)", txt) if tok
            ]
        return _nat_key(r_pre) > _nat_key(l_pre)
    return False


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        if len(ctx.get_ca_certs()) == 0:
            import certifi  # type: ignore
            ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        pass
    return ctx


def _normalize_mirror(mirror_prefix: str) -> str:
    m = (mirror_prefix or "").strip()
    if not m:
        return ""
    if not (
        m.startswith("https://")
        or m.startswith("http://127.0.0.1")
        or m.startswith("http://localhost")
    ):
        raise UpdateError("镜像前缀仅支持 https://（或本机 http://127.0.0.1 / http://localhost）。")
    return m if m.endswith("/") else (m + "/")


def _apply_mirror(url: str, mirror_prefix: str, token: str = "") -> str:
    """仅在未配置 Token 且目标为 GitHub 官方下载域名时应用镜像前缀。"""
    if not url:
        return url
    if token:
        return url
    prefix = _normalize_mirror(mirror_prefix)
    if not prefix:
        return url
    if url.startswith("https://github.com/") or url.startswith("https://objects.githubusercontent.com/"):
        return prefix + url
    return url


def _make_request(url: str, accept: str = "application/vnd.github+json", token: str = "") -> urllib.request.Request:
    req = urllib.request.Request(url)
    req.add_header("User-Agent", f"MuMuBatchTool/{APP_VERSION}")
    req.add_unredirected_header("Accept", accept)
    tok = (token or "").strip()
    if tok:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if host in _ALLOWED_AUTH_HOSTS:
            req.add_unredirected_header("Authorization", f"Bearer {tok}")
    return req


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_url(req: urllib.request.Request, timeout: int = 15):
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def _parse_sha256sums(text: str, asset_name: str = RELEASE_ASSET_NAME) -> str:
    """解析标准 sha256sum 文本，优先匹配 asset_name，其次匹配唯一 .exe 条目。"""
    target = (asset_name or RELEASE_ASSET_NAME).lower()
    exe_entries = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not m:
            continue
        digest = m.group(1).lower()
        fname = m.group(2).strip()
        base = os.path.basename(fname.replace("\\", "/")).lower()
        if fname.lower() == target or base == target:
            return digest
        if base.endswith(".exe"):
            exe_entries.append(digest)
    if len(exe_entries) == 1:
        return exe_entries[0]
    return ""


def _check_via_release_redirect(
    current_version: str,
    repo: str,
    mirror_prefix: str = "",
    timeout: int = 15,
    web_base: str = "https://github.com",
) -> ReleaseInfo:
    """API 限流（403）时的免 Token 回退：通过 /releases/latest 重定向解析最新 tag。"""
    web_base = web_base.rstrip("/")
    latest_url = f"{web_base}/{repo}/releases/latest"
    req_url = _apply_mirror(latest_url, mirror_prefix, token="")
    req = _make_request(req_url, accept="text/html,application/xhtml+xml", token="")

    final_url = ""
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_ssl_context()),
        _NoRedirectHandler(),
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            final_url = resp.geturl() or ""
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            final_url = e.headers.get("Location") or ""
        elif e.code == 404:
            raise UpdateError("仓库暂无已发布的 Release 版本（或私有仓库未配置 Token）。") from e
        else:
            raise UpdateError(f"GitHub 页面访问失败（HTTP {e.code}）。") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("无法连接 GitHub，请检查网络/代理或在「路径与设置」填写镜像前缀。") from e

    m = re.search(r"/releases/tag/([^/?#]+)", final_url)
    if not m:
        raise UpdateError("GitHub API 触发限流，且无法从 Release 重定向解析最新版本号。")

    tag = urllib.parse.unquote(m.group(1))
    ver = tag[1:] if tag.lower().startswith("v") else tag
    dl_base = f"{web_base}/{repo}/releases/download/{urllib.parse.quote(tag)}"
    return ReleaseInfo(
        tag_name=tag,
        version=ver,
        name=tag,
        body="（当前通过 GitHub 网页重定向检测到新版本，详情请点击「打开 Release 页面」查看。）",
        html_url=f"{web_base}/{repo}/releases/tag/{urllib.parse.quote(tag)}",
        published_at="",
        exe_asset_name=RELEASE_ASSET_NAME,
        exe_download_url=f"{dl_base}/{urllib.parse.quote(RELEASE_ASSET_NAME)}",
        exe_api_url="",
        exe_size=0,
        exe_digest="",
        checksum_url=f"{dl_base}/{urllib.parse.quote(CHECKSUM_ASSET_NAME)}",
        checksum_api_url="",
        zipball_url=f"{web_base}/{repo}/archive/refs/tags/{urllib.parse.quote(tag)}.zip",
        has_update=is_newer_version(ver, current_version),
    )


def check_for_updates(
    current_version: str = APP_VERSION,
    repo: str = f"{GITHUB_OWNER}/{GITHUB_REPO}",
    token: str = "",
    mirror_prefix: str = "",
    timeout: int = 15,
    api_base: str = "https://api.github.com",
    web_base: str = "https://github.com",
) -> ReleaseInfo:
    """检查 GitHub 最新 Release 并返回 ReleaseInfo。"""
    tok = (token or "").strip()
    api_base = api_base.rstrip("/")
    web_base = web_base.rstrip("/")
    url = f"{api_base}/repos/{repo}/releases/latest"
    req = _make_request(url, accept="application/vnd.github+json", token=tok)

    try:
        with _open_url(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("仓库暂无已发布的 Release 版本（或私有仓库未配置 Token）。") from e
        if e.code == 401:
            raise UpdateError("GitHub Token 无效或已过期，请在「路径与设置」检查 Token。") from e
        if e.code == 403:
            if not tok:
                return _check_via_release_redirect(
                    current_version=current_version,
                    repo=repo,
                    mirror_prefix=mirror_prefix,
                    timeout=timeout,
                    web_base=web_base,
                )
            raise UpdateError("GitHub API 访问被拒绝（可能限流或 Token 权限不足）。") from e
        raise UpdateError(f"检查更新失败（HTTP {e.code}）。") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("无法连接 GitHub，请检查网络/代理或在「路径与设置」填写镜像前缀。") from e

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise UpdateError("GitHub API 返回内容无法解析。") from e

    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("未在 Release 数据中找到版本号标签。")
    ver = tag[1:] if tag.lower().startswith("v") else tag
    assets = data.get("assets") or []

    exe_asset = None
    checksum_asset = None
    for a in assets:
        name = str(a.get("name") or "")
        low = name.lower()
        if low == RELEASE_ASSET_NAME.lower():
            exe_asset = a
        elif exe_asset is None and low.endswith(".exe"):
            exe_asset = a
        if low == CHECKSUM_ASSET_NAME.lower():
            checksum_asset = a

    exe_digest = ""
    if exe_asset:
        raw_digest = str(exe_asset.get("digest") or "").strip()
        if raw_digest.lower().startswith("sha256:"):
            exe_digest = raw_digest.split(":", 1)[1].strip().lower()
        elif re.fullmatch(r"[0-9a-fA-F]{64}", raw_digest):
            exe_digest = raw_digest.lower()

    return ReleaseInfo(
        tag_name=tag,
        version=ver,
        name=str(data.get("name") or tag).strip(),
        body=str(data.get("body") or "").strip(),
        html_url=str(data.get("html_url") or f"{web_base}/{repo}/releases/tag/{tag}").strip(),
        published_at=str(data.get("published_at") or "").strip(),
        exe_asset_name=str(exe_asset.get("name") or "") if exe_asset else "",
        exe_download_url=str(exe_asset.get("browser_download_url") or "") if exe_asset else "",
        exe_api_url=str(exe_asset.get("url") or "") if exe_asset else "",
        exe_size=int(exe_asset.get("size") or 0) if exe_asset else 0,
        exe_digest=exe_digest,
        checksum_url=str(checksum_asset.get("browser_download_url") or "") if checksum_asset else "",
        checksum_api_url=str(checksum_asset.get("url") or "") if checksum_asset else "",
        zipball_url=str(data.get("zipball_url") or f"{web_base}/{repo}/archive/refs/tags/{urllib.parse.quote(tag)}.zip"),
        has_update=is_newer_version(ver, current_version),
    )


def fetch_expected_sha256(
    release: ReleaseInfo,
    token: str = "",
    mirror_prefix: str = "",
    timeout: int = 15,
) -> str:
    """获取安装包期望的 SHA-256（优先用 Release API digest，其次下载 SHA256SUMS.txt）。"""
    if release.exe_digest:
        return release.exe_digest.lower()

    tok = (token or "").strip()
    if tok and release.checksum_api_url:
        url = release.checksum_api_url
        accept = "application/octet-stream"
    elif release.checksum_url:
        url = _apply_mirror(release.checksum_url, mirror_prefix, token=tok)
        accept = "text/plain"
    else:
        return ""

    req = _make_request(url, accept=accept, token=tok)
    try:
        with _open_url(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""
        raise UpdateError(f"下载校验文件失败（HTTP {e.code}）。") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("下载校验文件失败，请检查网络连接。") from e

    return _parse_sha256sums(text, release.exe_asset_name or RELEASE_ASSET_NAME)


def _check_dir_writable(dir_path: str):
    try:
        os.makedirs(dir_path, exist_ok=True)
        probe = os.path.join(dir_path, f".write_test_{os.getpid()}.tmp")
        with open(probe, "wb") as f:
            f.write(b"1")
        os.remove(probe)
    except OSError as e:
        raise UpdateError(f"目标目录没有写入权限：{dir_path}\n请将软件移至非系统目录后重试。") from e


def _safe_remove(path: str):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def download_release_exe(
    release: ReleaseInfo,
    dest_path: str,
    token: str = "",
    mirror_prefix: str = "",
    on_progress=None,
    cancel_event=None,
    timeout: int = 30,
) -> str:
    """流式下载 Release 中的 exe，并执行 MZ 文件头、大小与 SHA-256 校验。"""
    tok = (token or "").strip()
    if tok and release.exe_api_url:
        url = release.exe_api_url
        accept = "application/octet-stream"
    elif release.exe_download_url:
        url = _apply_mirror(release.exe_download_url, mirror_prefix, token=tok)
        accept = "application/octet-stream"
    else:
        raise UpdateError("该版本未提供可下载的 .exe 安装包，请打开 Release 页面手动下载。")

    dest_dir = os.path.dirname(os.path.abspath(dest_path))
    _check_dir_writable(dest_dir)

    expected_sha = ""
    if release.exe_digest or release.checksum_url or (tok and release.checksum_api_url):
        try:
            expected_sha = fetch_expected_sha256(
                release, token=tok, mirror_prefix=mirror_prefix, timeout=min(15, timeout),
            )
        except UpdateError:
            if release.exe_digest:
                expected_sha = release.exe_digest.lower()

    req = _make_request(url, accept=accept, token=tok)
    hasher = hashlib.sha256()
    downloaded = 0
    total = int(release.exe_size or 0)
    header_bytes = b""

    try:
        with _open_url(req, timeout=timeout) as resp:
            if not total:
                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit():
                    total = int(cl)
            with open(dest_path, "wb") as out:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateError("已取消下载。")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    if len(header_bytes) < 2:
                        header_bytes += chunk[: 2 - len(header_bytes)]
                    out.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
    except UpdateError:
        _safe_remove(dest_path)
        raise
    except urllib.error.HTTPError as e:
        _safe_remove(dest_path)
        if e.code == 404:
            raise UpdateError("未找到新版安装包文件（HTTP 404）。") from e
        raise UpdateError(f"下载安装包失败（HTTP {e.code}）。") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        _safe_remove(dest_path)
        raise UpdateError("下载安装包时网络中断，请检查网络或镜像前缀后重试。") from e

    if not header_bytes.startswith(b"MZ"):
        _safe_remove(dest_path)
        raise UpdateError("下载的文件不是有效的 Windows 可执行文件（可能镜像返回了错误页）。")

    if release.exe_size > 0 and downloaded != release.exe_size:
        _safe_remove(dest_path)
        raise UpdateError(f"安装包大小不一致（期望 {release.exe_size} 字节，实际 {downloaded} 字节），已删除。")

    actual_sha = hasher.hexdigest().lower()
    if expected_sha and actual_sha != expected_sha.lower():
        _safe_remove(dest_path)
        raise UpdateError("安装包 SHA-256 校验失败，已自动删除损坏文件。")

    return actual_sha


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def current_exe_path() -> str:
    return os.path.abspath(sys.executable)


def cleanup_old_update_files(app_dir: str = None, exe_path: str = None) -> None:
    """启动时静默清理上次更新残留的 .bak / .new 文件。"""
    targets = []
    if exe_path:
        targets.append(os.path.abspath(exe_path))
    elif is_frozen():
        targets.append(current_exe_path())
    elif app_dir:
        targets.append(os.path.join(os.path.abspath(app_dir), RELEASE_ASSET_NAME))

    for t in targets:
        _safe_remove(t + ".bak")
        _safe_remove(t + ".new")


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def launch_exe_updater(
    new_exe_path: str,
    target_exe: str = None,
    pid: int = None,
    relaunch: bool = True,
) -> str:
    """生成并异步启动 PowerShell 替换脚本，等待主进程退出后原子覆盖 exe 并重启。"""
    target = os.path.abspath(target_exe or current_exe_path())
    new_file = os.path.abspath(new_exe_path)
    if not os.path.exists(new_file):
        raise UpdateError(f"找不到已下载的新版文件：{new_file}")

    old_pid = int(os.getpid() if pid is None else pid)
    parent_pid = int(os.getppid()) if pid is None else 0
    backup = target + ".bak"
    script_path = os.path.join(tempfile.gettempdir(), f"mumu_batch_updater_{old_pid}.ps1")
    work_dir = os.path.dirname(target)
    relaunch_lit = "$true" if relaunch else "$false"

    script = f"""$ErrorActionPreference = 'Stop'
$OldPid = {old_pid}
$ParentPid = {parent_pid}
$TargetExe = {_ps_quote(target)}
$NewExe = {_ps_quote(new_file)}
$BackupExe = {_ps_quote(backup)}
$WorkDir = {_ps_quote(work_dir)}
$Relaunch = {relaunch_lit}
$SelfScript = $MyInvocation.MyCommand.Path

function Wait-PidExit([int]$TargetPid, [int]$MaxSeconds) {{
    if ($TargetPid -le 0) {{ return }}
    $deadline = (Get-Date).AddSeconds($MaxSeconds)
    while ((Get-Date) -lt $deadline) {{
        $p = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if (-not $p) {{ return }}
        Start-Sleep -Milliseconds 250
    }}
}}

try {{
    # 若父进程可执行文件路径与 TargetExe 相同（PyInstaller --onefile 引导进程），一并等待退出
    $WaitParent = $false
    if ($ParentPid -gt 0) {{
        try {{
            $pp = Get-Process -Id $ParentPid -ErrorAction SilentlyContinue
            if ($pp -and $pp.Path -and ([string]::Equals($pp.Path, $TargetExe, [System.StringComparison]::OrdinalIgnoreCase))) {{
                $WaitParent = $true
            }}
        }} catch {{}}
    }}

    Wait-PidExit -TargetPid $OldPid -MaxSeconds 30
    if ($WaitParent) {{
        Wait-PidExit -TargetPid $ParentPid -MaxSeconds 30
    }}
    Start-Sleep -Milliseconds 350

    if (-not (Test-Path -LiteralPath $NewExe)) {{
        exit 1
    }}

    $backedUp = $false
    for ($i = 0; $i -lt 20; $i++) {{
        try {{
            if (Test-Path -LiteralPath $BackupExe) {{
                Remove-Item -LiteralPath $BackupExe -Force -ErrorAction SilentlyContinue
            }}
            if (Test-Path -LiteralPath $TargetExe) {{
                Move-Item -LiteralPath $TargetExe -Destination $BackupExe -Force
                $backedUp = $true
            }}
            Move-Item -LiteralPath $NewExe -Destination $TargetExe -Force
            break
        }} catch {{
            if ($i -eq 19) {{
                if ($backedUp -and (Test-Path -LiteralPath $BackupExe) -and -not (Test-Path -LiteralPath $TargetExe)) {{
                    Move-Item -LiteralPath $BackupExe -Destination $TargetExe -Force -ErrorAction SilentlyContinue
                }}
                exit 2
            }}
            Start-Sleep -Milliseconds 400
        }}
    }}

    if ($Relaunch -and (Test-Path -LiteralPath $TargetExe)) {{
        Start-Process -FilePath $TargetExe -WorkingDirectory $WorkDir | Out-Null
    }}
}} finally {{
    if ($SelfScript -and (Test-Path -LiteralPath $SelfScript)) {{
        Remove-Item -LiteralPath $SelfScript -Force -ErrorAction SilentlyContinue
    }}
}}
"""
    with open(script_path, "w", encoding="utf-8-sig") as f:
        f.write(script)

    ps_exe = shutil.which("powershell") or "powershell.exe"
    cmd = [
        ps_exe,
        "-NoProfile",
        "-WindowStyle", "Hidden",
        "-ExecutionPolicy", "Bypass",
        "-File", script_path,
    ]
    subprocess.Popen(
        cmd,
        cwd=work_dir,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
    return script_path


def can_git_update(app_dir: str) -> bool:
    return os.path.isdir(os.path.join(app_dir, ".git")) and (shutil.which("git") is not None)


def _is_safe_source_relpath(rel_path: str) -> bool:
    """严格白名单过滤 zip 更新包内容，保护本地 config.json / 账号密码 / 构建产物。"""
    norm = rel_path.replace("\\", "/").lstrip("/")
    if not norm or norm.endswith("/"):
        return False
    parts = [p for p in norm.split("/") if p]
    if any(p in ("..", ".") for p in parts):
        return False
    if any(p.lower() in _EXCLUDED_DIR_PARTS for p in parts[:-1]):
        return False
    fname = parts[-1]
    low = fname.lower()
    if low == "config.json" or low.endswith(".config.json"):
        return False
    if ("账号" in fname) or ("密码" in fname) or low.startswith("accounts"):
        return False
    if low in _SAFE_SOURCE_FILES:
        return True
    _, ext = os.path.splitext(low)
    return ext in _SAFE_SOURCE_EXTS


def apply_source_update(
    app_dir: str,
    release: ReleaseInfo,
    token: str = "",
    mirror_prefix: str = "",
    on_progress=None,
    cancel_event=None,
    timeout: int = 30,
) -> str:
    """源码模式更新：有 .git 时执行 git pull --ff-only，否则下载 release zip 安全覆盖白名单文件。"""
    app_dir = os.path.abspath(app_dir)
    if can_git_update(app_dir):
        st = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=app_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
        if st.returncode != 0:
            raise UpdateError(f"检查 Git 状态失败：{(st.stderr or st.stdout).strip()}")
        if st.stdout.strip():
            raise UpdateError(
                "源码目录有未提交的本地修改，请先提交/还原后再自动更新，或直接从 GitHub Release 下载最新 exe。"
            )
        if on_progress is not None:
            on_progress(25, 100)
        fetch = subprocess.run(
            ["git", "fetch", "origin"],
            cwd=app_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
        if fetch.returncode != 0:
            raise UpdateError(f"git fetch 失败：{(fetch.stderr or fetch.stdout).strip()}")
        if on_progress is not None:
            on_progress(65, 100)
        pull = subprocess.run(
            ["git", "pull", "--ff-only", "origin", "main"],
            cwd=app_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=_CREATE_NO_WINDOW,
        )
        if pull.returncode != 0:
            raise UpdateError(f"git pull 失败：{(pull.stderr or pull.stdout).strip()}")
        if on_progress is not None:
            on_progress(100, 100)
        return "git"

    tok = (token or "").strip()
    archive_url = (
        f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/archive/refs/tags/"
        f"{urllib.parse.quote(release.tag_name)}.zip"
    )
    if (not tok and mirror_prefix) or not release.zipball_url:
        zip_url = archive_url
    else:
        zip_url = release.zipball_url
    req_url = _apply_mirror(zip_url, mirror_prefix, token=tok)
    req = _make_request(req_url, accept="application/vnd.github+json", token=tok)

    fd, tmp_zip = tempfile.mkstemp(prefix="mumu_src_update_", suffix=".zip")
    os.close(fd)
    try:
        with _open_url(req, timeout=timeout) as resp:
            cl = resp.headers.get("Content-Length")
            total = int(cl) if (cl and cl.isdigit()) else 0
            downloaded = 0
            with open(tmp_zip, "wb") as out:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise UpdateError("已取消下载。")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)

        with zipfile.ZipFile(tmp_zip, "r") as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            if not names:
                raise UpdateError("源码压缩包为空。")
            # GitHub archive zip 通常包含一层顶层目录
            first_parts = [n.replace("\\", "/").split("/", 1) for n in names]
            strip_root = all(len(p) == 2 for p in first_parts) and len({p[0] for p in first_parts}) == 1
            for info in zf.infolist():
                if info.is_dir():
                    continue
                raw_name = info.filename.replace("\\", "/")
                rel = raw_name.split("/", 1)[1] if (strip_root and "/" in raw_name) else raw_name
                if not _is_safe_source_relpath(rel):
                    continue
                dest = os.path.normpath(os.path.join(app_dir, rel))
                if os.path.commonpath([app_dir, dest]) != app_dir:
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(info, "r") as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    except UpdateError:
        raise
    except zipfile.BadZipFile as e:
        raise UpdateError("下载的源码更新包已损坏。") from e
    except urllib.error.HTTPError as e:
        raise UpdateError(f"下载源码更新包失败（HTTP {e.code}）。") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise UpdateError("下载或解压源码更新包失败，请检查网络与目录权限。") from e
    finally:
        _safe_remove(tmp_zip)

    return "zip"


def relaunch_source_app(entry_script: str) -> None:
    """源码模式重启 GUI。"""
    script = os.path.abspath(entry_script)
    work_dir = os.path.dirname(script)
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    subprocess.Popen(
        [exe, script],
        cwd=work_dir,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
