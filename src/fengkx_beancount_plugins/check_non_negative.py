"""
Beancount plugin: enforce that specified accounts have non-negative balance
from a given date onward. Configuration is via Open directive meta:
  non_negative_from: 2024-01-01

Checks after every transaction (running balance like Fava's account journal).
Uses beancount.ops.pad + same summation as balance_by_account so balance matches Fava.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from beancount.core import data
from beancount.core.inventory import Inventory
from beancount.loader import LoadError
from beancount.ops import pad as pad_ops

__plugins__ = ["check_non_negative"]

_ZERO = Decimal(0)


def _parse_date(value: str | datetime.date) -> datetime.date | None:
    """Parse meta value to date. Accepts date or ISO string."""
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def _first_negative_position(inventory: Inventory):
    for pos in inventory:
        if pos.units.number < _ZERO:
            return pos
    return None


def _first_negative_simple(
    simple_balance: dict[str, Decimal],
) -> tuple[Decimal, str] | None:
    for currency, number in simple_balance.items():
        if number < _ZERO:
            return number, currency
    return None


def check_non_negative(
    entries: list[data.Directive], options_map: dict
) -> tuple[list[data.Directive], list]:
    """
    Check that accounts with meta 'non_negative_from' never have negative
    balance on or after that date. Returns (entries, errors).
    Checks after every transaction (like Fava journal running balance).
    """
    errors: list[LoadError] = []

    Open = data.Open
    Pad = data.Pad
    Balance = data.Balance
    Transaction = data.Transaction
    Price = data.Price

    # 1. Single pass: collect monitored accounts, pads, and non-price directives
    # needed for pad/balance evaluation (skipping Price/Note/etc. up front).
    monitored: dict[str, datetime.date] = {}
    pads: list[data.Pad] = []
    relevant_candidates: list[data.Directive] = []

    for entry in entries:
        entry_type = type(entry)
        if entry_type is Price:
            continue
        if entry_type is Transaction or entry_type is Balance:
            relevant_candidates.append(entry)
        elif entry_type is Pad:
            pads.append(entry)
            relevant_candidates.append(entry)
        elif entry_type is Open:
            val = entry.meta.get("non_negative_from") if entry.meta else None
            if val is None:
                continue
            parsed_date = _parse_date(val)
            if parsed_date is None:
                errors.append(
                    LoadError(
                        entry.meta,
                        f"Invalid non_negative_from value for {entry.account}: "
                        f"{val!r} (use YYYY-MM-DD)",
                        entry,
                    )
                )
                continue
            monitored[entry.account] = parsed_date

    if not monitored:
        return entries, errors

    # 2. Apply beancount.ops.pad ONLY on the minimal slice of entries that can
    # affect monitored accounts. A synthesized padding transaction only posts
    # to pad.account and pad.source_account, while pad_ops.pad aggregates
    # postings and balance checks for pad.account and its subaccounts.
    padded_accounts = {
        pad.account
        for pad in pads
        if pad.account in monitored or pad.source_account in monitored
    }

    orig_by_id: dict[int, data.Transaction] = {}
    if padded_accounts:
        sub_prefixes = tuple(f"{acct}:" for acct in padded_accounts)
        acct_relevant: dict[str, bool] = {}
        bal_relevant: dict[str, bool] = {}
        pad_input: list[data.Directive] = []

        for entry in relevant_candidates:
            entry_type = type(entry)
            if entry_type is Transaction:
                postings = entry.postings
                kept: list[data.Posting] | None = None
                for posting in postings:
                    acct = posting.account
                    rel = acct_relevant.get(acct)
                    if rel is None:
                        rel = (
                            acct in monitored
                            or acct in padded_accounts
                            or acct.startswith(sub_prefixes)
                        )
                        acct_relevant[acct] = rel
                    if rel:
                        if kept is None:
                            kept = [posting]
                        else:
                            kept.append(posting)
                if kept is not None:
                    if len(kept) == len(postings):
                        pad_input.append(entry)
                    else:
                        # Trim unrelated postings so pad_ops.pad avoids
                        # realizing/indexing irrelevant accounts, while mapping
                        # errors back to the exact original Transaction object.
                        trimmed = Transaction(
                            entry.meta,
                            entry.date,
                            entry.flag,
                            entry.payee,
                            entry.narration,
                            entry.tags,
                            entry.links,
                            kept,
                        )
                        orig_by_id[id(trimmed)] = entry
                        pad_input.append(trimmed)
            elif entry_type is Pad:
                if entry.account in padded_accounts:
                    pad_input.append(entry)
            else:  # Balance
                acct = entry.account
                rel = bal_relevant.get(acct)
                if rel is None:
                    rel = acct in padded_accounts or acct.startswith(sub_prefixes)
                    bal_relevant[acct] = rel
                if rel:
                    pad_input.append(entry)

        padded_entries, _ = pad_ops.pad(pad_input, options_map)
    else:
        padded_entries = relevant_candidates

    # 3. Run through transactions in order; report at every transaction that
    # causes a transition from non-negative to negative (each "negative streak"),
    # so errors match Fava's journal 1:1.
    # Use plain Decimal dicts per currency for costless accounts and lazily
    # upgrade to Inventory if a posting with cost is encountered.
    simple_balances: dict[str, dict[str, Decimal]] = {acct: {} for acct in monitored}
    inv_balances: dict[str, Inventory] = {}
    is_negative: dict[str, bool] = {acct: False for acct in monitored}
    causing_errors: list[tuple[str, data.Transaction, Decimal, str]] = []

    for entry in padded_entries:
        if type(entry) is not Transaction:
            continue

        touched: list[str] | None = None
        for posting in entry.postings:
            acct = posting.account
            if acct not in monitored:
                continue
            units = posting.units
            if units is None or units.number is None:
                continue

            if acct in inv_balances:
                try:
                    inv_balances[acct].add_position(posting)
                except Exception:
                    continue
            elif posting.cost is not None:
                inv = Inventory()
                for currency, number in simple_balances.pop(acct).items():
                    if number != _ZERO:
                        inv.add_amount(data.Amount(number, currency))
                inv_balances[acct] = inv
                try:
                    inv.add_position(posting)
                except Exception:
                    continue
            else:
                sb = simple_balances[acct]
                currency = units.currency
                number = units.number
                new_val = sb[currency] + number if currency in sb else number
                if new_val == _ZERO:
                    sb.pop(currency, None)
                else:
                    sb[currency] = new_val

            if touched is None:
                touched = [acct]
            elif acct not in touched:
                touched.append(acct)

        if touched is not None:
            entry_date = entry.date
            for acct in touched:
                prev_negative = is_negative[acct]
                if acct in inv_balances:
                    neg_pos = _first_negative_position(inv_balances[acct])
                    if neg_pos is not None:
                        is_negative[acct] = True
                        if not prev_negative and entry_date >= monitored[acct]:
                            orig_entry = orig_by_id.get(id(entry), entry)
                            causing_errors.append(
                                (
                                    acct,
                                    orig_entry,
                                    neg_pos.units.number,
                                    neg_pos.units.currency,
                                )
                            )
                    else:
                        is_negative[acct] = False
                else:
                    neg_pair = _first_negative_simple(simple_balances[acct])
                    if neg_pair is not None:
                        is_negative[acct] = True
                        if not prev_negative and entry_date >= monitored[acct]:
                            orig_entry = orig_by_id.get(id(entry), entry)
                            causing_errors.append(
                                (acct, orig_entry, neg_pair[0], neg_pair[1])
                            )
                    else:
                        is_negative[acct] = False

    for account, entry, number, currency in causing_errors:
        from_date = monitored[account]
        errors.append(
            LoadError(
                entry.meta,
                f"Account {account} must not have negative balance from {from_date}: "
                f"running balance after transaction on {entry.date} "
                f"was {number} {currency}",
                entry,
            )
        )

    return entries, errors
