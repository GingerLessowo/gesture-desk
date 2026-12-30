# gesture-desk

[![CI](https://github.com/GingerLessowo/gesture-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/GingerLessowo/gesture-desk/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**中文** | [English](README_EN.md)

轻量的 Windows **摄像头手势控窗工具**（离线运行 · 低误触 · 适合手机打字 / 免手切窗场景）。

基于 Google **MediaPipe Tasks `HandLandmarker`** 与纯 `ctypes` Win32 API（`SendInput` / `GetLastInputInfo` / `EnumWindows`），无全局键鼠钩子，不上传任何画面。

![gesture-desk 合成演示预览（无真实画面或隐私）](assets/demo.gif)

## 核心特性

- **原生系统控窗**：最大化/还原（`Win+↑`）、左右分屏（`Win+←/→`）、原生任务视图（`Win+Tab`）、分屏选窗预览（Snap Assist）
- **低幅腕部光标**：进入任务视图后，自然张掌/放松手在舒适小区域内经 1-Euro 滤波平滑映射到当前屏幕，V 字或捏合冻结防抖点击；**分屏选窗（Snap Assist）自动只映射对侧半屏**（左甩分屏 → 右半屏，右甩分屏 → 左半屏），避免点偏回已分好的那一侧
- **多重防误触**：
  - **键鼠 10 秒防误触**：使用真实鼠标或键盘时自动静默暂停 10 秒并顺延，后台跳过模型推理降耗
  - **光标模式物理鼠标秒让权**：鼠标位移 `> 45px` 或按键即 1 帧内退出光标模式
  - **顶部 / 底部 ROI 屏蔽**：默认屏蔽画面顶部 42%（防挠头/摸脸）与底部 15%（防拿手机打字）
  - **姿势确认 + 松手锁存 + 运动守卫**：避免过渡姿势与甩手误触；握拳默认保持中性不绑动作
- **日常托盘形态**：系统托盘图标 + 右上角点击穿透极简状态点（独立 `tkinter` 进程），内置单实例互斥与异常退出弹窗，默认无预览窗降 CPU，支持热重载配置与可选开机自启

## 快速开始

### 环境要求

- Windows 10 / 11（64 位）
- Python 3.11+（推荐 [uv](https://github.com/astral-sh/uv)）
- 普通 USB / 内置摄像头

### 安装

```powershell
git clone https://github.com/GingerLessowo/gesture-desk.git
cd gesture-desk

# 创建虚拟环境并安装依赖（推荐 uv）
uv venv --python 3.11 .venv
uv pip install -r requirements.txt

# 或使用标准 venv
# python -m venv .venv
# .venv\Scripts\pip install -r requirements.txt

# 首次下载 MediaPipe 手部模型（约 7.8 MB，不随仓库打包）
.venv\Scripts\python.exe gesture_mvp.py --download-model --max-frames 1
```

### 运行

- **日常使用**：双击 [run_tray.bat](run_tray.bat)（无控制台黑框，系统托盘 + 右上角状态点，默认后台低功耗运行）
- **交互调试**：双击 [run_debug.bat](run_debug.bat)（默认 `DRY-RUN` 安全校准，按 `d` 切换 `LIVE`，按 `+/-` 实时缩放光标区，按 `r` 热重载 `config.json`，按 `m` 打点记录到 `debug_events.jsonl`）

## 手势操作一览

| 模式 | 手势 | 动作 | 说明 |
| --- | --- | --- | --- |
| **普通模式** | 五指张开（静止） | `Win+Tab` | 打开原生任务视图，自动切入光标选窗模式 |
| **普通模式** | 掌心向左 / 向右轻甩 | `Win+←` / `Win+→` | 左右分屏，自动进入 **Snap Assist 光标选窗模式** |
| **普通模式** | V 字（食指+中指，静止） | `Win+↑` | 当前窗口最大化 / 还原 |
| **任务视图 / 分屏预览** | 自然张掌 / 移动手 | 移动鼠标 | 小幅腕部舒适区 1-Euro 平滑映射（分屏预览自动映射到对侧半屏） |
| **任务视图 / 分屏预览** | V 字 或 捏合 | 左键点击 | 自动冻结光标防抖，点击后回到普通模式 |
| **分屏预览** | 快甩左 / 右 | 重分屏 | 无需先 `Esc`，直接换边 |
| **任务视图 / 分屏预览** | 五指张开（松手后） | `Esc` | 取消退出 |
| **任意模式** | 🤙 拇指+小指张开 | 暂停 / 恢复 | 握拳为安全休息态 |

## 防误触与全局控制

- **键鼠防误触 10 秒**：检测到真实鼠标（移动 / 点击 / 滚轮）或键盘操作时，暂停手势识别 **10 秒**；持续操作自动顺延，停手后自动恢复
- **物理鼠标秒让权**：光标模式下真实鼠标位移 **> 45px** 或按下任意键，立即退出光标模式并进入 10 秒防误触
- **手离画自动退出**：光标模式下手离画 **2.5 秒**自动退出，**8 秒**超时兜底
- **`Ctrl+Alt+G`**：全局暂停 / 恢复监听
- **`Ctrl+Alt+K`**：全局急停退出
- **托盘右键菜单**：暂停/恢复、调试预览窗开关、角落状态点开关、热重载 `config.json`、开机自启开关、打开目录、退出

## 配置说明（`config.json`）

常用可调项（修改后点击托盘「重载 config.json」或按预览窗 `r` 键立即生效）：

- `camera.index` / `camera.mirror`：摄像头编号与镜像翻转
- `roi.y_min` / `roi.y_max`：有效手势纵向区间（默认 `0.42`–`0.85`，按摄像头俯仰角微调）
- `cursor.x_min`–`x_max` / `cursor.y_min`–`y_max`：腕部光标映射舒适区（默认 `x: 0.54–0.78`、`y: 0.57–0.70`，按个人坐姿调整）
- `cursor.snap_assist_half_screen` / `cursor.snap_assist_half_pad`：分屏选窗时是否只映射对侧半屏及内缩边距（默认 `true` / `0.02`）
- `cursor.pinch_box_margin`：允许捏合点击超出光标框的缓冲边距（默认 `0.08`，防边缘/角落误点；设 `-1` 关闭限制）
- `input_guard.enabled` / `input_guard.seconds`：键鼠防误触开关与冷却秒数（默认 `true` / `10.0`）
- `thresholds.*`：确认帧数、冷却时间、甩动幅度与速度阈值
- `logging.diag` / `logging.max_bytes`：设为 `true`（或加 `--diag`）记录 1Hz 诊断日志到 `debug_events.jsonl`，默认超过 `5 MB` 自动轮转为 `.1` 备份
- `mappings.*`：各模式下手势到动作的映射

## 本地测试

单元测试完全离线，无需摄像头、GUI 或联网：

```powershell
python -m unittest discover -s tests -v
python window_actions.py --selftest
python tray_app.py --selftest
```

## 文件结构

- [tray_app.py](tray_app.py)：日常系统托盘入口（含单实例互斥与可选 Windows 开机自启）
- [status_dot.py](status_dot.py)：右上角点击穿透极简状态点（独立 `tkinter` 进程）
- [gesture_mvp.py](gesture_mvp.py)：核心识别引擎、防误触状态机与交互调试预览
- [window_actions.py](window_actions.py)：纯 `ctypes` Win32 `SendInput` / `GetLastInputInfo` / `EnumWindows` 控制层
- [config.json](config.json)：阈值、ROI、光标区、键鼠防误触与映射配置
- [tests/test_core.py](tests/test_core.py)：核心逻辑离线单元测试
- [window_picker.py](window_picker.py)：可选的 Win32 大号编号选窗条原型（方案 A 留档）

## 开源说明与许可

- 本项目源代码采用 [MIT License](LICENSE) 开源。
- 手部模型 `models/hand_landmarker.task` 由 Google MediaPipe 提供，**不包含在本仓库中**；请通过 `--download-model` 自动下载，并遵守其原始许可条款。
- 本项目依赖 `mediapipe`、`opencv-python`、`numpy`、`pystray`、`pillow`（见 [requirements.txt](requirements.txt)）。
