# 无忧计划 · MuMu 批量助手

批量管理多台 MuMu 12 实例及其「无忧计划」分身，自动完成：
自动开启后台保活 → 独立多屏打开分身（复用已打开窗口）→ 掉登录自动清空并填号登录 → 自动关闭公告弹窗（「今日不再提醒」+「我已知晓」）→ 自动点「立即升级」→ 自动进入「我的 → 设置」开启「AI 自动看广告」（含卡顿重开关与首页横幅兜底）→ 收尾存活复查。

## 主要功能

- **4 列 × 5 项一页全显任务看板**：
  - 全部 4 个 MuMu 实例 × 5 个分身在一页内平铺展示，无需滚动。
  - 每个卡片实时显示状态徽章、掩码账号与当前进度，鼠标悬停查看完整详情。
- **一键操作与窗口复用**：
  - 支持「开始批量打开」「仅处理已开机」「一键开启看广告」「只打开检查」「重试失败项」「停止」。
  - 先不开广告打开后，再点「一键开启看广告」会原地复用已打开的分身窗口和任务看板，不会重复扫桌面或重开 App。
  - 支持「一键关闭所有虚拟机」。
- **动态弹窗与识别优化**：
  - 自动识别不同内容长度/位置的公告弹窗与升级弹窗。
  - 兼容新装实例默认 48px 状态栏与 HDMI 独立多屏显示。
  - 开启「自动开启后台保活」后自动为未开启的实例设置 `app_keptlive=true` 并重启生效。
- **内置账号密码管理**：
  - 支持添加、编辑、排序、删除、显示/隐藏密码，本地自动保存到 `config.json`（不上传仓库）。
  - 支持「批量粘贴导入」与外部 `.txt` 导入/导出。
- **在线检查更新与多电脑同步（GitHub Releases）**：
  - 启动时自动后台检查更新，也可点击左下角「检查更新」或「路径与设置 → 立即检查更新」。
  - **绿色版 exe**：自动下载新版 `MuMuBatchTool.exe`，校验 `MZ` 文件头、文件大小与 `SHA-256`，退出后自动覆盖本地 `无忧计划MuMu批量助手.exe` 并重启，**完整保留本地 `config.json` 与账号密码**。
  - **源码模式**：有 `.git` 目录时执行 `git pull --ff-only`，无 `.git` 时下载源码包并仅覆盖白名单代码文件，不覆盖本地配置与账号。
  - 支持可选配置下载镜像前缀（如无代理环境）与可选 GitHub Token（公开仓库留空即可）。

## 快速使用

### 方式一：直接使用绿色版 exe（推荐）
从 [GitHub Releases](https://github.com/Danborad/mumuwyou/releases) 下载 `MuMuBatchTool.exe`（可重命名为 `无忧计划MuMu批量助手.exe`）双击运行即可。后续版本直接通过软件内「检查更新」一键同步。

### 方式二：源码运行
```bash
pip install -r requirements.txt
python mumu_gui.py
# 或双击 启动.bat
```

## 命令行用法

```bash
python run_cli.py version                  # 查看当前版本号
python run_cli.py update --check           # 检查在线更新
python run_cli.py update --apply           # 下载并应用更新
python run_cli.py update --mirror=URL      # 使用镜像前缀检查/下载更新
python run_cli.py check --running          # 打开并报告状态（不登录）
python run_cli.py run                      # 全流程（自动读取内置账号库或外部账号文件）
python run_cli.py run --running            # 只处理已开机实例
python run_cli.py run --vm=mumu1,mumu2     # 只处理指定实例
python run_cli.py run --parallel=1         # 关闭并行
python run_cli.py run --no-ads             # 不开启 AI 自动看广告
python run_cli.py run --no-upgrade         # 不自动点击立即升级
python run_cli.py run --no-keptlive        # 不自动开启后台保活
python run_cli.py ads --running            # 一键对已开机实例开启 AI 自动看广告
python run_cli.py shutdown                 # 一键关闭所有运行中的虚拟机
python run_cli.py scan                     # 只启动实例并列出桌面图标
```

## 发布新版本（多电脑同步）

1. 双击 `发布新版本.bat`（或运行 `python release.py 1.0.1 "更新说明"`）。
2. 脚本会自动更新 `version.py`、打包单文件 exe、生成 `MuMuBatchTool.exe` + `SHA256SUMS.txt`、提交并推送 tag，同时发布 GitHub Release。
3. 也可直接推送 `v*` tag，由 GitHub Actions 自动构建并上传 Windows exe（若本地已上传则自动跳过）。

## 账号格式支持

```text
13800000000----password123
13900000000----password456----备注1
账号:13800000000 密码:password123
```

或多行键值：

```text
账号:13800000000
密码:password123
```

## 目录与文件说明

| 文件 | 说明 |
|---|---|
| `mumu_gui.py` | CustomTkinter 图形界面（4 列任务看板、账号管理、设置、在线更新弹窗） |
| `updater.py` | 在线检查更新、SHA-256 校验、PowerShell 无感自替换与源码更新 |
| `version.py` | 当前版本号与 GitHub 仓库/发布资产配置 |
| `config_store.py` | 本地配置与内置账号持久化（`config.json`，已加入 `.gitignore`） |
| `batch.py` | 批量任务编排、后台保活、窗口复用、公告关闭、AI 看广告与重试 |
| `mumu_core.py` | MuMu CLI / adb / 截图像素动态识别 / 分辨率自适应操作 |
| `run_cli.py` | 命令行入口（含 `ads` / `shutdown` / `update` / `version`） |
| `release.py` / `发布新版本.bat` | 一键打包、校验、打 tag 与发布 GitHub Release |
| `启动.bat` / `打包exe.bat` | 源码一键启动 / 本地一键打包单文件 exe |
