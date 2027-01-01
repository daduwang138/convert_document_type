"""构建「浏览器模式」本地服务包：exe 内置 Python/依赖，web/ 与 storage/ 外置。

用法：`py -3.12 build_server.py`
产物：`dist/文档转换服务/`，双击其中的 exe 即启动本地服务并打开浏览器。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "文档转换服务"
EXE_NAME = "文档转换服务.exe" if os.name == "nt" else "文档转换服务"

# cmd.exe 按系统 ANSI 代码页读取 .bat，写中文 exe 名会乱码；改成自动查找当前目录 exe。
START_BAT = """@echo off
cd /d "%~dp0"
set "EXE="
for %%F in ("*.exe") do if not defined EXE set "EXE=%%~fF"
if not defined EXE (
  echo exe not found
  exit /b 1
)
"%EXE%"
"""

STOP_BAT = """@echo off
cd /d "%~dp0"
if not exist storage\\server.pid (
  echo Service is not running.
  exit /b 1
)
set /p PID=<storage\\server.pid
taskkill /PID %PID% /F
if exist storage\\server.pid del storage\\server.pid
"""

START_SH = """#!/bin/sh
cd "$(dirname "$0")"
exec ./文档转换服务 "$@"
"""

# 给拿到目录的人看：新电脑上不需要 Python，也不需要装任何运行库。
INSTRUCTIONS = """文档格式转换器 使用说明（绿色免安装版）
==============================

一、启动
  本程序为绿色免安装版：整个目录复制到任意普通目录即可使用，
  不需要安装，也不会写入「卸载程序」；本目录内 storage\\ 保存任务数据。
  双击「文档转换服务.exe」即可，或双击「start.bat」。
  启动后会打开一个黑色控制台窗口，窗口里会打印类似
      http://localhost:8000/
  的地址，并在几秒内自动打开浏览器。

  若浏览器没自动打开，请手动把控制台打印的地址复制到浏览器地址栏。
  不要直接双击 web\\index.html —— 那样打不开功能。

二、首次运行会弹一次 UAC（管理员确认）
  这是程序在申请 Windows 防火墙放行，允许本机浏览器访问本地服务。
  点「是」最好；点「否」服务也能启动，但浏览器可能连不上，
  此时按控制台给出的命令以管理员身份补一条规则，再重启本程序。

三、停止
  直接关闭控制台窗口，或双击「stop.bat」。

四、能做什么
  共 202 项能力（177 项格式转换 + 24 项文档操作 + 1 项 OCR），
  不需要联网、不上传文件。页面顶部三个页签：格式转换 / 文档操作 / 能力中心。
  图片互转支持 JPG/PNG/BMP/TIFF/WebP/GIF/ICO/AVIF/HEIC 九种格式，PSD 可导出合并图；
  相机 RAW（CR2/CR3/NEF/ARW/DNG 等）可解码为 9 种栅格图或 PDF（本包是否支持取决于打包时是否安装可选 rawpy，未包含时对应能力标不可用）；
  表格与结构化数据支持 CSV/TSV/JSON/YAML/XML/XLSX 互通（XML 可转 JSON/YAML），DOCM/DOTX/XLSM/XLTX/PPTM/PPSX/POTX 可按对应 Office 文档读取并另存为标准格式（不执行宏）；
  高级像素格式选项：黑白二值、调色板颜色数与抖动、16-bit PNG/TIFF、
  TIFF none/LZW/ZIP/G4、多页 TIFF、GIF/WebP/AVIF/HEIC 动图保留或首帧、ICO 多尺寸、
  ICC 保留/剥离/sRGB·Display P3·Adobe RGB（详见界面「图片导出与像素格式」面板）。
  不支持 JPEG XL（JXL）、CMYK 印刷链路与 HDR（已明确不做，不提供对应入口）。
  其中 14 条 Office 高保真转换需要本机装有 WPS、Microsoft Office 或 LibreOffice：
      doc / rtf / xls / xlsx / ppt / pptx → PDF
      ppt / pptx / xls / xlsx → PNG / JPG 图片
  没装时这些能力会显示为「不可用」并说明原因；请安装 WPS、Microsoft Office
  或 LibreOffice 后重新启动本程序（国内普通办公电脑优先安装 WPS 或 Office）。
  其余 PDF、图片、OCR、Word/Excel/PPT 反向转换（docx → PDF/PNG/JPG 有内置
  排版兜底，但复杂版式仍建议安装 Office）、合并/拆分/脱敏等文档操作不受影响。
  docx → PDF 即使没装 Office 也能转，只是改用程序内置排版，版式可能有差异。
  PDF → Word 支持「可编辑（flow）」与「保留原版式（fixed）」：显式选择「可编辑」时不做页数回退，
  页数可能多于源文件（单页高密度多栏等保护场景除外）；API 省略 layout（自动模式）会先完成
  版面修复并核验页数与版面，不达标才回退「保留原版式」（固定版式定位文本框），仍不一致或
  解析失败则按整页原图兜底（页数严格一致、页面不可编辑）。自动模式下 800 页以上超长 PDF
  默认直接采用固定定位版式。任务列表会显示 PDF → Word 产物的形态（可编辑 / 部分定位 /
  保留原版式 / 整页图片）、文本框占比、表格数量与页数一致性（显式 flow 未核验页数时显示
  「页数未核验」）；未选保留原版式却得到定位文本框或整页图片时会给出自动落版/回退提示。
  页数核验依赖本机 WPS / Office / LibreOffice；未安装时跳过核验，
  建议安装 WPS 或 Microsoft Office 以启用页数守护和高保真转换。
  打包版默认不打 TableFormer 表格模型（约 215 MB；运行期默认关闭且当前接入实测
  cell CER 低于 SLANet+，不打包它不降低默认精度）；默认精度路径保留随包的
  SLANet+ 表格结构模型与 OCR。确需 TableFormer 实验能力时在构建机设置
  CONVERT_INCLUDE_TABLEFORMER=1 后重新打包，并在运行期设置 CONVERT_TABLEFORMER=1。
  扫描件转 Word 默认按页流式处理并启用 4 路页面流水线；Windows 且本机 onnxruntime
  带 DirectML 时 OCR 自动用 GPU 加速，229 页扫描件在 Ryzen 7 H 255 / Radeon 780M
  实测约 13 分 47 秒（CPU 模式约慢 1.6 倍）；可用环境变量 CONVERT_OCR_DISABLE_DML=1
  强制 CPU，无 DirectML 或初始化失败也会自动回退 CPU。
  体积裁剪原则：不得删除默认启用的精度模型/算法或质量相关依赖，宁可体积大也不牺牲精度。
  打包版不含公式模型（pix2tex）；公式识别按启发式/当前 OCR 兜底并提示需人工校对。

五、文件与数据
  上传的临时文件、转换结果、任务记录都保存在本目录的 storage\\ 里，
  不会上传到网络。删除 storage\\ 会清空历史任务。
  本目录可以整体复制到别的电脑继续用；请整个文件夹一起拷，
  只拷 exe 会因为缺 _internal\\ 而无法启动。

六、常见问题
  · 端口被占用：程序会自动顺延到 8001～8009，以控制台打印的地址为准；
    也可以用命令行先 set CONVERT_PORT=9000 再启动。
  · 提示「已有实例运行」：先双击 stop.bat，再启动。
  · Windows 提示「已保护你的电脑」：这是未签名程序的正常提示，
    点「更多信息」→「仍要运行」即可。
  · 放在 C:\\Program Files 下无法启动：那里默认不可写，
    请放在桌面、D 盘等普通目录运行。
"""

STOP_SH = """#!/bin/sh
cd "$(dirname "$0")"
if [ ! -f storage/server.pid ]; then echo "service is not running"; exit 1; fi
kill "$(cat storage/server.pid)" && rm -f storage/server.pid
"""


def _write(path: Path, content: str, *, crlf: bool = False) -> None:
    path.write_text(
        content.replace("\n", "\r\n") if crlf else content,
        encoding="utf-8",
    )
    if path.suffix == ".sh" and os.name != "nt":
        path.chmod(0o755)


def main() -> None:
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "server.spec"],
        cwd=ROOT,
        check=True,
    )
    if not (DIST / EXE_NAME).is_file():
        raise SystemExit(f"打包产物缺少可执行文件：{DIST / EXE_NAME}")
    target_web = DIST / "web"
    if target_web.exists():
        shutil.rmtree(target_web)
    shutil.copytree(ROOT / "web", target_web)
    (DIST / "storage").mkdir(exist_ok=True)

    if os.name == "nt":
        _write(DIST / "start.bat", START_BAT, crlf=True)
        _write(DIST / "stop.bat", STOP_BAT, crlf=True)
    else:
        _write(DIST / "start.sh", START_SH)
        _write(DIST / "stop.sh", STOP_SH)

    _write(DIST / "使用说明.txt", INSTRUCTIONS, crlf=True)

    print(f"完成：{DIST / EXE_NAME}")
    print("分发整个目录；双击 exe（或 start 脚本）启动服务并自动打开浏览器。")
    print("web/ 可单独更新，storage/ 保存任务数据，stop 脚本可停止服务。")


if __name__ == "__main__":
    main()
