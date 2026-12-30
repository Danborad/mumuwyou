# -*- coding: utf-8 -*-
"""无忧计划批量打开工具 - 配置与内置账号持久化模块。"""
import json
import os
import sys

from mumu_core import (
    DEFAULT_ACC_FILE, DEFAULT_ADB, DEFAULT_MUMU_DIR,
    auto_detect_mumu_dir, parse_accounts_text,
)

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

DEFAULT_CONFIG = {
    "mumu_dir": DEFAULT_MUMU_DIR,
    "adb_path": DEFAULT_ADB,
    "acc_source": "builtin",   # "builtin" | "file"
    "acc_file": DEFAULT_ACC_FILE,
    "accounts": [],            # [{"account": "", "password": "", "remark": ""}]
    "selected_vms": None,      # None 表示自动全选本机识别到的所有 MuMu 实例
    "open_main": True,
    "auto_keptlive": True,
    "do_upgrade": True,
    "do_ads": True,
    "parallel": True,
    "appearance": "light",     # "light" | "dark"
    "auto_check_update": True,
    "update_mirror": "",       # 可选 GitHub 下载镜像前缀，留空直连/走系统代理
    "update_token": "",        # 可选 GitHub Token（公开仓库留空即可）
    "skipped_version": "",     # 已跳过提醒的版本号
}


def load_config(path=CONFIG_PATH):
    """加载配置；跨电脑迁移时自动探测 MuMu 路径，首次运行自动导入桌面账号文件。"""
    cfg = dict(DEFAULT_CONFIG)
    cfg["accounts"] = []

    exists = os.path.exists(path)
    if exists:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:  # noqa: BLE001
            pass

    # 跨电脑自适应：当前配置的 MuMu/adb 路径不存在时自动重新探测
    det_dir, det_adb = auto_detect_mumu_dir(cfg.get("mumu_dir"))
    cfg["mumu_dir"] = det_dir
    if not cfg.get("adb_path") or not os.path.exists(cfg["adb_path"]):
        cfg["adb_path"] = det_adb

    # 校验账号条目结构
    clean_accs = []
    for item in cfg.get("accounts") or []:
        if isinstance(item, dict):
            acc = str(item.get("account", "")).strip()
            pwd = str(item.get("password", "")).strip()
            remark = str(item.get("remark", "")).strip()
            if acc or pwd:
                clean_accs.append({"account": acc, "password": pwd, "remark": remark})
    cfg["accounts"] = clean_accs

    # 首次无配置文件且内置为空时，尝试从默认桌面账号文件静默导入
    if not exists and not cfg["accounts"] and os.path.exists(cfg["acc_file"]):
        try:
            imported = import_accounts_file(cfg["acc_file"])
            if imported:
                cfg["accounts"] = imported
                save_config(cfg, path)
        except Exception:  # noqa: BLE001
            pass

    return cfg


def save_config(cfg, path=CONFIG_PATH):
    """原子保存配置到本地 JSON 文件。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def import_accounts_file(file_path):
    """从外部 txt 文件解析账号列表，返回 [{"account", "password", "remark"}, ...]。"""
    with open(file_path, "rb") as f:
        data = f.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030", errors="replace")
    return parse_accounts_text(text)


def export_accounts_file(accounts, file_path):
    """将内置账号列表导出为文本文件（账号----密码[----备注]）。"""
    lines = []
    for item in accounts:
        acc = (item.get("account") or "").strip()
        pwd = (item.get("password") or "").strip()
        remark = (item.get("remark") or "").strip()
        if not acc or not pwd:
            continue
        if remark:
            lines.append(f"{acc}----{pwd}----{remark}")
        else:
            lines.append(f"{acc}----{pwd}")
    with open(file_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))


def get_active_account_pairs(cfg):
    """根据当前账号来源返回 [(account, password), ...]。"""
    if cfg.get("acc_source") == "file":
        path = cfg.get("acc_file") or ""
        if not path or not os.path.exists(path):
            return []
        return [(a["account"], a["password"]) for a in import_accounts_file(path)
                if a["account"] and a["password"]]
    return [(a["account"], a["password"]) for a in (cfg.get("accounts") or [])
            if a.get("account") and a.get("password")]
