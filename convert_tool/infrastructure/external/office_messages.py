"""Office 外部套件缺失时的统一中文提示。

产品口径（2026-12-16 所有者确认）：绿色版不内置 LibreOffice 运行时；
干净 Windows 上明确引导用户安装 WPS、Microsoft Office 或 LibreOffice。
"""

from __future__ import annotations

OFFICE_INSTALL_GUIDE = (
    "请安装 WPS Office（国内常用）或 Microsoft Office；"
    "也可安装免费的 LibreOffice。安装后重新启动本程序再试。"
)

OFFICE_PDF_UNAVAILABLE = (
    "未检测到 WPS、Microsoft Office 或 LibreOffice，无法按原版式导出 PDF。" + OFFICE_INSTALL_GUIDE
)

OFFICE_IMAGE_UNAVAILABLE = (
    "该格式转图片需要先由 WPS、Microsoft Office 或 LibreOffice 完成排版，"
    "当前未检测到可用套件。" + OFFICE_INSTALL_GUIDE + " 也可先改用不依赖 Office 的转换方向。"
)

OFFICE_MERGE_UNAVAILABLE = (
    "混合合并中的 Office 文件需要由 WPS、Microsoft Office 或 LibreOffice "
    "先按原版式转为 PDF，当前未检测到可用套件。" + OFFICE_INSTALL_GUIDE
)

WORD_REAL_MERGE_UNAVAILABLE = (
    "旧版 .doc/.rtf 或复杂 Word 真合并需要 WPS / Microsoft Office 先完成格式转换，"
    "当前未检测到可用套件。" + OFFICE_INSTALL_GUIDE
)

PPT_REAL_MERGE_UNAVAILABLE = (
    "PPT 真合并需要本机安装 Microsoft PowerPoint 或 WPS 演示。" + OFFICE_INSTALL_GUIDE
)
