"""补齐 PDF 以外的格式语料：公开文件下载 + 合成样本生成。

覆盖主链路里 PDF 之外的全部源格式（doc/docx/xls/xlsx/ppt/pptx/odt/rtf/html/txt/md/
csv/json/xml/epub/eml/cbz/png/jpg/bmp/tiff/webp/gif/jp2/heic）。两类来源：

- **公开下载**（清单 `PUBLIC`）：政府网站公开附件（预算/决算/许可证式样，不含任何
  个人名单或隐私材料）+ Apache POI / Project Gutenberg 的公开测试文件；
- **合成生成**（`GENERATORS`）：本机用 Pillow/openpyxl/python-docx/python-pptx
  现场生成，内容固定可复现，补齐公式、表格、多图等真实样本里较少见的结构。

产物全部落在 `tests/测试文件/`（已 gitignore，不入库），并写
`format_corpus.local.json` 记录来源、sha256 与大小。

    py -3.12 -m tools.fetch_format_corpus
    py -3.12 -m tools.fetch_format_corpus --dest "tests/测试文件" --only md,png
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import urllib.request
import zipfile
from collections.abc import Callable
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from pathlib import Path

DEFAULT_DEST = Path("tests/测试文件")
MANIFEST_NAME = "format_corpus.local.json"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) convert-tool-format-corpus/1.0"

# (文件名, 格式, 类别, 来源, 页面, 直链)
PUBLIC: list[tuple[str, str, str, str, str, str]] = [
    (
        "格式-公开-南溪区预算公开说明.doc",
        "doc",
        "gov_budget",
        "宜宾市南溪区人民政府",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "t20261201_2288726.html",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "P020261201427840249798.doc",
    ),
    (
        "格式-公开-南溪区部门预算公开报表.xlsx",
        "xlsx",
        "gov_budget",
        "宜宾市南溪区人民政府",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "t20261201_2288726.html",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "P020261201427840373453.xlsx",
    ),
    (
        "格式-公开-南溪区预算绩效目标表.xlsx",
        "xlsx",
        "gov_budget",
        "宜宾市南溪区人民政府",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "t20261201_2288726.html",
        "http://www.scnx.gov.cn/zwgk/zdxxgk/czyjs/qjbmyjsgk/xzsphfgjjfzj/202612/"
        "P020261201427840486264.xlsx",
    ),
    (
        "格式-公开-翠屏区文化馆决算公开说明.docx",
        "docx",
        "gov_budget",
        "宜宾市翠屏区人民政府",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "t20261130_2288293.html",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "P020261130365857816884.docx",
    ),
    (
        "格式-公开-翠屏区文化馆决算公开报表.xls",
        "xls",
        "gov_budget",
        "宜宾市翠屏区人民政府",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "t20261130_2288293.html",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "P020261130365857933252.xls",
    ),
    (
        "格式-公开-翠屏区项目绩效自评表.xlsx",
        "xlsx",
        "gov_budget",
        "宜宾市翠屏区人民政府",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "t20261130_2288293.html",
        "https://www.cuiping.gov.cn/zwgk/zdlyxxgk/czyjs/qjbmczyjs/qwhgdj_3998/202611/"
        "P020261130365858051069.xlsx",
    ),
    (
        "格式-公开-龙山区总决算报告.docx",
        "docx",
        "gov_budget",
        "辽源市龙山区人民政府",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/t20261127_769590.html",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/W020261127347301800276.docx",
    ),
    (
        "格式-公开-龙山区公共预算支出决算表.xls",
        "xls",
        "gov_budget",
        "辽源市龙山区人民政府",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/t20261127_769590.html",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/W020261127347301811455.xls",
    ),
    (
        "格式-公开-龙山区三公经费表.xls",
        "xls",
        "gov_budget",
        "辽源市龙山区人民政府",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/t20261127_769590.html",
        "http://jllyls.gov.cn/xxgk/zdlyxxgk/czxx/czjs/202611/W020261127347301860324.xls",
    ),
    (
        "格式-公开-网约车经营许可证式样.docx",
        "docx",
        "gov_notice",
        "交通运输部",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/t20200623_3315318.html",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/P020200623726077289050.docx",
    ),
    (
        "格式-公开-网约车运输证式样.docx",
        "docx",
        "gov_notice",
        "交通运输部",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/t20200623_3315318.html",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/P020200623726077324015.docx",
    ),
    (
        "格式-公开-网约车驾驶员证式样.docx",
        "docx",
        "gov_notice",
        "交通运输部",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/t20200623_3315318.html",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/P020200623726077357898.docx",
    ),
    (
        "格式-公开-中直采购技术规格要求.docx",
        "docx",
        "gov_procurement",
        "中共中央直属机关采购中心",
        "https://www.zzcg.gov.cn/jggg/18121.jhtml?channelid=590",
        "https://www.zzcg.gov.cn/u/cms/www/202611/251458387w6g.docx",
    ),
    (
        "格式-公开-莆田仲裁公告附件.docx",
        "docx",
        "gov_notice",
        "莆田市城厢区人民政府",
        "https://www.chengxiang.gov.cn/zwgk/gsgg/202611/t20261124_2245938.htm",
        "https://www.chengxiang.gov.cn/zwgk/gsgg/202611/P020261124389737142113.docx",
    ),
    (
        "格式-公开-仙游县三公经费统计表.xls",
        "xls",
        "gov_budget",
        "莆田市仙游县人民政府",
        "http://www.xianyou.gov.cn/xyxswj/xxgk/zjjg/202612/t20261207_2247944.htm",
        "http://www.xianyou.gov.cn/xyxswj/xxgk/zjjg/202612/P020261207378960544838.xls",
    ),
    (
        "格式-公开-交通部网约车通知.html",
        "html",
        "gov_notice",
        "交通运输部",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/t20200623_3315318.html",
        "https://xxgk.mot.gov.cn/2020/jigou/ysfws/202006/t20200623_3315318.html",
    ),
    (
        "格式-公开-POI示例文档.doc",
        "doc",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/document",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/document/SampleDoc.doc",
    ),
    (
        "格式-公开-POI示例文档.docx",
        "docx",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/document",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/document/SampleDoc.docx",
    ),
    (
        "格式-公开-POI页眉页脚.docx",
        "docx",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/document",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/document/Headers.docx",
    ),
    (
        "格式-公开-POI复杂页眉页脚.doc",
        "doc",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/document",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/document/"
        "HeaderFooterUnicode.doc",
    ),
    (
        "格式-公开-POI作者表格.doc",
        "doc",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/document",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/document/"
        "MarkAuthorsTable.doc",
    ),
    (
        "格式-公开-POI中文演示.ppt",
        "ppt",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/slideshow",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/slideshow/54880_chinese.ppt",
    ),
    (
        "格式-公开-POI页脚演示.pptx",
        "pptx",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/slideshow",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/slideshow/45541_Footer.pptx",
    ),
    (
        "格式-公开-POI裁剪位图演示.pptx",
        "pptx",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/slideshow",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/slideshow/"
        "54542_cropped_bitmap.pptx",
    ),
    (
        "格式-公开-POI图表工作表.xls",
        "xls",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/spreadsheet",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/spreadsheet/12843-1.xls",
    ),
    (
        "格式-公开-POI公式表.xls",
        "xls",
        "oss_sample",
        "Apache POI test-data",
        "https://github.com/apache/poi/tree/trunk/test-data/spreadsheet",
        "https://raw.githubusercontent.com/apache/poi/trunk/test-data/spreadsheet/15556.xls",
    ),
    (
        "格式-公开-爱丽丝梦游仙境.epub",
        "epub",
        "gutenberg",
        "Project Gutenberg #1342",
        "https://www.gutenberg.org/ebooks/1342",
        "https://www.gutenberg.org/cache/epub/1342/pg1342.epub",
    ),
    (
        "格式-公开-爱丽丝梦游仙境.txt",
        "txt",
        "gutenberg",
        "Project Gutenberg #1342",
        "https://www.gutenberg.org/ebooks/1342",
        "https://www.gutenberg.org/files/1342/1342-0.txt",
    ),
]

TITLE = "文档格式转换测试样张"
PARA_1 = (
    "本文件用于验证离线文档格式转换工具在不同输入格式下的内容保真度。"
    "转换结果应当保留标题层级、正文段落、表格结构、列表编号与关键数字。"
)
PARA_2 = (
    "测试要点：第一，中文标点与英文混排不乱码；第二，表格单元格不丢行不掉列；"
    "第三，图片与图注保持对应；第四，公式与符号按原样输出。"
)
TABLE_HEAD = ("序号", "项目", "负责人", "进度", "备注")
TABLE_ROWS = [
    ("1", "格式矩阵评测", "张工", "已完成", "覆盖 96 条转换能力"),
    ("2", "保真基线回归", "李工", "进行中", "字符召回率统计"),
    ("3", "性能压测", "王工", "待开始", "100 页与 911 页样本"),
    ("4", "界面走查", "赵工", "已完成", "浅色主题与紧凑布局"),
]
MARKDOWN = f"""# {TITLE}

{TITLE}用于验证 Markdown 转换到 DOCX、PDF、HTML、TXT、JSON 与 LaTeX 的正确性。

## 一、转换要求

1. 保留标题层级与有序列表。
2. 保留**加粗**、*斜体*与`行内代码`。
3. 表格转成真正的表格结构。

- 支持中文标点与 English 混排
- 支持行间公式与行内公式 $E = mc^2$

## 二、数据表

| 序号 | 项目 | 负责人 | 进度 | 备注 |
| --- | --- | --- | --- | --- |
| 1 | 格式矩阵评测 | 张工 | 已完成 | 覆盖 96 条转换能力 |
| 2 | 保真基线回归 | 李工 | 进行中 | 字符召回率统计 |
| 3 | 性能压测 | 王工 | 待开始 | 100 页与 911 页样本 |
| 4 | 界面走查 | 赵工 | 已完成 | 浅色主题与紧凑布局 |

## 三、公式

行内公式 $a^2 + b^2 = c^2$ 与行间公式：

$$
\\int_0^1 x^2 \\,\\mathrm{{d}}x = \\frac{{1}}{{3}}
$$

## 四、代码块

```python
def recall(pred: str, truth: str) -> float:
    return 1.0 - edit_distance(pred, truth) / max(len(truth), 1)
```

> 精度优先，效率可以适当降低。
"""

CSV_ROWS = [
    "序号,项目名称,负责人,预算金额（万元）,进度,备注",
    "1,格式矩阵评测,张工,12.50,已完成,覆盖 96 条转换能力",
    '2,保真基线回归,李工,8.00,进行中,"含逗号, 引号""与换行"',
    "3,性能压测,王工,6.30,待开始,100 页与 911 页样本",
    "4,界面走查,赵工,3.20,已完成,浅色主题与紧凑布局",
    "5,OCR 精度,陈工,15.00,进行中,扫描件与表格识别",
    "6,电子发票,周工,4.80,已完成,7 份真实发票样本",
    "7,病历模板,吴工,9.10,进行中,77 页 50.7 MB",
]
JSON_DOC = {
    "service": "convert_tool",
    "version": "1.0.0",
    "offline": True,
    "capabilities": [
        {"source": "pdf", "targets": ["docx", "html", "xml", "rtf", "jpg", "jp2"]},
        {"source": "docx", "targets": ["pdf", "png", "jpg", "md", "txt", "html"]},
        {"source": "xlsx", "targets": ["pdf", "png", "jpg", "csv", "json", "html", "xml"]},
        {"source": "md", "targets": ["docx", "pdf", "html", "txt", "json", "latex"]},
    ],
    "limits": {"max_upload_mb": 200, "max_pages_text": 250},
    "metrics": {"char_recall": 0.9995, "cell_cer": 0.0049, "layout_score": 0.9526},
    "notes": ["精度优先", "允许降级并明确提示", "不联网也可用"],
}
XML_DOC = """<?xml version="1.0" encoding="UTF-8"?>
<library name="示例图书馆">
  <book id="B001" category="文档处理">
    <title>离线文档格式转换实践</title>
    <author>张工</author>
    <price currency="CNY">59.00</price>
    <summary>覆盖 PDF、Word、Excel、PPT、图片与 Markdown 的相互转换。</summary>
  </book>
  <book id="B002" category="人工智能">
    <title>大模型精度评测方法</title>
    <author>李工</author>
    <price currency="CNY">79.50</price>
    <summary>字符召回、结构一致率与单元格 CER 的统计口径。</summary>
  </book>
  <book id="B003" category="办公自动化">
    <title>表格重建与版式分析</title>
    <author>王工</author>
    <price currency="CNY">66.00</price>
    <summary>有框线与无框线表格的检测、合并与单元格对齐。</summary>
  </book>
</library>
"""
TXT_DOC = "\n".join(
    [
        "关于2026年度文档格式转换工具测试工作的通知",
        "",
        "各部门：",
        f"    {PARA_1}",
        f"    {PARA_2}",
        "",
        "一、测试范围",
        "    1. PDF 转 Word、HTML、XML、RTF、JPEG、JPEG2000；",
        "    2. Word 转图片、PDF、Markdown；",
        "    3. Excel 转 XML、HTML、图片；",
        "    4. 图片 JPEG、PNG、JPG 相互转换与多图拼合；",
        "    5. Markdown 转 JSON、LaTeX。",
        "",
        "二、时间安排",
        "    2026年12月16日至2026年12月31日。",
        "",
        "三、工作要求",
        "    （一）精度优先，效率可以适当降低；",
        "    （二）发现转换异常及时记录样本名称与页号；",
        "    （三）所有测试样本仅用于本地验证，不得上传。",
        "",
        "                              文档转换项目组",
        "                              2026年12月16日",
    ]
)
HTML_DOC = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{TITLE}</title>
  <style>
    body {{ font-family: "Microsoft YaHei", sans-serif; margin: 32px; }}
    table {{ border-collapse: collapse; }}
    th, td {{ border: 1px solid #888; padding: 6px 12px; }}
    th {{ background: #eef2f7; }}
  </style>
</head>
<body>
  <h1>{TITLE}</h1>
  <p>{PARA_1}</p>
  <p>{PARA_2}</p>
  <h2>一、转换要求</h2>
  <ol>
    <li>保留标题层级与有序列表。</li>
    <li>保留 <strong>加粗</strong>、<em>斜体</em>与<code>行内代码</code>。</li>
    <li>表格转成真正的表格结构。</li>
  </ol>
  <h2>二、数据表</h2>
  <table>
    <thead><tr>{"".join(f"<th>{c}</th>" for c in TABLE_HEAD)}</tr></thead>
    <tbody>
{"".join("      <tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>\\n" for row in TABLE_ROWS)}    </tbody>
  </table>
  <h2>三、说明</h2>
  <blockquote>精度优先，效率可以适当降低。</blockquote>
</body>
</html>
"""


def _rtf_escape(text: str) -> str:
    out: list[str] = []
    for char in text:
        if char in "\\{}":
            out.append("\\" + char)
        elif ord(char) > 127:
            code = ord(char)
            out.append(f"\\u{code if code < 32768 else code - 65536}?")
        else:
            out.append(char)
    return "".join(out)


def _rtf_document() -> bytes:
    rows = "".join(
        "\\trowd\\cellx2600\\cellx4600\\cellx6600\\cellx8600\\cellx10600\\pard\\intbl "
        + "\\cell ".join(_rtf_escape(c) for c in row)
        + "\\cell\\row\n"
        for row in (TABLE_HEAD, *TABLE_ROWS)
    )
    body = (
        "{\\rtf1\\ansi\\ansicpg936\\deff0{\\fonttbl{\\f0\\fnil\\fcharset134 SimSun;}}"
        "\\pard\\qc\\b\\fs36 " + _rtf_escape(TITLE) + "\\b0\\fs22\\par\n"
        "\\pard\\qj\\fs22 " + _rtf_escape(PARA_1) + "\\par\n"
        "\\pard\\qj\\fs22 " + _rtf_escape(PARA_2) + "\\par\n"
        "\\pard\\b\\fs26 "
        + _rtf_escape("一、数据表")
        + "\\b0\\fs22\\par\n"
        + rows
        + "\\pard "
        + _rtf_escape("精度优先，效率可以适当降低。")
        + "\\par}"
    )
    return body.encode("ascii")


def _odt_document() -> bytes:
    rows = "".join(
        "<table:table-row>"
        + "".join(f"<table:table-cell><text:p>{c}</text:p></table:table-cell>" for c in row)
        + "</table:table-row>\n"
        for row in (TABLE_HEAD, *TABLE_ROWS)
    )
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
        ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
        ' office:version="1.2">\n'
        " <office:automatic-styles/>\n"
        " <office:body><office:text>\n"
        f'  <text:h text:outline-level="1">{TITLE}</text:h>\n'
        f"  <text:p>{PARA_1}</text:p>\n"
        f"  <text:p>{PARA_2}</text:p>\n"
        f'  <text:h text:outline-level="2">一、数据表</text:h>\n'
        '  <table:table table:name="数据表">\n'
        '   <table:table-column table:number-columns-repeated="5"/>\n'
        f"   {rows}"
        "  </table:table>\n"
        "  <text:p>精度优先，效率可以适当降低。</text:p>\n"
        " </office:text></office:body>\n"
        "</office:document-content>\n"
    )
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"'
        ' manifest:version="1.2">\n'
        ' <manifest:file-entry manifest:full-path="/"'
        ' manifest:media-type="application/vnd.oasis.opendocument.text"/>\n'
        ' <manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>\n'
        "</manifest:manifest>\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "mimetype", "application/vnd.oasis.opendocument.text", compress_type=zipfile.ZIP_STORED
        )
        archive.writestr("content.xml", content)
        archive.writestr("META-INF/manifest.xml", manifest)
    return buffer.getvalue()


def _eml_document() -> bytes:
    message = EmailMessage()
    message["Subject"] = "关于召开2026年度文档转换测试总结会的通知"
    message["From"] = "项目组 <project@example.com>"
    message["To"] = "全体成员 <team@example.com>"
    message["Date"] = "Wed, 16 Dec 2026 09:00:00 +0800"
    message.set_content(
        f"{PARA_1}\n\n{PARA_2}\n\n会议时间：2026年12月18日 14:00\n会议地点：三楼会议室\n"
    )
    message.add_alternative(
        f"<html><body><h1>会议通知</h1><p>{PARA_1}</p><p>{PARA_2}</p></body></html>",
        subtype="html",
    )
    message.add_attachment(
        "\n".join(CSV_ROWS).encode("utf-8"),
        maintype="text",
        subtype="csv",
        filename="测试排期表.csv",
    )
    return message.as_bytes(policy=SMTP_POLICY)


def _epub_document() -> bytes:
    chapters = [
        ("第一章 格式转换概览", f"<h1>第一章 格式转换概览</h1><p>{PARA_1}</p>"),
        (
            "第二章 表格与图片",
            f"<h1>第二章 表格与图片</h1><p>{PARA_2}</p>"
            + "<table><tr>"
            + "".join(f"<th>{c}</th>" for c in TABLE_HEAD)
            + "</tr>"
            + "".join(
                "<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in TABLE_ROWS
            )
            + "</table>",
        ),
        ("第三章 精度优先", "<h1>第三章 精度优先</h1><p>精度优先，效率可以适当降低。</p>"),
    ]

    def xhtml(title: str, body: str) -> str:
        return (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN">'
            f"<head><title>{title}</title></head><body>{body}</body></html>"
        )

    items = "\n".join(
        f'    <item id="c{index}" href="chapter{index}.xhtml" media-type="application/xhtml+xml"/>'
        for index in range(1, len(chapters) + 1)
    )
    spine = "\n".join(f'    <itemref idref="c{index}"/>' for index in range(1, len(chapters) + 1))
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        '    <dc:identifier id="uid">urn:uuid:6f0b9a1e-2f3c-4b1a-9c1d-112233445566</dc:identifier>\n'
        "    <dc:title>文档格式转换技术手册</dc:title>\n"
        "    <dc:creator>文档转换项目组</dc:creator>\n"
        "    <dc:language>zh-CN</dc:language>\n"
        '    <meta property="dcterms:modified">2026-12-16T00:00:00Z</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        f"{items}\n"
        "  </manifest>\n"
        "  <spine>\n"
        f"{spine}\n"
        "  </spine>\n"
        "</package>\n"
    )
    nav = xhtml(
        "目录",
        '<nav epub:type="toc" xmlns:epub="http://www.idpf.org/2007/ops"><ol>'
        + "".join(
            f'<li><a href="chapter{index}.xhtml">{title}</a></li>'
            for index, (title, _) in enumerate(chapters, start=1)
        )
        + "</ol></nav>",
    )
    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf"'
        ' media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OEBPS/content.opf", opf)
        archive.writestr("OEBPS/nav.xhtml", nav)
        for index, (title, body) in enumerate(chapters, start=1):
            archive.writestr(f"OEBPS/chapter{index}.xhtml", xhtml(title, body))
    return buffer.getvalue()


def _test_card(seed: int = 0) -> object:
    from PIL import Image, ImageDraw, ImageFont

    width, height = 1240, 1754
    image = Image.new("RGB", (width, height), (248, 250, 252))
    draw = ImageDraw.Draw(image)
    palette = [(30, 64, 175), (14, 116, 144), (21, 128, 61), (180, 83, 9), (190, 24, 93)]
    for index, colour in enumerate(palette):
        top = 620 + index * 110
        draw.rectangle([80, top, 80 + 180 + index * 140, top + 80], fill=colour)
    for step in range(0, width, 40):
        shade = 235 - (step * 60 // width)
        draw.line([(step, 1200), (step + 40, 1200)], fill=(shade, shade, shade + 10), width=60)
    draw.ellipse([760, 1180, 1080, 1500], fill=(37, 99, 235), outline=(15, 23, 42), width=8)
    draw.polygon([(140, 1600), (420, 1320), (700, 1600)], fill=(251, 191, 36))
    font = None
    for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(candidate).is_file():
            try:
                font = ImageFont.truetype(candidate, 84)
                small = ImageFont.truetype(candidate, 48)
                break
            except OSError:
                font = None
    if font is None:
        font = ImageFont.load_default()
        small = font
    draw.text((80, 120), TITLE, fill=(15, 23, 42), font=font)
    draw.text((80, 260), f"第 {seed + 1} 页 · 格式转换测试图", fill=(71, 85, 105), font=small)
    draw.text((80, 360), "分辨率 1240×1754 · 主题色块 · 几何图形", fill=(71, 85, 105), font=small)
    return image


IMAGE_FORMATS: list[tuple[str, str, str]] = [
    ("格式-合成-样张.png", "png", "PNG"),
    ("格式-合成-样张.jpg", "jpg", "JPEG"),
    ("格式-合成-样张.bmp", "bmp", "BMP"),
    ("格式-合成-样张.tiff", "tiff", "TIFF"),
    ("格式-合成-样张.webp", "webp", "WEBP"),
    ("格式-合成-样张.gif", "gif", "GIF"),
    ("格式-合成-样张.jp2", "jp2", "JPEG2000"),
]


def _image_bytes(fmt: str) -> bytes:
    buffer = io.BytesIO()
    if fmt == "heic":
        import pillow_heif

        pillow_heif.register_heif_opener()
        _test_card().save(buffer, format="HEIF", quality=80)
    else:
        _test_card().save(buffer, format=fmt)
    return buffer.getvalue()


def _table_shot() -> object:
    """表格截图：清晰的网格 + 中文单元格，供「图片表格 → Excel」能力测评。"""
    from PIL import Image, ImageDraw, ImageFont

    rows = [("序号", "项目", "负责人", "进度", "备注"), *TABLE_ROWS]
    col_widths = [140, 420, 200, 200, 520]
    width = sum(col_widths) + 80
    row_height = 96
    height = row_height * len(rows) + 60
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    font = None
    for candidate in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
        if Path(candidate).is_file():
            try:
                font = ImageFont.truetype(candidate, 44)
                break
            except OSError:
                font = None
    if font is None:
        font = ImageFont.load_default()
    left, top = 40, 30
    for row_index, row in enumerate(rows):
        y = top + row_index * row_height
        x = left
        for column_index, text in enumerate(row):
            right = x + col_widths[column_index]
            fill = (226, 232, 240) if row_index == 0 else (255, 255, 255)
            draw.rectangle([x, y, right, y + row_height], fill=fill, outline=(51, 65, 85), width=3)
            draw.text((x + 18, y + 22), text, fill=(15, 23, 42), font=font)
            x = right
    return image


def _table_shot_bytes(codec: str) -> bytes:
    buffer = io.BytesIO()
    if codec == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener()
        _table_shot().save(buffer, format="HEIF", quality=88)
    else:
        _table_shot().save(buffer, format=codec)
    return buffer.getvalue()


def _cbz_document() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index in range(3):
            png = io.BytesIO()
            _test_card(index).save(png, format="PNG")
            archive.writestr(f"page_{index + 1:02d}.png", png.getvalue())
    return buffer.getvalue()


def _docx_document() -> bytes:
    from docx import Document
    from docx.shared import Inches

    document = Document()
    document.add_heading(TITLE, level=1)
    document.add_paragraph(PARA_1)
    document.add_paragraph(PARA_2)
    document.add_heading("一、数据表", level=2)
    table = document.add_table(rows=1, cols=len(TABLE_HEAD))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, TABLE_HEAD, strict=True):
        cell.text = text
    for row in TABLE_ROWS:
        cells = table.add_row().cells
        for cell, text in zip(cells, row, strict=True):
            cell.text = text
    document.add_heading("二、样张", level=2)
    image = io.BytesIO()
    _test_card().resize((620, 877)).save(image, format="PNG")
    image.seek(0)
    document.add_picture(image, width=Inches(3.2))
    document.add_paragraph("图 1 测试样张（由合成脚本生成）")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _xlsx_document() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "预算明细"
    sheet.append(list(TABLE_HEAD))
    for row in TABLE_ROWS:
        sheet.append(list(row))
    sheet["G1"] = "合计"
    sheet["G2"] = "=SUM(C2:C5)"
    sheet.merge_cells("A7:E7")
    sheet["A7"] = "备注：本表为格式转换测试数据，所有数字均为示例。"
    sheet.column_dimensions["B"].width = 22
    second = workbook.create_sheet("说明")
    second.append(["项目", "口径"])
    second.append(["字符召回", "字符级 LCS 覆盖率"])
    second.append(["单元格 CER", "编辑距离 / 真值长度"])
    second.append(["版式分", "行位置匹配得分"])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def _pptx_document() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches, Pt

    presentation = Presentation()
    cover = presentation.slides.add_slide(presentation.slide_layouts[0])
    cover.shapes.title.text = TITLE
    cover.placeholders[1].text = "文档转换项目组 · 2026年12月"

    bullets = presentation.slides.add_slide(presentation.slide_layouts[1])
    bullets.shapes.title.text = "一、转换范围"
    frame = bullets.placeholders[1].text_frame
    frame.text = "PDF → Word / HTML / XML / RTF / JPEG / JPEG2000"
    for item in (
        "Word → 图片 / PDF / Markdown",
        "Excel → XML / HTML / 图片",
        "Markdown → JSON / LaTeX",
    ):
        paragraph = frame.add_paragraph()
        paragraph.text = item
        paragraph.font.size = Pt(20)

    table_slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    table_slide.shapes.title.text = "二、数据表"
    shape = table_slide.shapes.add_table(
        5, len(TABLE_HEAD), Inches(0.6), Inches(1.8), Inches(8.8), Inches(3.2)
    )
    for col, text in enumerate(TABLE_HEAD):
        shape.table.cell(0, col).text = text
    for row_index, row in enumerate(TABLE_ROWS, start=1):
        for col, text in enumerate(row):
            shape.table.cell(row_index, col).text = text

    picture_slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    picture_slide.shapes.title.text = "三、样张"
    image = io.BytesIO()
    _test_card().resize((620, 877)).save(image, format="PNG")
    image.seek(0)
    picture_slide.shapes.add_picture(image, Inches(3.0), Inches(1.8), height=Inches(4.2))
    out = io.BytesIO()
    presentation.save(out)
    return out.getvalue()


GENERATORS: list[tuple[str, str, str, str, Callable[[], bytes]]] = [
    ("格式-合成-技术方案.md", "md", "synthetic", "文字", lambda: MARKDOWN.encode("utf-8")),
    (
        "格式-合成-数据表.csv",
        "csv",
        "synthetic",
        "表格",
        lambda: ("\n".join(CSV_ROWS) + "\n").encode("utf-8"),
    ),
    (
        "格式-合成-配置.json",
        "json",
        "synthetic",
        "数据",
        lambda: json.dumps(JSON_DOC, ensure_ascii=False, indent=2).encode("utf-8"),
    ),
    ("格式-合成-图书目录.xml", "xml", "synthetic", "数据", lambda: XML_DOC.encode("utf-8")),
    ("格式-合成-放假通知.txt", "txt", "synthetic", "文字", lambda: TXT_DOC.encode("utf-8")),
    ("格式-合成-公告页.html", "html", "synthetic", "网页", lambda: HTML_DOC.encode("utf-8")),
    ("格式-合成-工作汇报.rtf", "rtf", "synthetic", "文字", _rtf_document),
    ("格式-合成-说明文档.odt", "odt", "synthetic", "文字", _odt_document),
    ("格式-合成-会议通知.eml", "eml", "synthetic", "邮件", _eml_document),
    ("格式-合成-技术手册.epub", "epub", "synthetic", "电子书", _epub_document),
    ("格式-合成-漫画样张.cbz", "cbz", "synthetic", "漫画", _cbz_document),
    ("格式-合成-图文表格.docx", "docx", "synthetic", "文字", _docx_document),
    ("格式-合成-多表工作簿.xlsx", "xlsx", "synthetic", "表格", _xlsx_document),
    ("格式-合成-演示文稿.pptx", "pptx", "synthetic", "演示", _pptx_document),
    *[
        (name, fmt, "synthetic", "图片", lambda codec=codec: _image_bytes(codec))
        for name, fmt, codec in IMAGE_FORMATS
    ],
    ("格式-合成-样张.heic", "heic", "synthetic", "图片", lambda: _image_bytes("heic")),
    *[
        (
            f"格式-合成-表格截图.{ext}",
            ext,
            "synthetic",
            "表格截图",
            lambda codec=codec: _table_shot_bytes(codec),
        )
        for ext, codec in (
            ("png", "PNG"),
            ("jpg", "JPEG"),
            ("bmp", "BMP"),
            ("tiff", "TIFF"),
            ("webp", "WEBP"),
            ("heic", "HEIF"),
        )
    ],
]


def _download(url: str, timeout: int = 90) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 清单内受控 URL
        return response.read()


def fetch(dest: Path, *, force: bool = False, only: set[str] | None = None) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for name, fmt, category, source, page, url in PUBLIC:
        if only and fmt not in only:
            continue
        target = dest / name
        row = {
            "name": name,
            "format": fmt,
            "category": category,
            "source": source,
            "page": page,
            "url": url,
        }
        if target.is_file() and target.stat().st_size > 0 and not force:
            row["status"] = "exists"
        else:
            try:
                target.write_bytes(_download(url))
                row["status"] = "downloaded"
            except Exception as error:  # noqa: BLE001 - 单条失败不影响整批
                row["status"] = "failed"
                row["error"] = f"{type(error).__name__}: {error}"
                results.append(row)
                continue
        results.append(_stat_row(target, row))

    for name, fmt, category, source, builder in GENERATORS:
        if only and fmt not in only:
            continue
        target = dest / name
        row = {"name": name, "format": fmt, "category": category, "source": source, "url": ""}
        if target.is_file() and target.stat().st_size > 0 and not force:
            row["status"] = "exists"
        else:
            try:
                target.write_bytes(builder())
                row["status"] = "generated"
            except Exception as error:  # noqa: BLE001
                row["status"] = "failed"
                row["error"] = f"{type(error).__name__}: {error}"
                results.append(row)
                continue
        results.append(_stat_row(target, row))

    summary = {
        "dest": str(dest),
        "count": len(results),
        "ok": sum(1 for row in results if row.get("status") != "failed"),
        "failed": [row["name"] for row in results if row.get("status") == "failed"],
        "by_format": _count_by_format(results),
        "documents": results,
    }
    (dest / MANIFEST_NAME).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def _stat_row(target: Path, row: dict) -> dict:
    payload = target.read_bytes()
    row["sha256"] = hashlib.sha256(payload).hexdigest()
    row["bytes"] = len(payload)
    return row


def _count_by_format(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        if row.get("status") != "failed":
            counts[row["format"]] = counts.get(row["format"], 0) + 1
    return dict(sorted(counts.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--force", action="store_true", help="已存在的文件重新下载/生成")
    parser.add_argument("--only", default="", help="只处理这些格式，逗号分隔，如 md,png")
    args = parser.parse_args()
    only = {item.strip().lower() for item in args.only.split(",") if item.strip()} or None

    summary = fetch(args.dest, force=args.force, only=only)
    for row in summary["documents"]:
        state = row.get("status")
        detail = f"{row.get('bytes', '-')}B" if state != "failed" else row.get("error", "")
        print(f"{row['name']:<44} {state:<11} {detail}")
    print(f"\n共 {summary['count']} 份，成功 {summary['ok']} 份，失败 {len(summary['failed'])} 份")
    print(f"按格式：{summary['by_format']}")
    print(f"清单：{args.dest / MANIFEST_NAME}")
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
