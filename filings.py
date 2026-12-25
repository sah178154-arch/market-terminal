"""Company results, insider trades and fund holdings from SEC EDGAR through edgartools. Read only."""
import os
import threading
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("EDGAR_LOCAL_DATA_DIR", str(Path(__file__).parent / "data" / "edgar"))
_edgar = None
_lock = threading.Lock()
FORMS = ("10-K", "10-Q", "20-F", "40-F", "6-K")
# name -> accounting tags to try, best first. "flow" is over a period, "stock" is at one date.
METRICS = [
    ("Revenue", "flow", ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenuesNetOfInterestExpense", "SalesRevenueNet",
                         "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenue", "RevenueFromContractsWithCustomers"]),
    ("Gross profit", "flow", ["GrossProfit"]),
    ("Operating profit", "flow", ["OperatingIncomeLoss", "ProfitLossFromOperatingActivities"]),
    ("Net profit", "flow", ["NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss"]),
    ("Profit per share", "flow", ["EarningsPerShareDiluted", "DilutedEarningsLossPerShare"]),
    ("Cash and equivalents", "stock", ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "CashAndCashEquivalents"]),
    ("Total assets", "stock", ["Assets"]),
    ("Shareholders' equity", "stock", ["StockholdersEquity", "EquityAttributableToOwnersOfParent", "Equity"]),
]


def edgar():
    global _edgar
    with _lock:
        if _edgar is None:
            Path(os.environ["EDGAR_LOCAL_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
            import edgar as e
            # A generic name, so no personal details are sent. The SEC refuses some files without a contact:
            # anyone who wants those can put their own "Name email" in data/sec-contact.txt.
            contact = Path(__file__).parent / "data" / "sec-contact.txt"
            e.set_identity(contact.read_text(encoding="utf-8").strip() if contact.exists() else "market-terminal local app")
            _edgar = e
    return _edgar


def company(who: str):
    try:
        c = edgar().Company(int(who) if who.isdigit() else who)
    except Exception as e:
        # an unknown ticker makes edgartools also try the SEC's fund list, which refuses anonymous programs
        if "NotFound" in type(e).__name__ or "company_tickers_mf" in str(e):
            return None
        raise
    return c if c and getattr(c, "cik", None) and not getattr(c, "not_found", False) else None


def compare(facts: list, kind: str, tags: list, span: tuple) -> dict | None:
    """Newest value for a period length, against the same period a year earlier. facts: simple dicts."""
    best = None
    for rank, tag in enumerate(tags):
        rows = [f for f in facts if f["tag"] == tag and (kind == "stock" or (f["start"] and span[0] <= (f["end"] - f["start"]).days <= span[1]))]
        if not rows:
            continue
        newest = max(rows, key=lambda f: (f["end"], f["filed"]))
        later = best and newest["end"] > best[0]["end"] + timedelta(days=20)
        # some companies tag only part of their sales as contract revenue: for the same period the larger tag is the total
        fuller = best and tags[0].startswith("Revenue") and abs((newest["end"] - best[0]["end"]).days) <= 20 and newest["value"] > best[0]["value"]
        if best is None or later or fuller:
            best = (newest, rows)
    if not best:
        return None
    now, rows = best
    year_ago = [f for f in rows if f["unit"] == now["unit"] and 350 <= (now["end"] - f["end"]).days <= 380]
    before = max(year_ago, key=lambda f: (f["filed"], -abs((now["end"] - f["end"]).days - 365))) if year_ago else None
    pct = (now["value"] / before["value"] - 1) * 100 if before and before["value"] > 0 and now["value"] >= 0 else None
    return {"value": now["value"], "before": before and before["value"], "pct": pct, "unit": now["unit"], "end": now["end"].isoformat(),
            "before_end": before and before["end"].isoformat(), "form": now["form"], "filed": now["filed"].isoformat(), "accession": now["accession"]}


def _as_date(d):
    return d if isinstance(d, date) or d is None else date.fromisoformat(str(d)[:10])


def results(ticker: str) -> dict | None:
    c = company(ticker)
    if not c:
        return None
    wanted = {t for _, _, tags in METRICS for t in tags}
    facts = []
    ef = c.get_facts()
    for f in ef.get_all_facts() if ef else []:
        tag = f.concept.split(":")[-1]
        form = (f.form_type or "").replace("/A", "")
        if tag in wanted and f.numeric_value is not None and form in FORMS and f.period_end and f.filing_date:
            facts.append({"tag": tag, "value": float(f.numeric_value), "unit": f.unit, "start": _as_date(f.period_start), "end": _as_date(f.period_end),
                          "form": f.form_type, "filed": _as_date(f.filing_date), "accession": getattr(f, "accession", None)})
    table = []
    for name, kind, tags in METRICS:
        quarter = compare(facts, kind, tags, (75, 125))
        year = compare(facts, kind, tags, (350, 380)) if kind == "flow" else None
        if quarter or year:
            table.append({"name": name, "kind": kind, "quarter": quarter, "year": year})
    if table:  # a company can stop reporting a line; do not show a years-old number beside new ones
        newest = max(p["end"] for r in table for p in (r["quarter"], r["year"]) if p)
        limit = (date.fromisoformat(newest) - timedelta(days=400)).isoformat()
        for r in table:
            r["quarter"], r["year"] = (p if p and p["end"] >= limit else None for p in (r["quarter"], r["year"]))
        table = [r for r in table if r["quarter"] or r["year"]]
    links, base = {}, f"https://www.sec.gov/Archives/edgar/data/{int(c.cik)}/"
    for row in table:
        for part in (row["quarter"], row["year"]):
            if part and part["accession"]:
                links[part["accession"]] = f"{base}{part['accession'].replace('-', '')}/{part['accession']}-index.html"
    recent = [{"form": f.form, "filed": str(f.filing_date), "url": f.homepage_url}
              for f in c.get_filings(form=["10-K", "10-Q", "8-K", "20-F", "6-K"]).head(8)]
    return {"name": c.name, "cik": int(c.cik), "table": table, "links": links, "recent": recent}


def insiders(ticker: str) -> list | None:
    c = company(ticker)
    if not c:
        return None
    out = []
    for f in c.get_filings(form="4").head(10):
        try:
            s = f.obj().get_ownership_summary()
            for t in s.transactions:
                if t.code in ("P", "S"):  # open-market purchases and sales only
                    out.append({"date": str(s.reporting_date), "filed": str(f.filing_date), "who": s.insider_name, "role": s.position, "kind": "BUY" if t.code == "P" else "SELL",
                                "shares": float(t.shares), "price": float(t.price_per_share or 0) or None, "value": float(t.value or 0) or None,
                                "planned": bool(s.aff10b5_one), "url": f.homepage_url})
        except Exception as e:
            out.append({"filed": str(f.filing_date), "url": f.homepage_url, "unreadable": type(e).__name__})
    return out


def fund(who: str) -> dict | None:
    c = company(who)
    f = c and c.get_filings(form="13F-HR").latest(1)
    if not f:
        return None
    o = f.obj()
    h = o.holdings
    rows = [{"name": r["Issuer"], "ticker": r["Ticker"] if isinstance(r["Ticker"], str) else "", "kind": r["PutCall"] if isinstance(r["PutCall"], str) else "", "shares": float(r["SharesPrnAmount"]),
             "value": float(r["Value"])} for r in h.sort_values("Value", ascending=False).head(25).to_dict("records")]
    return {"name": c.name, "filed": str(f.filing_date), "period": str(o.report_period), "total": float(o.total_value), "count": len(h),
            "rows": rows, "url": f.homepage_url}
