# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Jason Bentley
"""Private holdings (a crowdfunding / Regulation A+ stake): carried at cost, kept out of every trading engine, SEC filing watch with a first-check baseline,
admin-only writes, reminders (push + e-mail) on a new filing, a chat tool that never invents a value."""
import asyncio, glob, os, re, sys, tempfile, unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
_TMP = tempfile.mkdtemp(prefix="priv-test-")
for _f in glob.glob(os.path.join(_HERE, "*.py")):
    if os.path.basename(_f).startswith("test_"):
        continue
    with open(_f) as _fh:
        for _m in re.finditer(r'environ\.get\(\s*"([A-Z_0-9]+)"\s*,\s*"(/data[^"]*)"', _fh.read()):
            os.environ.setdefault(_m.group(1), os.path.join(_TMP, _m.group(2)[len("/data"):].lstrip("/")))
os.environ.setdefault("INTERNAL_SCHEDULER", "0")
sys.path.insert(0, _HERE)
import private_holdings as ph  # noqa: E402

SUB = {"name": "EXAMPLE ROCKET HOLDINGS INC", "filings": {"recent": {
    "form": ["253G2", "1-SA", "CORRESP", "1-K", "UPLOAD"], "filingDate": ["2026-09-29", "2026-05-06", "2026-04-30", "2026-04-30", "2026-04-01"],
    "accessionNumber": ["0001-26-000003", "0001-26-000002", "0001-26-000009", "0001-26-000001", "0001-26-000008"]}}}
BODY = {"name": "Example Rocket (private)", "shares": "137", "price_paid": "2.5", "fees": "", "platform": "Example Platform", "cik": "424242"}


class Pure(unittest.TestCase):
    def test_validate_cost_and_errors(self):
        e, errs = ph.validate(BODY)
        self.assertEqual(errs, [])
        self.assertEqual(ph.cost(e), 342.5)                       # 137 x 2.5
        self.assertEqual(e["cik"], "0000424242")
        e2, _ = ph.validate(dict(BODY, fees="9.99"))
        self.assertEqual(ph.cost(e2), 352.49)
        for bad in (dict(BODY, name=""), dict(BODY, shares="0"), dict(BODY, shares="x"), dict(BODY, price_paid="-1"), dict(BODY, fees="-2"), dict(BODY, cik="12345678901")):
            self.assertIsNone(ph.validate(bad)[0])

    def test_only_watched_forms_newest_first_with_links_and_meaning(self):
        f = ph.parse_submissions(SUB, "0000424242")
        self.assertEqual([x["form"] for x in f], ["253G2", "1-SA", "1-K"])      # CORRESP and UPLOAD are noise
        self.assertEqual(f[0]["url"], "https://www.sec.gov/Archives/edgar/data/424242/000126000003/0001-26-000003-index.htm")
        self.assertIn("price per share", f[0]["why"])

    def test_first_check_alerts_on_nothing_then_only_later_filings_are_new(self):
        e, _ = ph.validate(BODY)
        f = ph.parse_submissions(SUB, e["cik"])
        e1, new1 = ph.apply_check(e, f)
        self.assertEqual((new1, e1["new"], e1["baselined"]), ([], [], True))
        self.assertEqual(len(e1["filings"]), 3)
        again, new_again = ph.apply_check(e1, f)
        self.assertEqual(new_again, [])                                          # nothing changed, nothing alerts
        later = dict(SUB, filings={"recent": {"form": ["1-U"] + SUB["filings"]["recent"]["form"], "filingDate": ["2026-12-10"] + SUB["filings"]["recent"]["filingDate"],
                                              "accessionNumber": ["0001-26-000099"] + SUB["filings"]["recent"]["accessionNumber"]}})
        e3, new3 = ph.apply_check(again, ph.parse_submissions(later, e["cik"]))
        self.assertEqual([x["form"] for x in new3], ["1-U"])
        self.assertEqual(ph.public(e3)["new_count"], 1)
        self.assertTrue(ph.public(e3)["filings"][0]["new"])
        self.assertEqual(ph.public(ph.mark_reviewed(e3))["new_count"], 0)

    def test_changing_the_issuer_restarts_the_baseline(self):
        e, _ = ph.validate(BODY)
        e, _ = ph.apply_check(e, ph.parse_submissions(SUB, e["cik"]))
        other, _ = ph.validate(dict(BODY, cik="42"), e)
        self.assertFalse(other["baselined"])
        self.assertEqual(other["seen"], [])

    def test_similar_names(self):
        self.assertTrue(ph.similar_names("Example Rocket (private)", "Rocket Example (Example Rocket Holdings)"))
        self.assertTrue(ph.similar_names("Acme Widgets", "Acme Widgets Inc"))
        self.assertFalse(ph.similar_names("Everyday Checking (...3913)", "Example Rocket (private)"))
        self.assertFalse(ph.similar_names("", "Example Rocket"))

    def test_facts_text_says_at_cost_and_has_no_value_estimate(self):
        e, _ = ph.validate(BODY)
        e, _ = ph.apply_check(e, ph.parse_submissions(SUB, e["cik"]))
        t = ph.facts_text(ph.summary([e]))
        self.assertIn("carried at cost", t)
        self.assertIn("no market price exists", t)
        self.assertIn("Form 253G2", t)
        self.assertNotRegex(t.lower(), r"worth|return of|gain of")


try:
    import app
except Exception:
    app = None


class Req:
    def __init__(self, uid, body=None):
        self.session = {"uid": uid}
        self._b = body
        self.headers, self.client = {}, None

    async def json(self):
        return self._b


@unittest.skipIf(app is None, "app not importable")
class Wiring(unittest.TestCase):
    def setUp(self):
        self.file = os.path.join(_TMP, "ph-%d.json" % id(self))
        self.p = [mock.patch.object(app, "PRIVATE_FILE", self.file), mock.patch.object(app.audit, "emit"),
                  mock.patch.object(app.edgar, "submissions", return_value=SUB),
                  mock.patch.object(app.auth, "get_user_by_id", side_effect=lambda uid: {"id": uid, "role": "admin" if uid == "a" else "viewer"} if uid else None),
                  mock.patch.object(app.auth, "is_admin", side_effect=lambda u: u.get("role") == "admin")]
        for x in self.p:
            x.start()
        self.notes = mock.patch.object(app.notifications, "notify_reminder").start()

    def tearDown(self):
        mock.patch.stopall()

    def add(self):
        return asyncio.run(app.post_private_holdings(Req("a", dict(BODY))))

    def test_viewers_cannot_write_or_search_or_check(self):
        self.assertEqual(asyncio.run(app.post_private_holdings(Req("v", dict(BODY)))).status_code, 403)
        self.assertEqual(asyncio.run(app.post_private_holdings_search(Req("v", {"q": "acme"}))).status_code, 403)
        self.assertEqual(asyncio.run(app.delete_private_holding("x", Req("v"))).status_code, 403)
        self.assertEqual(app.post_private_holding_check("x", Req("v")).status_code, 403)
        self.assertEqual(app.post_private_holding_reviewed("x", Req("v")).status_code, 403)
        self.assertEqual(app.get_private_holdings_ep()["count"], 0)             # reading is open to signed-in accounts

    def test_add_links_the_issuer_baselines_and_audits_without_amounts(self):
        r = self.add()
        self.assertTrue(r["ok"])
        self.assertEqual(r["entry"]["cost"], 342.5)
        self.assertEqual(r["entry"]["new_count"], 0)
        self.assertEqual(len(r["entry"]["filings"]), 3)
        detail = app.audit.emit.call_args.kwargs["detail"]
        self.assertEqual(set(detail), {"id", "linked_issuer", "edited"})        # an id and flags: no amounts, no shares
        self.assertFalse(any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in detail.values()))

    def test_net_worth_carries_it_at_cost_and_it_is_not_a_tax_bucket(self):
        self.add()
        d = app._apply_private_holdings({"accounts": [{"name": "Checking", "type": "Cash", "balance": 5000.0, "is_asset": True, "include_nw": True}],
                                         "net_worth": 5000.0, "total_assets": 5000.0, "total_liabilities": 0.0})
        self.assertEqual(d["net_worth"], 5342.5)
        self.assertEqual(d["total_assets"], 5342.5)
        acct = [a for a in d["accounts"] if a.get("private")][0]
        self.assertEqual((acct["type"], acct["balance"], acct["holdings_count"]), ("Private holding", 342.5, 0))
        self.assertEqual(app._account_tax_status("Example IRA Rocket (private, at cost)", "Private holding"), "na")     # even a name with 'IRA' is not an IRA
        self.assertEqual(d["private_holdings"]["total_cost"], 342.5)

    def test_carry_off_adds_nothing_to_net_worth_but_still_watches_filings(self):
        r = asyncio.run(app.post_private_holdings(Req("a", dict(BODY, carry=False))))
        self.assertFalse(r["entry"]["carry"])
        self.assertEqual(len(r["entry"]["filings"]), 3)
        d = app._apply_private_holdings({"accounts": [{"name": "Example Rocket Equity", "type": "Equity", "balance": 342.5, "is_asset": True, "include_nw": True}],
                                         "net_worth": 342.5, "total_assets": 342.5, "total_liabilities": 0.0})
        self.assertEqual(d["net_worth"], 342.5)                                  # not counted twice
        self.assertFalse([a for a in d["accounts"] if a.get("private")])
        self.assertEqual(d["private_holdings"]["total_cost"], 0)
        self.assertEqual(d["private_holdings"]["possible_overlap"], [])         # no warning once it is switched off
        self.assertIn("adds nothing to net worth", app.get_private_holdings()["facts"])

    def test_default_is_to_count_it_and_a_reordered_name_is_still_caught_as_overlap(self):
        self.add()
        d = app._apply_private_holdings({"accounts": [{"name": "Rocket Example (Example Rocket Holdings)", "type": "Equity", "balance": 342.5, "is_asset": True, "include_nw": True}],
                                         "net_worth": 342.5, "total_assets": 342.5, "total_liabilities": 0.0})
        self.assertEqual(d["private_holdings"]["possible_overlap"], ["Example Rocket (private)"])

    def test_a_similar_synced_account_is_reported_as_possible_double_counting(self):
        self.add()
        d = app._apply_private_holdings({"accounts": [{"name": "Example Rocket (private)", "type": "Other", "balance": 1000.0, "is_asset": True, "include_nw": True}],
                                         "net_worth": 1000.0, "total_assets": 1000.0, "total_liabilities": 0.0})
        self.assertEqual(d["private_holdings"]["possible_overlap"], ["Example Rocket (private)"])

    def test_the_job_baselines_then_notifies_once_for_a_new_filing_without_figures(self):
        self.add()
        self.assertEqual(app._do_private_filings(), {"checked": 1, "new": 0})
        self.notes.assert_not_called()
        newer = dict(SUB, filings={"recent": {"form": ["1-U"] + SUB["filings"]["recent"]["form"], "filingDate": ["2026-12-10"] + SUB["filings"]["recent"]["filingDate"],
                                              "accessionNumber": ["0001-26-000099"] + SUB["filings"]["recent"]["accessionNumber"]}})
        with mock.patch.object(app.edgar, "submissions", return_value=newer):
            self.assertEqual(app._do_private_filings(), {"checked": 1, "new": 1})
            self.assertEqual(self.notes.call_count, 1)
            title, body = self.notes.call_args.args
            self.assertIn("1-U", body)
            self.assertNotRegex(title + body, r"\$|137|2\.5")
            self.assertEqual(app._do_private_filings(), {"checked": 1, "new": 0})      # already seen: no second alert
        self.assertEqual(app.get_private_holdings_ep()["new_filings"], 1)
        pid = app.get_private_holdings_ep()["entries"][0]["id"]
        self.assertEqual(app.post_private_holding_reviewed(pid, Req("a"))["entry"]["new_count"], 0)

    def test_a_sec_failure_is_recorded_and_keeps_the_old_state(self):
        self.add()
        with mock.patch.object(app.edgar, "submissions", side_effect=RuntimeError("boom")):
            self.assertEqual(app._do_private_filings()["new"], 0)
        e = app.get_private_holdings_ep()["entries"][0]
        self.assertIn("could not read the SEC record", e["last_error"])
        self.assertEqual(len(e["filings"]), 3)

    def test_chat_tool_is_registered_and_never_offers_a_value(self):
        self.add()
        out = app.get_private_holdings()
        self.assertIn("carried at cost", out["facts"])
        self.assertIn("never estimate a value", out["how_to_answer"].lower())
        self.assertIn("HOLDINGS > PRIVATE HOLDINGS", out["how_to_answer"])
        src = open(os.path.join(_HERE, "app.py"), encoding="utf-8").read()
        self.assertIn('if name == "get_private_holdings":', src)
        self.assertIn('"name": "get_private_holdings"', src)

    def test_the_job_and_page_are_wired(self):
        self.assertIn("private_filings", app._JOB_KINDS)
        self.assertIn("private_filings", app._SCHEDULE_DEFAULTS)
        self.assertIn("private_filings", app._SCHEDULE_ORDER)
        html = open(os.path.join(_HERE, "static", "index.html"), encoding="utf-8").read()
        for need in ("PRIVATE HOLDINGS · NO MARKET PRICE", "FIND ON SEC EDGAR", "MARK REVIEWED", "wrap.appendChild(privatePanel())", "cat:'PRIVATE HOLDING'", "/api/run-private-filings"):
            self.assertIn(need, html)


if __name__ == "__main__":
    unittest.main()
