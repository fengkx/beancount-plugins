from __future__ import annotations

import textwrap

from fengkx_beancount_plugins.check_non_negative import check_non_negative


def _load_entries(ledger: str):
    from beancount import loader

    entries, errors, options_map = loader.load_string(textwrap.dedent(ledger).strip())
    assert not errors, [str(err) for err in errors]
    return entries, options_map


def _run_plugin(ledger: str):
    entries, options_map = _load_entries(ledger)
    _, errors = check_non_negative(entries, options_map)
    return errors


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
