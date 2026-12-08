# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Jason Bentley
"""private_holdings.py -- a privately held investment (a crowdfunding or Regulation A+ stake with no ticker and no quote), carried AT COST, plus a
watch on the issuer's SEC EDGAR filings.

Pure functions, no network and no model. The issuer is found by name on EDGAR (edgar.search_entities) and confirmed by a person; the filing list comes from
the issuer's EDGAR submissions record (edgar.submissions). Nothing here values the holding: the app carries cost (shares x price paid + fees) and only REPORTS
filings. A new offering price is what the company asks, not what the shares could be sold for, so it is never applied by itself.
"""
import datetime
import re
import uuid

# form -> (plain-language meaning, why a holder would care)
FORMS = {
    "253G1": ("Offering circular supplement (Regulation A)", "terms of the offering, often including a price per share"),
    "253G2": ("Offering circular supplement (Regulation A)", "terms of the offering, often including a price per share"),
    "253G3": ("Offering circular supplement (Regulation A)", "terms of the offering, often including a price per share"),
    "1-K": ("Annual report (Regulation A)", "audited financial statements and the year's results"),
    "1-SA": ("Half-year report (Regulation A)", "interim financial statements"),
    "1-U": ("Current report (Regulation A)", "a material event, the counterpart of an 8-K"),
    "1-Z": ("Exit report (Regulation A)", "the company is ending its reporting"),
    "1-Z-W": ("Withdrawal of exit report (Regulation A)", "the company changed its mind about ending its reporting"),
    "1-A": ("New offering statement (Regulation A)", "a new offering, which can dilute existing holders"),
    "1-A/A": ("Amended offering statement (Regulation A)", "changes to an offering"),
    "1-A POS": ("Post-qualification amendment (Regulation A)", "changes to a qualified offering"),
    "QUALIF": ("Offering qualified by the SEC (Regulation A)", "an offering can now sell shares"),
    "C": ("New crowdfunding offering (Regulation CF)", "a new offering, which can dilute existing holders"),
    "C/A": ("Amended crowdfunding offering (Regulation CF)", "changes to an offering"),
    "C-U": ("Crowdfunding progress update (Regulation CF)", "how much the offering has raised"),
    "C-AR": ("Crowdfunding annual report (Regulation CF)", "the year's results"),
    "C-TR": ("Crowdfunding termination of reporting (Regulation CF)", "the company is ending its reporting"),
    "D": ("Notice of exempt offering (Form D)", "a private placement of new shares"),
    "8-K": ("Current report", "a material event"),
    "10-K": ("Annual report", "audited financial statements"),
    "10-Q": ("Quarterly report", "interim financial statements"),
    "15-12G": ("Termination of registration", "the company is ending its reporting"),
    "15-15D": ("Suspension of reporting", "the company is ending its reporting"),
}
WATCH_FORMS = frozenset(FORMS)
MAX_ENTRIES = 40
MAX_NEW = 20
KEEP_FILINGS = 12


def _clean_text(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def validate(body, existing=None):
    """-> (clean entry dict, [errors]). `existing` (the saved entry, when editing) keeps its filing state."""
    errors = []
    b = body if isinstance(body, dict) else {}
    name = _clean_text(b.get("name"), 80)
    if not name:
        errors.append("Enter the company's name.")
    shares = _num(b.get("shares"))
    if shares is None or shares <= 0 or shares > 1e9:
        errors.append("Shares must be a number greater than zero.")
    price = _num(b.get("price_paid"))
    if price is None or price < 0 or price > 1e7:
        errors.append("Price paid per share must be a number, zero or more.")
    fees = _num(b.get("fees")) if str(b.get("fees") or "").strip() else 0.0
    if fees is None or fees < 0 or fees > 1e7:
        errors.append("Fees must be a number, zero or more.")
    cik = re.sub(r"\D", "", str(b.get("cik") or ""))
    if cik and len(cik) > 10:
        errors.append("The SEC number (CIK) has at most 10 digits.")
    if errors:
        return None, errors
    e = dict(existing or {})
    e.update({
        "id": e.get("id") or uuid.uuid4().hex[:12],
        "name": name, "shares": round(shares, 6), "price_paid": round(price, 6), "fees": round(fees or 0.0, 2),
        "platform": _clean_text(b.get("platform"), 40), "account": _clean_text(b.get("account"), 60),
        "notes": _clean_text(b.get("notes"), 200),
        "carry": b.get("carry") not in (False, "false", "0", 0, "no"),     # count it in net worth (off when the provider already holds the same money)
        "cik": cik.zfill(10) if cik else "", "issuer": _clean_text(b.get("issuer"), 120),
    })
    if (existing or {}).get("cik") != e["cik"]:
        e["baselined"] = False                    # a different issuer: the first check records what already exists and alerts on nothing
        e["seen"], e["new"], e["filings"] = [], [], []
        e["last_checked"], e["last_error"] = None, None
    e.setdefault("added", datetime.date.today().isoformat())
    e.setdefault("carry", True)
    e.setdefault("seen", [])
    e.setdefault("new", [])
    e.setdefault("filings", [])
    e.setdefault("baselined", False)
    return e, []


def cost(e):
    """Shares x price paid + fees: what the app carries the holding at."""
    return round((e.get("shares") or 0) * (e.get("price_paid") or 0) + (e.get("fees") or 0), 2)


_STOP = {"inc", "llc", "corp", "co", "ltd", "the", "and", "private", "cost", "company", "holdings", "equity", "shares", "stock"}


def _tokens(name):
    return {w for w in re.findall(r"[a-z0-9]+", str(name or "").lower()) if len(w) >= 3 and w not in _STOP}


def similar_names(a, b):
    """True when two account/company names look like the same thing: one contains the other, or they share at least two distinctive words that make up half of the shorter name."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if ta <= tb or tb <= ta:
        return True
    common = ta & tb
    return len(common) >= 2 and len(common) >= 0.5 * min(len(ta), len(tb))


def parse_submissions(sub, cik):
    """EDGAR submissions JSON -> the watched filings, newest first: [{form, date, acc, url, meaning, why}]."""
    recent = ((sub or {}).get("filings") or {}).get("recent") or {}
    forms, dates, accs = recent.get("form") or [], recent.get("filingDate") or [], recent.get("accessionNumber") or []
    out = []
    for i, f in enumerate(forms):
        if f not in WATCH_FORMS or i >= len(accs) or not accs[i]:
            continue
        acc = accs[i]
        try:
            ci = int(cik)
        except (TypeError, ValueError):
            continue
        out.append({"form": f, "date": dates[i] if i < len(dates) else "", "acc": acc,
                    "url": f"https://www.sec.gov/Archives/edgar/data/{ci}/{acc.replace('-', '')}/{acc}-index.htm",
                    "meaning": FORMS[f][0], "why": FORMS[f][1]})
    out.sort(key=lambda r: r["date"], reverse=True)
    return out


def apply_check(entry, filings, today=None):
    """Fold a fresh filing list into the entry. -> (entry, [newly found filings]).
    The FIRST check of an issuer only records what already exists (nothing is new); afterwards a watched form not seen before is new until a person reviews it."""
    e = dict(entry)
    seen = set(e.get("seen") or [])
    fresh = [f for f in filings if f["acc"] not in seen]
    if not e.get("baselined"):
        e["baselined"] = True
        fresh_new = []
    else:
        fresh_new = fresh
    e["seen"] = sorted(seen | {f["acc"] for f in filings})
    if fresh_new:
        e["new"] = (fresh_new + list(e.get("new") or []))[:MAX_NEW]
    e["filings"] = filings[:KEEP_FILINGS]
    e["last_checked"] = (today or datetime.datetime.utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")
    e["last_error"] = None
    return e, fresh_new


def mark_reviewed(entry):
    e = dict(entry)
    e["new"] = []
    return e


def public(e):
    """The entry as the page and the chat tool see it."""
    new_accs = {f["acc"] for f in e.get("new") or []}
    return {"id": e["id"], "name": e["name"], "shares": e["shares"], "price_paid": e["price_paid"], "fees": e.get("fees") or 0.0,
            "cost": cost(e), "carry": e.get("carry", True), "platform": e.get("platform") or "", "account": e.get("account") or "", "notes": e.get("notes") or "",
            "cik": e.get("cik") or "", "issuer": e.get("issuer") or "", "added": e.get("added"),
            "last_checked": e.get("last_checked"), "last_error": e.get("last_error"),
            "filings": [dict(f, new=f["acc"] in new_accs) for f in e.get("filings") or []],
            "new_count": len(e.get("new") or []), "valuation": "at cost"}


def summary(entries):
    pub = [public(e) for e in entries or []]
    return {"entries": pub, "count": len(pub), "total_cost": round(sum(p["cost"] for p in pub if p["carry"]), 2),
            "new_filings": sum(p["new_count"] for p in pub),
            "basis": "Carried at cost (shares x price paid + fees). A new offering price is not a market value, so it is shown but never applied."}


def facts_text(summ):
    """Plain app-written lines for the chat tool answer."""
    lines = []
    for p in (summ or {}).get("entries") or []:
        head = (f"- {p['name']}: {p['shares']:g} shares at ${p['price_paid']:g} each (cost ${p['cost']:,.2f}, carried at cost; no market price exists"
                + ("" if p["carry"] else "; the money is counted in the provider's own account, so this entry only watches filings and adds nothing to net worth") + ")")
        if p["platform"]:
            head += f", bought through {p['platform']}"
        lines.append(head + ".")
        if not p["cik"]:
            lines.append("  No SEC issuer is linked yet, so no filings are being watched.")
            continue
        lines.append(f"  Watching SEC filings for {p['issuer'] or p['name']} (CIK {p['cik']}); last checked {p['last_checked'] or 'never'}"
                     + (f"; last check failed: {p['last_error']}" if p["last_error"] else "") + ".")
        for f in p["filings"][:6]:
            lines.append(f"  {'NEW ' if f['new'] else ''}{f['date']} Form {f['form']}: {f['meaning']} ({f['why']}) {f['url']}")
    return "\n".join(lines)
