"""AC1 金额规则：AI 不计算金额，只能引用已审核台账。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reference import money  # noqa: E402


def build_ledger():
    ledger = money.ApprovedLedger()
    ledger.add(money.LedgerEntry("LE-1", 128000, "CNY", approved=True))
    ledger.add(money.LedgerEntry("LE-2", 96050, "CNY", approved=False))
    return ledger


class MoneyRuleTest(unittest.TestCase):
    def setUp(self):
        self.ledger = build_ledger()

    def test_format_uses_ledger_value(self):
        ref = money.MoneyRef("LE-1", 128000, "CNY")
        self.assertEqual(money.format_amount(ref, self.ledger), "1,280.00 CNY")

    def test_model_computed_amount_is_rejected(self):
        ref = money.MoneyRef("LE-1", 999999, "CNY")
        with self.assertRaises(money.MoneyRuleError) as ctx:
            money.resolve(ref, self.ledger)
        self.assertEqual(ctx.exception.code, "amount_mismatch")

    def test_unapproved_entry_is_rejected(self):
        ref = money.MoneyRef("LE-2", 96050, "CNY")
        with self.assertRaises(money.MoneyRuleError) as ctx:
            money.resolve(ref, self.ledger)
        self.assertEqual(ctx.exception.code, "ledger_entry_not_approved")

    def test_missing_entry_is_rejected(self):
        ref = money.MoneyRef("LE-404", 1, "CNY")
        with self.assertRaises(money.MoneyRuleError) as ctx:
            money.resolve(ref, self.ledger)
        self.assertEqual(ctx.exception.code, "ledger_entry_missing")

    def test_currency_mismatch_is_rejected(self):
        ref = money.MoneyRef("LE-1", 128000, "USD")
        with self.assertRaises(money.MoneyRuleError) as ctx:
            money.resolve(ref, self.ledger)
        self.assertEqual(ctx.exception.code, "currency_mismatch")

    def test_duplicate_entry_is_rejected(self):
        with self.assertRaises(money.MoneyRuleError):
            self.ledger.add(money.LedgerEntry("LE-1", 1, "CNY", approved=True))

    def test_negative_amount_is_rejected_at_insert(self):
        with self.assertRaises(money.MoneyRuleError):
            self.ledger.add(money.LedgerEntry("LE-3", -1, "CNY", approved=True))

    def test_format_minor_edge_cases(self):
        self.assertEqual(money.format_minor(0), "0.00")
        self.assertEqual(money.format_minor(5), "0.05")
        self.assertEqual(money.format_minor(123456789), "1,234,567.89")
        self.assertEqual(money.format_minor(-250), "-2.50")

    def test_quote_payload_is_built_from_ledger(self):
        ref = money.MoneyRef("LE-1", 128000, "CNY")
        payload = money.build_quote_payload(self.ledger, ref, "续约报价 {amount}")
        self.assertEqual(payload["amount_minor"], 128000)
        self.assertEqual(payload["currency"], "CNY")
        self.assertEqual(payload["text"], "续约报价 1,280.00")
        self.assertTrue(payload["draft"])
        self.assertEqual(payload["ledger_entry_id"], "LE-1")

    def test_mismatched_quote_payload_is_rejected(self):
        ref = money.MoneyRef("LE-1", 1, "CNY")
        with self.assertRaises(money.MoneyRuleError):
            money.build_quote_payload(self.ledger, ref, "报价 {amount}")


if __name__ == "__main__":
    unittest.main()
