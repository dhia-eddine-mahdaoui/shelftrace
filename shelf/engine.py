"""Event-time CAD reconciliation. All amounts are integer cents."""

import csv
import io
import re
from collections import defaultdict
from datetime import datetime, timezone

from .triage import ACTIONS, classify

FIELDS = {
    "prices": "rule_id store sku start end audience priority price",
    "receipts": "event_id store sku product observed_at member units shelf paid note",
}


def instant(x):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?(Z|[+-]\d\d:\d\d)", x):
        raise ValueError("Supply ISO timestamps with a UTC offset.")
    return datetime.fromisoformat(x).astimezone(timezone.utc)


def money(x):
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", x):
        raise ValueError("Use CAD unit prices with at most two decimal places.")
    whole, _, frac = x.partition(".")
    return int(whole) * 100 + int(frac.ljust(2, "0"))


def number(x, start=0):
    if not re.fullmatch(r"\d{1,4}", x) or int(x) < start:
        raise ValueError("Invalid integer.")
    return int(x)


def load(kind, raw):
    if len(raw) > 1_000_000:
        raise ValueError("Each file must be at most 1 MB.")
    reader = csv.DictReader(
        io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
    )
    if sorted(reader.fieldnames or []) != sorted(FIELDS[kind].split()):
        raise ValueError(f"{kind}: expected {FIELDS[kind]}")
    rows = []
    ids = set()
    for line, row in enumerate(reader, 2):
        try:
            if line > 5001:
                raise ValueError("Maximum 5,000 rows per file.")
            if None in row or None in row.values():
                raise ValueError("Incomplete CSV row.")
            row = {k: v.strip() for k, v in row.items()}
            if any(len(v) > 240 or any(ord(c) < 32 for c in v) for v in row.values()):
                raise ValueError("Invalid text or field over 240 characters.")
            key = "rule_id" if kind == "prices" else "event_id"
            for col in ("store", "sku", key):
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", row[col]):
                    raise ValueError(f"Invalid {col}")
            if row[key] in ids:
                raise ValueError(f"Duplicate {key}")
            ids.add(row[key])
            row["line"] = line
            if kind == "prices":
                if row["audience"] not in ("base", "public", "member"):
                    raise ValueError("Invalid audience.")
                if instant(row["start"]) >= instant(row["end"]):
                    raise ValueError("End must follow start.")
                row["priority"] = number(row["priority"])
                row["price"] = money(row["price"])
            else:
                instant(row["observed_at"])
                if row["member"] not in ("yes", "no") or not row["product"]:
                    raise ValueError("Specify product and membership (yes/no).")
                row.update(
                    units=number(row["units"], 1),
                    paid=money(row["paid"]),
                    shelf=money(row["shelf"]),
                )
            rows.append(row)
        except ValueError as e:
            raise ValueError(f"{kind}, record {line}: {e}") from e
    if not rows:
        raise ValueError(f"No rows in {kind}.")
    return rows


def replay(prices, receipts):
    groups = defaultdict(list)
    for p in load("prices", prices):
        group = groups[p["store"], p["sku"]]
        if len(group) >= 64:
            raise ValueError("Limit each store/SKU pair to 64 rules per import.")
        group.append((instant(p["start"]), instant(p["end"]), p))
    result = []
    for r in load("receipts", receipts):
        when = instant(r["observed_at"])
        rules = []
        for start, end, p in groups[r["store"], r["sku"]]:
            reason = (
                "Upcoming"
                if when < start
                else "Ended"
                if when >= end
                else "Member only"
                if p["audience"] == "member" and r["member"] == "no"
                else "Eligible"
            )
            rules.append(dict(p, status=reason))
        active = [p for p in rules if p["status"] == "Eligible"]
        base = [p for p in active if p["audience"] == "base"]
        offers = [p for p in active if p["audience"] != "base"]
        rank = max((p["priority"] for p in offers), default=-1)
        winners = [p for p in offers if p["priority"] == rank] or base
        issue = ""
        if len(base) != 1:
            issue = "Missing base price" if not base else "Overlapping base prices"
        elif len(winners) != 1:
            issue = "Offer priority tie"
        chosen = None if issue else winners[0]
        if chosen:
            chosen["status"] = "Applied"
        expected = chosen["price"] if chosen else None
        delta = None if not chosen else (r["paid"] - expected) * r["units"]
        outcome = (
            "Unpriced"
            if issue
            else "Overcharge"
            if delta > 0
            else "Undercharge"
            if delta < 0
            else "Shelf only"
            if expected != r["shelf"]
            else "Matched"
        )
        ai = (
            classify(r["note"])
            if not issue
            else {
                "label": "Schedule gap",
                "action": ACTIONS["Schedule gap"],
                "model": "policy",
                "similarity": None,
            }
        )
        result.append(
            dict(
                r,
                expected=expected,
                delta=delta,
                outcome=outcome,
                issue=issue,
                ai=ai,
                rules=rules,
                selected=chosen["rule_id"] if chosen else None,
            )
        )
    return result
