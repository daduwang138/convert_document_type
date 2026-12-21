"""流式源行匹配：段落去空白文本与源行严格/近似比对、空格回插与逻辑分段。

从 ``flow_lines`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

from statistics import median
from typing import Any

from .flow_source import _source_space_flags

_ORPHAN_MAX_CHARS = 3


_MAX_ORPHAN_SKIPS = 4


def _walk_source_match(
    compact: str,
    all_lines: list[dict],
    page: int,
    index: int,
    position: int,
    skipped: int,
    consumed: list[int],
    failed: set[tuple[int, int, int]],
) -> bool:
    if position == len(compact):
        return True
    if index >= len(all_lines):
        return False
    line = all_lines[index]
    if line["page"] != page:
        return False
    state = (index, position, skipped)
    if state in failed:
        return False
    piece = line["compact"]
    if compact.startswith(piece, position):
        consumed.append(index)
        if _walk_source_match(
            compact, all_lines, page, index + 1, position + len(piece), skipped, consumed, failed
        ):
            return True
        consumed.pop()
    if len(piece) <= _ORPHAN_MAX_CHARS and skipped < _MAX_ORPHAN_SKIPS:
        if _walk_source_match(
            compact, all_lines, page, index + 1, position, skipped + 1, consumed, failed
        ):
            return True
    failed.add(state)
    return False


def _match_source_lines(
    compact: str, all_lines: list[dict], cursor: int
) -> tuple[list[dict], int] | None:
    """在源行序列中匹配一个段落，允许跳过极短的孤立公式碎片。

    pdf2docx 会丢掉分式分子/根号等极小片段（例如 ``1/2`` 只留下 ``2``），
    若仍要求源行拼接与段落文本逐字相等，整段会被跳过，前一段的垂直误差
    会累积到页面后续所有行（实测单页偏移 30–90pt）。这里只允许跳过
    长度 ≤3 的短源行、同一页内最多 4 行；正文行必须按顺序逐字消费。
    """
    count = len(all_lines)
    if cursor >= count:
        return None
    cursor_page = all_lines[cursor]["page"]
    # 只向前看一小段：参考文献里的重复 DOI/标题会把游标直接甩到文末，
    # 后续公式段与正文段全部失配，整篇分页跟着漂移。
    for start in range(cursor, min(count, cursor + 160)):
        if all_lines[start]["page"] - cursor_page > 2:
            break
        first = all_lines[start]["compact"]
        if not compact.startswith(first):
            continue
        page = all_lines[start]["page"]
        consumed: list[int] = []
        failed: set[tuple[int, int, int]] = set()
        if _walk_source_match(compact, all_lines, page, start, 0, 0, consumed, failed):
            return [all_lines[index] for index in consumed], consumed[-1] + 1
    return None


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return set()
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _approx_match_omml(
    compact: str, all_lines: list[dict], cursor: int
) -> tuple[list[dict], int] | None:
    """OMML 可见文本与源行常有符号映射差异，按 bigram 覆盖率就近匹配。"""
    if len(compact) < 4:
        return None
    wanted = _bigrams(compact)
    if not wanted:
        return None
    best: tuple[float, int, list[dict], int] | None = None
    if cursor >= len(all_lines):
        return None
    cursor_page = all_lines[cursor]["page"]
    limit = min(len(all_lines), cursor + 60)
    for start in range(cursor, limit):
        if all_lines[start]["page"] - cursor_page > 2:
            break
        page = all_lines[start]["page"]
        combined = ""
        lines: list[dict] = []
        for end in range(start, min(len(all_lines), start + 12)):
            line = all_lines[end]
            if line["page"] != page:
                break
            lines.append(line)
            combined += line["compact"]
            if len(combined) > len(compact) * 2.5 + 20:
                break
            if len(combined) < len(compact) * 0.45:
                continue
            got = _bigrams(combined)
            coverage = len(wanted & got) / len(wanted)
            if coverage < 0.55:
                continue
            ratio = len(combined) / max(1, len(compact))
            if ratio > 3.5:
                continue
            score = coverage - max(0.0, ratio - 1.35) * 0.15
            if best is None or score > best[0]:
                best = (score, end - start, list(lines), end + 1)
    if best is None:
        return None
    return best[2], best[3]


def _insert_source_spaces(runs: list[tuple[Any, str]], lines: list[dict]) -> list[tuple[Any, str]]:
    """按源行原始空白给段落补缺失空格（只增不减，保持 run 格式）。

    spaces pass 以「段落紧凑文本在主文本流中唯一命中」为门槛；一旦段落里
    少了分式分子之类的极小片段，唯一命中失败，整段英文空格都不会恢复。
    这里已经在源行层面完成匹配，按对应源行文字重建每个词前的空格即可。
    """
    flags: list[bool] = []
    for line in lines:
        flags.extend(_source_space_flags(line))
    if len(flags) != sum(1 for _, text in runs for char in text if not char.isspace()):
        return runs
    updated: list[tuple[Any, str]] = []
    cursor = 0
    last_space = True
    for element, text in runs:
        pieces: list[str] = []
        for char in text:
            if char.isspace():
                pieces.append(char)
                last_space = True
                continue
            if flags[cursor] and not last_space:
                pieces.append(" ")
            pieces.append(char)
            last_space = False
            cursor += 1
        updated.append((element, "".join(pieces)))
    return updated


def _group_lines(lines: list[dict]) -> list[list[dict]]:
    """把连续源行拆回逻辑段落：字号变化或基线间距突变处切分。"""
    if not lines:
        return []
    deltas = [
        lines[index + 1]["by"] - lines[index]["by"]
        for index in range(len(lines) - 1)
        if lines[index + 1]["by"] > lines[index]["by"]
    ]
    typical = median(deltas) if deltas else max(lines[0]["size"] * 1.4, 10.0)
    body_left = min(line["x"] for line in lines)
    groups: list[list[dict]] = [[lines[0]]]
    for previous, current in zip(lines, lines[1:], strict=False):
        gap = current["by"] - previous["by"]
        # 源 PDF 的多个独立段落被 pdf2docx 合成了一段（专利权利要求里每个
        # 子项都以 21.3pt 首行缩进起行、续行回左边界）。<w:br/> 只换行不会重置
        # Word 首行缩进，整组会全部回到左边界；这里在明显的缩进行起点重新切段，
        # 让每组各自按 first_x - min_x 还原首行缩进。
        indent_start = current["x"] - body_left > max(6.0, current["size"] * 0.5)
        # 居中多行标题/副标题：每行起点不同但水平中心对齐，必须各自成段才能
        # 分别复现各自的 x；若并成一个左对齐段，第二行会被拉回第一行起点。
        center_previous = (previous["x"] + float(previous["raw"]["bbox"][2])) / 2.0
        center_current = (current["x"] + float(current["raw"]["bbox"][2])) / 2.0
        centered_pair = (
            abs(center_current - center_previous) <= 1.5 and abs(current["x"] - previous["x"]) > 2.0
        )
        if (
            abs(current["size"] - previous["size"]) > 0.6
            or gap <= 0
            or gap > typical * 1.55
            or centered_pair
            or indent_start
        ):
            groups.append([current])
        else:
            groups[-1].append(current)
    return groups
