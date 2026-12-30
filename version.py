# -*- coding: utf-8 -*-
"""版本与 GitHub 发布配置。"""

APP_VERSION = "1.0.0"
GITHUB_OWNER = "Danborad"
GITHUB_REPO = "mumuwyou"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"

# GitHub Releases 资产使用纯 ASCII 文件名，避免中文字符被清理；
# 本地下载替换时仍保持 LOCAL_EXE_NAME 不变。
RELEASE_ASSET_NAME = "MuMuBatchTool.exe"
LOCAL_EXE_NAME = "无忧计划MuMu批量助手.exe"
CHECKSUM_ASSET_NAME = "SHA256SUMS.txt"
