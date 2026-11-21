"""领域模板化字段抽取：用规则从文本提取结构化字段，输出结构稳定的 JSON。

不做语义理解——规则命中即取值，未命中记为缺失。这样结果可验证、可审计，
也便于后续替换为模型实现而保持输出契约不变。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FieldRule:
    name: str
    label: str
    patterns: tuple[str, ...]
    group: int = 1
    flags: int = re.MULTILINE


@dataclass(frozen=True)
class Template:
    key: str
    label: str
    fields: tuple[FieldRule, ...] = field(default_factory=tuple)


_COMMON_DATE = r"(\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?)"
_AMOUNT = r"([¥￥]?\s*\d[\d,]*(?:\.\d{1,2})?)"

INVOICE = Template(
    key="invoice",
    label="发票",
    fields=(
        FieldRule("invoice_number", "发票号码", (r"发票号码\s*[:：]?\s*(\d{8,20})",)),
        FieldRule("invoice_code", "发票代码", (r"发票代码\s*[:：]?\s*(\d{10,12})",)),
        FieldRule("invoice_date", "开票日期", (rf"(?:开票日期|日期)\s*[:：]?\s*{_COMMON_DATE}",)),
        FieldRule(
            "total_amount",
            "价税合计",
            (rf"价税合计[^0-9¥￥]{{0,12}}{_AMOUNT}", r"小写[^0-9¥￥]{0,6}" + _AMOUNT),
        ),
        FieldRule("tax_amount", "税额", (rf"税额[^0-9¥￥]{{0,12}}{_AMOUNT}",)),
        FieldRule("amount", "金额", (rf"(?:合计金额|金额)[^0-9¥￥]{{0,12}}{_AMOUNT}",)),
        FieldRule("buyer", "购买方", (r"购买方(?:名称)?\s*[:：]?\s*([^\n]{2,40})",)),
        FieldRule("seller", "销售方", (r"销售方(?:名称)?\s*[:：]?\s*([^\n]{2,40})",)),
    ),
)

CONTRACT = Template(
    key="contract",
    label="合同",
    fields=(
        FieldRule(
            "contract_number",
            "合同编号",
            (r"(?:合同编号|编号)\s*[:：]?\s*([A-Za-z0-9\-—_]{4,32})",),
        ),
        FieldRule(
            "contract_name", "合同名称", (r"(?:合同名称|项目名称)\s*[:：]?\s*([^\n]{2,60})",)
        ),
        FieldRule("party_a", "甲方", (r"甲\s*方(?:（[^）]*）)?\s*[:：]?\s*([^\n]{2,40})",)),
        FieldRule("party_b", "乙方", (r"乙\s*方(?:（[^）]*）)?\s*[:：]?\s*([^\n]{2,40})",)),
        FieldRule(
            "sign_date",
            "签订日期",
            (rf"(?:签订日期|签署日期|签订时间)\s*[:：]?\s*{_COMMON_DATE}",),
        ),
        FieldRule(
            "amount",
            "合同金额",
            (rf"(?:合同金额|合同总价|总金额)[^0-9¥￥]{{0,12}}{_AMOUNT}",),
        ),
    ),
)

RESUME = Template(
    key="resume",
    label="简历",
    fields=(
        FieldRule("name", "姓名", (r"姓\s*名\s*[:：]?\s*([\u4e00-\u9fa5]{2,4})",)),
        FieldRule("phone", "手机号", (r"(1[3-9]\d{9})",)),
        FieldRule(
            "email",
            "邮箱",
            (r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",),
        ),
        FieldRule("education", "学历", (r"(博士|硕士|研究生|本科|大专|专科)",)),
        FieldRule(
            "experience",
            "工作年限",
            (r"(?:工作年限|从业年限)\s*[:：]?\s*(\d{1,2})\s*年", r"(\d{1,2})\s*年.{0,8}经验"),
        ),
    ),
)

TEMPLATES = {template.key: template for template in (INVOICE, CONTRACT, RESUME)}


def parse_template(raw: str) -> Template:
    key = raw.strip().lower()
    if not key:
        raise ValueError(f"需要 template 参数，可选：{' / '.join(TEMPLATES)}")
    template = TEMPLATES.get(key)
    if template is None:
        raise ValueError(f"未知模板 {raw!r}，可选：{' / '.join(TEMPLATES)}")
    return template


def _clean(value: str) -> str:
    return " ".join(value.split())


def extract(text: str, template: Template) -> dict[str, str]:
    """按规则顺序取第一个命中值；同名多规则时以先命中者为准。"""
    result: dict[str, str] = {}
    for rule in template.fields:
        for pattern in rule.patterns:
            match = re.search(pattern, text, rule.flags)
            if match is None:
                continue
            value = _clean(match.group(rule.group))
            if value:
                result[rule.name] = value
                break
    return result
