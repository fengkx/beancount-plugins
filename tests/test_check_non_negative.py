from __future__ import annotations

import textwrap

from beancount import loader

from fengkx_beancount_plugins.check_non_negative import check_non_negative


def _load_entries(ledger: str):
    entries, errors, options_map = loader.load_string(textwrap.dedent(ledger).strip())
    assert not errors, [str(err) for err in errors]
    return entries, options_map


def _run_plugin(ledger: str):
    entries, options_map = _load_entries(ledger)
    _, errors = check_non_negative(entries, options_map)
    return errors


def _load_with_plugin(ledger: str):
    """Run via Beancount's real plugin pipeline (before built-in ops.pad)."""
    src = 'plugin "fengkx_beancount_plugins.check_non_negative"\n' + textwrap.dedent(
        ledger
    ).strip()
    return loader.load_string(src)


def test_no_monitored_accounts_returns_no_errors():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
        2024-01-01 open Equity:Opening-Balances

        2024-01-02 * "seed"
          Assets:Cash  10 USD
          Equity:Opening-Balances
        """
    )
    assert errors == []


def test_invalid_non_negative_from_meta_reports_error():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: "bad-date"
        2024-01-01 open Equity:Opening-Balances
        """
    )
    assert len(errors) == 1
    assert "Invalid non_negative_from value" in errors[0].message
    assert "Assets:Cash" in errors[0].message


def test_negative_balance_before_from_date_is_ignored():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-02-01
        2024-01-01 open Equity:Opening-Balances

        2024-01-10 * "go negative before threshold"
          Assets:Cash  -5 USD
          Equity:Opening-Balances
        """
    )
    assert errors == []


def test_already_negative_before_from_date_does_not_report_until_recovery():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-02-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:Test

        2024-01-10 * "go negative before threshold"
          Assets:Cash  -5 USD
          Income:Test

        2024-02-05 * "still negative on/after threshold"
          Assets:Cash  -2 USD
          Income:Test

        2024-02-06 * "recover to positive"
          Assets:Cash  10 USD
          Equity:Opening-Balances

        2024-02-07 * "drop negative again after recovery"
          Assets:Cash  -5 USD
          Income:Test
        """
    )
    assert len(errors) == 1
    assert "2024-02-07" in errors[0].message


def test_transition_to_negative_reports_once_per_streak():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:Test

        2024-01-02 * "seed"
          Assets:Cash  10 USD
          Equity:Opening-Balances

        2024-01-03 * "go negative"
          Assets:Cash  -15 USD
          Income:Test

        2024-01-04 * "stay negative"
          Assets:Cash  -1 USD
          Income:Test
        """
    )
    assert len(errors) == 1
    assert "2024-01-03" in errors[0].message


def test_recovery_then_negative_again_reports_again():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:Test

        2024-01-02 * "seed"
          Assets:Cash  10 USD
          Equity:Opening-Balances

        2024-01-03 * "go negative"
          Assets:Cash  -15 USD
          Income:Test

        2024-01-04 * "recover"
          Assets:Cash  10 USD
          Income:Test

        2024-01-05 * "negative again"
          Assets:Cash  -10 USD
          Income:Test
        """
    )
    assert len(errors) == 2
    assert "2024-01-03" in errors[0].message
    assert "2024-01-05" in errors[1].message


def test_unrelated_accounts_do_not_affect_monitored_account():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Assets:Wallet USD
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:Test

        2024-01-02 * "wallet negative only"
          Assets:Wallet  -5 USD
          Income:Test

        2024-01-03 * "cash seed"
          Assets:Cash  10 USD
          Equity:Opening-Balances
        """
    )
    assert errors == []


def test_multiple_postings_same_account_in_one_transaction_reports_once():
    errors = _run_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:Test

        2024-01-02 * "seed"
          Assets:Cash  10 USD
          Equity:Opening-Balances

        2024-01-03 * "two postings hit same account"
          Assets:Cash  -5 USD
          Assets:Cash  -10 USD
          Income:Test
        """
    )
    assert len(errors) == 1
    assert "2024-01-03" in errors[0].message


def test_pad_on_monitored_account_prevents_false_negative():
    _, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Assets:Other USD
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Expenses:Food

        2024-01-01 pad Assets:Cash Equity:Opening-Balances
        2024-01-02 balance Assets:Cash 100 USD

        2024-01-03 * "spend within padded balance"
          Assets:Cash  -60 USD
          Expenses:Food  60 USD

        2024-01-04 * "unrelated transaction"
          Assets:Other  -50 USD
          Expenses:Food  50 USD
        """
    )
    assert errors == []


def test_pad_with_monitored_source_account_detects_negative_debit():
    _, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Assets:Bank USD
        2024-01-01 open Equity:Opening-Balances

        2024-01-02 * "seed cash"
          Assets:Cash  20 USD
          Equity:Opening-Balances

        2024-01-03 pad Assets:Bank Assets:Cash
        2024-01-04 balance Assets:Bank 100 USD
        """
    )
    assert len(errors) == 1
    assert "Assets:Cash" in errors[0].message
    assert "-80 USD" in errors[0].message


def test_pad_aggregates_subaccount_postings_accurately():
    _, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Bank USD
          non_negative_from: 2024-01-01
        2024-01-01 open Assets:Bank:Sub USD
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Expenses:Food

        2024-01-01 * "seed subaccount"
          Assets:Bank:Sub  60 USD
          Equity:Opening-Balances

        2024-01-02 pad Assets:Bank Equity:Opening-Balances
        2024-01-03 balance Assets:Bank 100 USD

        ; Pad inserts only 40 USD into Assets:Bank (Assets:Bank:Sub holds 60 USD),
        ; so spending 50 USD directly from Assets:Bank drops Assets:Bank to -10 USD.
        2024-01-04 * "overspend parent account"
          Assets:Bank  -50 USD
          Expenses:Food  50 USD
        """
    )
    assert len(errors) == 1
    assert "Assets:Bank" in errors[0].message
    assert "-10 USD" in errors[0].message


def test_later_pad_overrides_earlier_pad_on_same_account():
    _, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Assets:Bank USD
        2024-01-01 open Equity:Opening-Balances

        2024-01-02 * "seed cash"
          Assets:Cash  10 USD
          Equity:Opening-Balances

        ; Earlier pad used Assets:Cash as source, but later pad overrides it with
        ; Equity:Opening-Balances before the balance assertion.
        2024-01-03 pad Assets:Bank Assets:Cash
        2024-01-04 pad Assets:Bank Equity:Opening-Balances
        2024-01-05 balance Assets:Bank 100 USD
        """
    )
    # Only expect Beancount's own unused-pad error, NOT a false negative on Assets:Cash.
    non_neg_errors = [
        err for err in errors if "must not have negative balance" in err.message
    ]
    assert non_neg_errors == []


def test_trimmed_transaction_error_preserves_original_entry():
    entries, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Cash USD
          non_negative_from: 2024-01-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Expenses:Food
        2024-01-01 open Expenses:Drink

        2024-01-01 pad Assets:Cash Equity:Opening-Balances
        2024-01-02 balance Assets:Cash 10 USD

        2024-01-03 * "multi-leg spend"
          Assets:Cash  -15 USD
          Expenses:Food  10 USD
          Expenses:Drink  5 USD
        """
    )
    assert len(errors) == 1
    err_entry = errors[0].entry
    assert err_entry in entries
    assert len(err_entry.postings) == 3


def test_cost_lot_upgrade_and_price_entries():
    _, errors, _ = _load_with_plugin(
        """
        2024-01-01 open Assets:Brokerage
          non_negative_from: 2024-01-01
        2024-01-01 open Equity:Opening-Balances
        2024-01-01 open Income:PnL

        2024-01-02 price AAPL 100 USD
        2024-01-02 * "deposit cash then buy stock"
          Assets:Brokerage  1000 USD
          Equity:Opening-Balances

        2024-01-03 * "buy stock at cost"
          Assets:Brokerage  10 AAPL {100 USD}
          Assets:Brokerage  -1000 USD

        2024-01-04 * "oversell cash"
          Assets:Brokerage  -1 USD
          Income:PnL
        """
    )
    assert len(errors) == 1
    assert "2024-01-04" in errors[0].message
    assert "-1 USD" in errors[0].message
