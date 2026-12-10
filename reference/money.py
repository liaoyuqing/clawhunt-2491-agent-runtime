"""金额规则：AI 不计算金额。

金额只能通过 MoneyRef 引用已审核的业务台账条目。本模块刻意不提供
加减乘除，resolve() 同时校验审批状态与引用金额，模型自算的数字无法通过。
"""

from __future__ import annotations

from dataclasses import dataclass


class MoneyRuleError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code + (": " + detail if detail else ""))
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class LedgerEntry:
    """已审核业务数据中的一条金额记录，approved=False 的条目一律不可引用。"""

    entry_id: str
    amount_minor: int
    currency: str
    approved: bool = False


@dataclass(frozen=True)
class MoneyRef:
    """文案里的金额引用。金额与币种必须与台账条目逐字一致。"""

    ledger_entry_id: str
    amount_minor: int
    currency: str


class ApprovedLedger:
    def __init__(self) -> None:
        self._entries: dict[str, LedgerEntry] = {}

    def add(self, entry: LedgerEntry) -> None:
        if entry.entry_id in self._entries:
            raise MoneyRuleError("ledger_entry_duplicate", entry.entry_id)
        if entry.amount_minor < 0:
            raise MoneyRuleError("ledger_entry_negative", entry.entry_id)
        self._entries[entry.entry_id] = entry

    def get(self, entry_id: str) -> LedgerEntry:
        if entry_id not in self._entries:
            raise MoneyRuleError("ledger_entry_missing", entry_id)
        return self._entries[entry_id]

    def __len__(self) -> int:
        return len(self._entries)


def resolve(ref: MoneyRef, ledger: ApprovedLedger) -> LedgerEntry:
    """解析引用。未审核、金额不符、币种不符都拒绝，不做事后纠正。"""

    entry = ledger.get(ref.ledger_entry_id)
    if not entry.approved:
        raise MoneyRuleError("ledger_entry_not_approved", ref.ledger_entry_id)
    if ref.currency != entry.currency:
        raise MoneyRuleError("currency_mismatch", ref.currency)
    if ref.amount_minor != entry.amount_minor:
        raise MoneyRuleError("amount_mismatch", str(ref.amount_minor))
    return entry


def format_minor(amount_minor: int) -> str:
    sign = "-" if amount_minor < 0 else ""
    whole, fraction = divmod(abs(amount_minor), 100)
    return sign + format(whole, ",") + "." + str(fraction).zfill(2)


def format_amount(ref: MoneyRef, ledger: ApprovedLedger) -> str:
    """只展示台账值。返回文本不含模型输入，避免把自算金额带进文案。"""

    entry = resolve(ref, ledger)
    return format_minor(entry.amount_minor) + " " + entry.currency


def build_quote_payload(ledger: ApprovedLedger, ref: MoneyRef, template: str) -> dict:
    """draft 出口的统一构造：金额字段来自台账，模板只做字段引用。"""

    entry = resolve(ref, ledger)
    rendered = template.replace("{amount}", format_minor(entry.amount_minor))
    return {
        "ledger_entry_id": entry.entry_id,
        "amount_minor": entry.amount_minor,
        "currency": entry.currency,
        "text": rendered,
        "draft": True,
    }

