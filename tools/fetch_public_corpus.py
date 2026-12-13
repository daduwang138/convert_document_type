"""下载可公开分发的中文 PDF 语料，产出与 `eval_fidelity_baseline` 兼容的样本目录。

清单在 `tools/public_corpus.json`：只收政府/事业单位公开发布的报告、白皮书与
arXiv 开放获取论文；不收真实发票、个人材料、需登录或付费的内容。下载结果与
清单一起写入 `manifest.local.json`（含 sha256、页数、文本层字数），便于复核。

    py -3.12 -m tools.fetch_public_corpus
    py -3.12 -m tools.fetch_public_corpus --dest "tests/测试文件" --prefix "公开-"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

DEFAULT_MANIFEST = Path("tools/public_corpus.json")
DEFAULT_DEST = Path("tests/公开样本")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) convert-tool-corpus/1.0"
ARXIV_API = "http://export.arxiv.org/api/query"


def _request(url: str, timeout: int = 60) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 清单内受控 URL
            return response.read()
    except urllib.error.URLError as error:
        # 少数政务站点仍用 TLS1.0/弱套件，默认安全等级握不上手，降一级重试一次。
        if "SSL" not in str(error.reason):
            raise
        context = ssl.create_default_context()
        context.set_ciphers("DEFAULT@SECLEVEL=1")
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:  # noqa: S310
            return response.read()


def _arxiv_pdf(category: str, index: int = 1) -> tuple[str, bytes]:
    """按类目取最新论文中的第 index 篇 PDF，返回 (标题, 字节)。"""
    query = (
        f"{ARXIV_API}?search_query=cat:{urllib.parse.quote(category)}"
        f"&sortBy=submittedDate&sortOrder=descending&max_results={index}"
    )
    feed = ET.fromstring(_request(query, timeout=30))  # noqa: S314 - arXiv 返回可信 XML
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    entries = feed.findall("atom:entry", namespace)
    if len(entries) < index:
        raise RuntimeError(f"arXiv 没有返回 {category} 的第 {index} 篇结果")
    entry = entries[index - 1]
    title = " ".join((entry.findtext("atom:title", "", namespace) or "").split())
    pdf_url = ""
    for link in entry.findall("atom:link", namespace):
        if link.get("title") == "pdf":
            pdf_url = link.get("href", "")
    if not pdf_url:
        raise RuntimeError(f"arXiv 条目缺少 PDF 链接：{title}")
    return title, _request(pdf_url, timeout=120)


def _pdf_stats(path: Path) -> dict:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        text = "\n".join(page.get_text("text") for page in document)
        return {"pages": document.page_count, "text_chars": len(text.strip())}
    finally:
        document.close()


def fetch(dest: Path, manifest_path: Path, force: bool = False, prefix: str = "") -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dest.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    arxiv_cursor = 0
    for item in manifest["documents"]:
        name = item["name"]
        target = dest / f"{prefix}{name}"
        row = {
            "name": f"{prefix}{name}",
            "category": item["category"],
            "source": item["source"],
            "url": item["url"],
        }
        if target.is_file() and not force:
            row["status"] = "exists"
        else:
            try:
                if item["url"].startswith("arxiv:"):
                    # arXiv 同一类目反复查会拿到同一篇，改用最近结果里的第 N 篇
                    arxiv_cursor += 1
                    title, payload = _arxiv_pdf(item["url"].split(":", 1)[1], index=arxiv_cursor)
                    row["title"] = title
                else:
                    payload = _request(item["url"])
                target.write_bytes(payload)
                row["status"] = "downloaded"
            except Exception as error:  # noqa: BLE001 - 单条失败不影响整批
                row["status"] = "failed"
                row["error"] = f"{type(error).__name__}: {error}"
                results.append(row)
                continue
        payload_bytes = target.read_bytes()
        row["sha256"] = hashlib.sha256(payload_bytes).hexdigest()
        row["mb"] = round(len(payload_bytes) / 1048576, 2)
        try:
            row.update(_pdf_stats(target))
            if row.get("text_chars", 0) > 50:
                row["kind"] = "text"
            else:
                row["kind"] = "scanned"
        except Exception as error:  # noqa: BLE001 - 非 PDF 或损坏
            row["status"] = "invalid"
            row["error"] = f"{type(error).__name__}: {error}"
        results.append(row)

    summary = {
        "dest": str(dest),
        "count": len(results),
        "ok": sum(1 for row in results if row.get("status") in {"downloaded", "exists"}),
        "failed": [
            row["name"] for row in results if row.get("status") not in {"downloaded", "exists"}
        ],
        "documents": results,
    }
    (dest / "manifest.local.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--force", action="store_true", help="已存在的文件重新下载")
    parser.add_argument(
        "--prefix", default="", help="文件名前缀，便于与本地私有样本区分（如 公开-）"
    )
    args = parser.parse_args()

    summary = fetch(args.dest, args.manifest, force=args.force, prefix=args.prefix)
    for row in summary["documents"]:
        state = row.get("status")
        detail = f"{row.get('pages', '-')}页 {row.get('text_chars', '-')}字 {row.get('mb', '-')}MB"
        print(f"{row['name']:<40} {state:<11} {detail}")
        if row.get("title"):
            print(f"    论文：{row['title']}")
        if row.get("error"):
            print(f"    错误：{row['error']}")
    print(f"\n共 {summary['count']} 份，成功 {summary['ok']} 份，失败 {len(summary['failed'])} 份")
    print(f"清单：{args.dest / 'manifest.local.json'}")
    return 0 if not summary["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
