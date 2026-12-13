#!/usr/bin/env python3
"""Check the IRS standard mileage rate page and propose rates.json changes.

Reads the "Period / Business use / ... / Source" table on
https://www.irs.gov/tax-professionals/standard-mileage-rates, maps each row from 2022 on to
an effective date, and compares it with rates.json. It never deletes a row (the Orion app
rejects files that drop a year). It only ADDS new dates and CHANGES values whose IRS figure
differs. The result is validated with the same rules the app applies (see README).

Exit codes: 0 = no change, 10 = change written to rates.json (workflow opens a PR),
1 = error (unknown page format, validation failure, fetch failure) -> the workflow run fails
and GitHub emails the owner. Nothing is published by this script; a human merges the PR.

Usage: check_irs.py [--html FILE] [--rates FILE] [--today YYYY-MM-DD] [--summary FILE]
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser

IRS_URL = "https://www.irs.gov/tax-professionals/standard-mileage-rates"
MIN_DATE = dt.date(2022, 1, 1)
CITATION_RE = re.compile(r"^[A-Za-z0-9 .\-]{1,40}$")
MONTHS = {"jan": 1, "july": 7, "jul": 7}


class TableParser(HTMLParser):
    """Collects every table as a list of rows of cell texts."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(re.sub(r"\s+", " ", html.unescape("".join(self._cell))).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


class FormatError(Exception):
    pass


def period_start(period: str) -> dt.date:
    """Effective date of an IRS table 'Period' cell. Raises FormatError on anything unknown."""
    p = period.replace("–", "-").replace("—", "-").strip()
    m = re.fullmatch(r"(\d{4})", p)
    if m:
        return dt.date(int(m.group(1)), 1, 1)
    m = re.fullmatch(r"(\d{4}) \((Jan|July|Jul)\.? 1 ?- ?[A-Za-z]+\.? \d{1,2}\)", p)
    if m:
        return dt.date(int(m.group(1)), MONTHS[m.group(2).lower()], 1)
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}) ?- ?\d{1,2}/\d{1,2}/\d{4}", p)
    if m:
        return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    raise FormatError(f"unknown Period format: {period!r}")


def parse_irs(page: str) -> dict[str, dict]:
    """Rows from 2022 on, keyed by ISO effective date: {millsPerMile, citation}."""
    parser = TableParser()
    parser.feed(page)
    table = next(
        (t for t in parser.tables if t and [c.lower() for c in t[0][:2]] == ["period", "business use"]),
        None,
    )
    if table is None:
        raise FormatError("rates table (Period / Business use) not found")
    header = [c.lower() for c in table[0]]
    if "source" not in header:
        raise FormatError(f"Source column missing: {table[0]}")
    src = header.index("source")
    out: dict[str, dict] = {}
    for row in table[1:]:
        if len(row) <= src:
            raise FormatError(f"short row: {row}")
        period = row[0]
        years = [int(y) for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", period)]
        if not years:
            raise FormatError(f"Period without a year: {period!r}")
        if max(years) < MIN_DATE.year:
            continue  # pre-2022 history; never published to the app
        # Any row touching 2022+ must parse exactly, or the run fails (never skip silently).
        start = period_start(period)
        if start < MIN_DATE:
            continue
        try:
            cents = float(row[1])
        except ValueError as e:
            raise FormatError(f"bad Business use value {row[1]!r} in {row}") from e
        mills = round(cents * 10)
        if abs(cents * 10 - mills) > 1e-6:
            raise FormatError(f"rate not in tenths of a cent: {row[1]!r}")
        citations = re.findall(r"IR-\d{4}-\d+", row[src])
        if len(citations) != 1:
            raise FormatError(f"expected exactly one IR citation in {row[src]!r}")
        key = start.isoformat()
        if key in out:
            raise FormatError(f"duplicate period start {key}")
        out[key] = {"millsPerMile": mills, "citation": citations[0]}
    if not out:
        raise FormatError("no rows from 2022 on")
    return out


def validate(doc: dict, today: dt.date, required_years: set[int]) -> None:
    """Mirror of the app's RateFileParser rules (D-54/D-55 + truncation guard)."""
    if doc.get("schemaVersion") != 1:
        raise ValueError("schemaVersion must be 1")
    rows = doc.get("rates")
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise ValueError("rates must be a non-empty list of at most 200 rows")
    seen = set()
    for r in rows:
        d = dt.date.fromisoformat(r["effectiveFrom"])
        if d < MIN_DATE or d > today.replace(year=today.year + 1):
            raise ValueError(f"effectiveFrom out of range: {d}")
        m = r["millsPerMile"]
        if not isinstance(m, int) or isinstance(m, bool) or not 400 <= m <= 1500:
            raise ValueError(f"millsPerMile out of range: {m!r}")
        c = r["citation"]
        if not isinstance(c, str) or not CITATION_RE.match(c):
            raise ValueError(f"bad citation: {c!r}")
        if d in seen:
            raise ValueError(f"duplicate date {d}")
        seen.add(d)
    missing = required_years - {d.year for d in seen}
    if missing:
        raise ValueError(f"file would drop years {sorted(missing)}")


def render(doc: dict) -> str:
    lines = ['{', '  "schemaVersion": 1,', '  "rates": [']
    rows = doc["rates"]
    for i, r in enumerate(rows):
        comma = "," if i < len(rows) - 1 else ""
        lines.append(
            f'    {{ "effectiveFrom": "{r["effectiveFrom"]}", "millsPerMile": {r["millsPerMile"]}, '
            f'"citation": "{r["citation"]}" }}{comma}'
        )
    lines += ["  ]", "}", ""]
    return "\n".join(lines)


def propose(current: dict, irs: dict[str, dict]) -> tuple[dict, list[str]]:
    """New document (no deletions) and human-readable change lines."""
    by_date = {r["effectiveFrom"]: dict(r) for r in current["rates"]}
    changes: list[str] = []
    for date, v in sorted(irs.items()):
        old = by_date.get(date)
        if old is None:
            by_date[date] = {"effectiveFrom": date, **v}
            changes.append(f"ADD {date}: {v['millsPerMile'] / 10:g}¢/mi ({v['citation']})")
        elif old["millsPerMile"] != v["millsPerMile"] or old["citation"] != v["citation"]:
            changes.append(
                f"CHANGE {date}: {old['millsPerMile'] / 10:g}¢ ({old['citation']}) -> "
                f"{v['millsPerMile'] / 10:g}¢ ({v['citation']})"
            )
            by_date[date] = {"effectiveFrom": date, **v}
    return {"schemaVersion": 1, "rates": [by_date[k] for k in sorted(by_date)]}, changes


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "orion-rates-check/1"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read(2_000_000).decode("utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html")
    ap.add_argument("--rates", default="rates.json")
    ap.add_argument("--today")
    ap.add_argument("--summary")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    try:
        page = open(a.html, encoding="utf-8").read() if a.html else fetch(IRS_URL)
        irs = parse_irs(page)
        with open(a.rates, encoding="utf-8") as f:
            current = json.load(f)
        validate(current, today, set())
        required = {dt.date.fromisoformat(r["effectiveFrom"]).year for r in current["rates"]}
        new_doc, changes = propose(current, irs)
        if not changes:
            print("No change: rates.json matches the IRS table.")
            return 0
        validate(new_doc, today, required)
    except (FormatError, ValueError, KeyError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    with open(a.rates, "w", encoding="utf-8") as f:
        f.write(render(new_doc))
    summary = "\n".join(f"- {c}" for c in changes)
    print(summary)
    if a.summary:
        with open(a.summary, "w", encoding="utf-8") as f:
            f.write(summary + "\n")
    return 10


if __name__ == "__main__":
    sys.exit(main())
