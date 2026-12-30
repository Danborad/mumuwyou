# -*- coding: utf-8 -*-
"""本地一键发版脚本：更新版本号、打包 exe、生成校验文件、提交打 tag 并发布 GitHub Release。

用法:
  python release.py 1.0.1 "修复若干识别问题"
  python release.py 1.0.1 --skip-build --no-gh
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys

from version import (
    CHECKSUM_ASSET_NAME,
    GITHUB_OWNER,
    GITHUB_REPO,
    LOCAL_EXE_NAME,
    RELEASE_ASSET_NAME,
)

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(ROOT_DIR, "version.py")
DIST_EXE = os.path.join(ROOT_DIR, "dist", LOCAL_EXE_NAME)
RELEASE_DIR = os.path.join(ROOT_DIR, "_build", "release")
STAGED_EXE = os.path.join(RELEASE_DIR, RELEASE_ASSET_NAME)
STAGED_SHA = os.path.join(RELEASE_DIR, CHECKSUM_ASSET_NAME)


def run_cmd(cmd, cwd=ROOT_DIR, check=True):
    print(">>", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=cwd)
    if check and proc.returncode != 0:
        raise SystemExit(f"命令执行失败（退出码 {proc.returncode}）: {' '.join(cmd)}")
    return proc


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def validate_version(ver):
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", ver):
        raise SystemExit(f"版本号格式无效: {ver}（示例: 1.0.1 或 1.1.0-beta.1）")


def update_version_py(new_ver):
    with open(VERSION_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    updated, count = re.subn(
        r'^(APP_VERSION\s*=\s*")[^"]*(")',
        rf'\g<1>{new_ver}\g<2>',
        text,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise SystemExit("未能在 version.py 中唯一匹配 APP_VERSION，已中止。")
    with open(VERSION_FILE, "w", encoding="utf-8") as f:
        f.write(updated)


def ensure_no_sensitive_staged():
    out = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only"],
        cwd=ROOT_DIR, text=True, encoding="utf-8", errors="replace",
    )
    for line in out.splitlines():
        name = line.strip()
        low = name.lower()
        if (
            low.endswith("config.json")
            or ("账号" in name)
            or ("密码" in name)
            or low.endswith(".exe")
        ):
            raise SystemExit(f"检测到敏感/产物文件被暂存，已中止: {name}")


def build_exe():
    ico = os.path.join(ROOT_DIR, "app.ico")
    entry = os.path.join(ROOT_DIR, "mumu_gui.py")
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", os.path.splitext(LOCAL_EXE_NAME)[0],
        "--icon", ico,
        "--add-data", f"{ico};.",
        "--collect-all", "customtkinter",
        "--hidden-import", "PIL._tkinter_finder",
        "--distpath", os.path.join(ROOT_DIR, "dist"),
        "--workpath", os.path.join(ROOT_DIR, "_build"),
        "--specpath", os.path.join(ROOT_DIR, "_build"),
        entry,
    ]
    run_cmd(cmd)


def stage_release_assets():
    if not os.path.exists(DIST_EXE):
        raise SystemExit(f"找不到打包产物: {DIST_EXE}")
    os.makedirs(RELEASE_DIR, exist_ok=True)
    shutil.copy2(DIST_EXE, STAGED_EXE)
    digest = sha256_file(STAGED_EXE)
    with open(STAGED_SHA, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{digest}  {RELEASE_ASSET_NAME}\n")
    print(f"已准备发布资产: {STAGED_EXE}")
    print(f"SHA-256: {digest}")
    return digest


def main():
    pos = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if not pos:
        print("用法: python release.py <版本号> [更新说明] [--skip-build] [--no-gh]")
        sys.exit(2)

    ver = pos[0].strip().lstrip("vV")
    notes = pos[1].strip() if len(pos) > 1 else f"Release v{ver}"
    validate_version(ver)

    tag = f"v{ver}"
    skip_build = "--skip-build" in flags
    no_gh = "--no-gh" in flags

    update_version_py(ver)
    print(f"已更新 version.py -> APP_VERSION = \"{ver}\"")

    if not skip_build:
        build_exe()
    stage_release_assets()

    run_cmd(["git", "add", "version.py"])
    ensure_no_sensitive_staged()
    diff_rc = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT_DIR).returncode
    if diff_rc != 0:
        run_cmd(["git", "commit", "-m", f"release: {tag}"])

    tag_exists = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        cwd=ROOT_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0
    if not tag_exists:
        run_cmd(["git", "tag", "-a", tag, "-m", notes])

    if not no_gh:
        run_cmd(["git", "push", "origin", "main"])
        run_cmd(["git", "push", "origin", tag])
        rel_exists = subprocess.run(
            ["gh", "release", "view", tag, "-R", f"{GITHUB_OWNER}/{GITHUB_REPO}"],
            cwd=ROOT_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0
        if rel_exists:
            run_cmd([
                "gh", "release", "upload", tag,
                STAGED_EXE, STAGED_SHA,
                "-R", f"{GITHUB_OWNER}/{GITHUB_REPO}",
                "--clobber",
            ])
        else:
            run_cmd([
                "gh", "release", "create", tag,
                STAGED_EXE, STAGED_SHA,
                "-R", f"{GITHUB_OWNER}/{GITHUB_REPO}",
                "--title", f"无忧计划 MuMu 批量助手 {tag}",
                "--notes", notes,
            ])
        print(f"已发布 GitHub Release: https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/tag/{tag}")
    else:
        print(f"已完成本地构建与打 tag（{tag}），已跳过推送与 GitHub Release 创建。")


if __name__ == "__main__":
    main()
