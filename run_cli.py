# -*- coding: utf-8 -*-
"""命令行批量入口（无界面），用于验证与定时任务。

用法:
  python run_cli.py scan                    # 只启动实例并列出桌面图标
  python run_cli.py check                   # 打开各分身并报告状态（不登录、不点升级）
  python run_cli.py run                     # 全流程：启动实例 + 登录 + 升级 + AI看广告
  python run_cli.py ads --running           # 仅对已开机实例一键开启 AI 自动看广告（不重启）
  python run_cli.py shutdown                # 一键关闭所有正在运行的 MuMu 虚拟机
  python run_cli.py run --running           # 只处理已开机实例
  python run_cli.py run --vm=mumu1          # 只处理指定实例（逗号分隔）
  python run_cli.py run --parallel=1        # 关闭并行（默认 3 个实例并行）
  python run_cli.py run --no-ads            # 不开启 AI 自动看广告
  python run_cli.py run --no-upgrade        # 不自动点击立即升级
  python run_cli.py run --no-keptlive       # 不自动开启后台保活
  python run_cli.py version                 # 查看当前版本号
  python run_cli.py update [--check]        # 检查在线更新
  python run_cli.py update --apply          # 下载并应用最新更新
  python run_cli.py update --mirror=URL     # 使用镜像前缀检查/下载更新
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mumu_core import Adb, MumuCli, read_accounts
from config_store import APP_DIR, get_active_account_pairs, load_config
from batch import Runner
from updater import (
    UpdateError, apply_source_update, check_for_updates,
    current_exe_path, download_release_exe, is_frozen, launch_exe_updater,
)
from version import APP_VERSION


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _handle_update_cmd(cfg, flags):
    mirror = cfg.get("update_mirror", "")
    token = cfg.get("update_token", "")
    for f in flags:
        if f.startswith("--mirror="):
            mirror = f.split("=", 1)[1].strip()
    apply_now = "--apply" in flags
    try:
        rel = check_for_updates(
            current_version=APP_VERSION,
            token=token,
            mirror_prefix=mirror,
        )
    except UpdateError as e:
        log(f"检查更新失败: {e}")
        sys.exit(1)

    log(f"当前版本: v{APP_VERSION}，最新版本: v{rel.version} ({rel.tag_name})")
    if rel.exe_asset_name:
        size_mb = f"{rel.exe_size / (1024 * 1024):.1f} MB" if rel.exe_size else "未知大小"
        sha_flag = "有" if (rel.exe_digest or rel.checksum_url) else "无"
        log(f"安装包资产: {rel.exe_asset_name} ({size_mb})，SHA-256 校验: {sha_flag}")
    if rel.body:
        log(f"更新说明:\n{rel.body}")

    if not rel.has_update:
        log("当前已是最新版本。")
        return

    log(f"发现新版本 v{rel.version}: {rel.html_url}")
    if not apply_now:
        log("如需立即更新，请添加 --apply 参数。")
        return

    try:
        def _prog(done, total):
            if total > 0:
                pct = int(min(1.0, done / total) * 100)
                if pct % 20 == 0 or done == total:
                    log(f"进度: {pct}% ({done}/{total})")

        if is_frozen():
            dest = current_exe_path() + ".new"
            sha = download_release_exe(
                rel, dest, token=token, mirror_prefix=mirror, on_progress=_prog,
            )
            log(f"下载并校验成功 (sha256={sha[:16]}…)，正在启动替换程序…")
            launch_exe_updater(dest, relaunch=True)
        else:
            mode = apply_source_update(
                APP_DIR, rel, token=token, mirror_prefix=mirror, on_progress=_prog,
            )
            log(f"源码更新成功（方式: {mode}）")
    except UpdateError as e:
        log(f"更新失败: {e}")
        sys.exit(1)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if "--version" in flags or (args and args[0] == "version"):
        print(f"无忧计划 · MuMu 批量助手 v{APP_VERSION}")
        return

    mode = args[0] if args else "check"
    if mode not in ("scan", "check", "run", "ads", "shutdown", "update"):
        log(f"未知命令: {mode}（支持 scan / check / run / ads / shutdown / update / version）")
        sys.exit(2)

    cfg = load_config()
    if mode == "update":
        _handle_update_cmd(cfg, flags)
        return

    running_only = ("--running" in flags) or (mode == "ads")
    want_vms = None
    parallel = None
    for f in flags:
        if f.startswith("--vm="):
            want_vms = [x.strip() for x in f.split("=", 1)[1].split(",") if x.strip()]
        elif f.startswith("--parallel="):
            parallel = max(1, int(f.split("=", 1)[1]))

    cli = MumuCli(os.path.join(cfg["mumu_dir"], "nx_main", "mumu-cli.exe"))
    adb = Adb(cfg["adb_path"])

    info = cli.info("all")
    all_vms = [(i, v.get("name", f"实例{i}")) for i, v in sorted(info.items())]
    log(f"自动识别到 {len(all_vms)} 个 MuMu 实例: {all_vms}")

    if mode == "shutdown":
        running_ids = [
            i for i, v in sorted(info.items())
            if v.get("is_process_started") or v.get("is_android_started")
        ]
        if not running_ids:
            log("当前没有运行中的 MuMu 虚拟机")
            return
        log(f"正在关闭运行中的实例: {running_ids}")
        cli.shutdown(running_ids)
        for i in running_ids:
            try:
                cli.wait_stopped(i, timeout=30)
                log(f"实例 #{i} 已关闭")
            except Exception as e:  # noqa: BLE001
                log(f"实例 #{i} 等待关闭异常: {e}")
        return

    if want_vms is not None:
        vms = [(i, name) for i, name in all_vms if name in want_vms]
    else:
        saved = cfg.get("selected_vms")
        matched = [(i, name) for i, name in all_vms if saved and name in saved]
        # 首次运行或换到另一台电脑匹配不到旧名称时，自动选中本机全部实例
        vms = matched if matched else all_vms

    if parallel is None:
        parallel = max(1, len(vms))
    log(f"本次选中实例: {vms}（并行数={parallel}）")
    if not vms:
        log("未发现任何 MuMu 实例，请确认本机已安装并创建 MuMu 设备")
        sys.exit(1)

    if len(args) > 1:
        accounts = read_accounts(args[1])
    else:
        accounts = get_active_account_pairs(cfg)
    log(f"账号组数: {len(accounts)}")
    if mode == "run" and not accounts:
        log("警告: 当前未配置账号，若遇到掉登录的分身将无法自动登录")

    runner = Runner(
        cli, adb, log, stop_event=threading.Event(),
        do_login=(mode in ("run", "ads")),
        do_upgrade=(mode == "run" and "--no-upgrade" not in flags),
        do_ads=((mode == "ads") or (mode == "run" and "--no-ads" not in flags)),
        parallel=parallel,
        auto_keptlive=(mode == "run" and "--no-keptlive" not in flags),
        ads_only=(mode == "ads"),
    )

    if mode == "scan":
        adb.start_server()
        serials = runner.running_serials(vms) if running_only else runner.ensure_instances(vms)
        icons = runner.scan_icons(vms, serials)
        for i, ic in icons.items():
            log(f"实例 #{i}: {sorted(ic)}")
        return

    tasks = runner.run(vms, accounts, running_only=running_only)
    log(f"结束：{Runner.summary(tasks)}" if tasks else "未生成任务")
    for t in tasks:
        print(f"  {t.label:<20} {t.status:<5} {t.detail}")


if __name__ == "__main__":
    main()
