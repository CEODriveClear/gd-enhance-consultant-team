"""Tracking core: tokens, instrumentation, bot rules, recording, caches, retention."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hmac
import re
import time
import unittest

from desk import Desk, Settings
from providers import Providers
import tracking
from tracking import HONEYPOT_IDX, Tracker, classify

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
GMAIL_PROXY = "Mozilla/5.0 (Windows NT 5.1; rv:11.0) Gecko Firefox/11.0 (via ggpht.com GoogleImageProxy)"
T0 = 1_800_000_000

HTML = """<html><head><title>x</title><link rel="stylesheet" href="https://cdn.example.com/a.css"></head>
<body>
<p>Hi! <a class="btn" href="https://acme.test/book?a=1&amp;b=2" target="_blank">Book <b>a</b>  call</a></p>
<p><a href="https://acme.test/book?a=1&amp;b=2">same again</a></p>
<p><a href='https://other.test/x'>single quoted</a></p>
<p><a href="mailto:me@acme.test">mail</a> <a href="tel:+15555550100">call</a> <a href="#top">top</a></p>
<p><a href="https://desk.test/unsubscribe/7-abc">Unsubscribe</a></p>
<!-- <a href="https://hidden.test/">comment</a> -->
</body></html>"""
TEXT = ("Hello\nBook here: https://acme.test/book?a=1&b=2.\nAlso (https://third.test/y) ok\n"
        "Unsubscribe: https://desk.test/unsubscribe/7-abc\n")
UNSUB = "https://desk.test/unsubscribe/7-abc"


class TrackingBase(unittest.TestCase):
    env = {}

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings({"APP_DB": str(Path(tmp.name) / "crm.sqlite3"), "ADMIN_PASSWORD": "x" * 32,
                                  "PUBLIC_URL": "https://desk.test", **self.env})
        self.desk = Desk(self.settings, Providers(self.settings))
        self.t = self.desk.tracking
        with self.desk.db(True) as db:
            db.execute("INSERT INTO contacts(id,channel,address,name,opted_in,consent_source,consent_at) "
                       "VALUES (1,'email','a@acme.test','Alice',1,'form','2026-01-01')")
            db.execute("INSERT INTO campaigns(id,request_id,name,channel,subject,body,followup,delay_hours,"
                       "auto_reply,auto_payment,created) VALUES (5,'r','C','email','s','b','f',24,0,0,1)")

    def message(self, mid=1, sent_at=T0, **extra):
        cols = {"id": mid, "contact_id": 1, "campaign_id": 5, "kind": "initial", "body": "b", "status": "accepted",
                "due": sent_at, "created": sent_at, "updated": sent_at, "send_attempted": sent_at,
                "step": 1, "variant": "B", **extra}
        with self.desk.db(True) as db:
            db.execute(f"INSERT INTO messages({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       tuple(cols.values()))
        return f"m{mid}"

    def links(self, ref):
        with self.desk.db() as db:
            return {r["idx"]: (r["url"], r["label"])
                    for r in db.execute("SELECT * FROM email_links WHERE ref=?", (ref,))}

    def events(self, ref=None):
        with self.desk.db() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM email_events WHERE (?1 IS NULL OR ref=?1) ORDER BY id", (ref,))]

    def msg(self, mid):
        with self.desk.db() as db:
            return dict(db.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone())

    def hit(self, kind, ref, idx=None, *, ua=CHROME, ip="203.0.113.9", at=T0 + 3600, method="GET"):
        token = self.token(kind, ref, idx)
        return self.t.record(kind, token, method=method, user_agent=ua, ip=ip, at=at)

    def token(self, kind, ref, idx=None):
        if kind == "open":
            return self.t.open_url(ref).rsplit("/", 1)[1].removesuffix(".gif")
        return self.t.click_url(ref, idx).rsplit("/", 1)[1]

    def tracked_idx(self, html, ref):
        return [int(i) for i in re.findall(rf"/t/c/{ref}\.(\d+)\.", html)]


class TokenTests(TrackingBase):
    def test_open_and_click_tokens_round_trip(self):
        ref = self.message()
        self.assertTrue(self.t.open_url(ref).startswith(f"https://desk.test/t/o/{ref}."))
        self.assertTrue(self.t.open_url(ref).endswith(".gif"))
        self.assertTrue(re.fullmatch(rf"https://desk.test/t/o/{ref}\.[0-9a-f]{{32}}\.gif", self.t.open_url(ref)))
        self.assertTrue(re.fullmatch(rf"https://desk.test/t/c/{ref}\.2\.[0-9a-f]{{32}}", self.t.click_url(ref, 2)))
        self.t.instrument(ref, '<a href="https://x.test/">x</a>', "")
        self.assertEqual(self.hit("open", ref), "")
        self.assertEqual(self.hit("click", ref, 0), "https://x.test/")

    def test_tampered_tokens_are_rejected_and_record_nothing(self):
        ref = self.message()
        self.t.instrument(ref, '<a href="https://x.test/">x</a>', "")
        good_open, good_click = self.token("open", ref), self.token("click", ref, 0)
        flip = lambda tok: tok[:-1] + ("0" if tok[-1] != "0" else "1")  # noqa: E731
        other = self.message(2)
        bad = [
            ("open", flip(good_open)), ("open", good_open.replace(ref, other)), ("open", ref), ("open", ""),
            ("open", good_open + ".x"), ("open", "m1.zz"), ("open", good_click),
            ("click", flip(good_click)), ("click", good_click.replace(".0.", ".1.")),
            ("click", good_click.replace(ref, other)), ("click", good_click.replace(".0.", ".00.")),
            ("click", ref + ".0"), ("click", ""), ("click", "../etc"), ("click", good_open),
            ("view", good_open), ("click", None),
        ]
        for kind, token in bad:
            with self.subTest(kind=kind, token=token):
                self.assertIsNone(self.t.record(kind, token, method="GET", user_agent=CHROME, ip="1.1.1.1", at=T0 + 999))
        self.assertEqual(self.events(), [])

    def test_valid_signature_but_unknown_link_is_404_not_redirect(self):
        ref = self.message()
        self.assertIsNone(self.hit("click", ref, 7))       # nothing stored for idx 7
        self.assertEqual(self.events(), [])

    def test_token_signed_for_another_key_is_rejected(self):
        ref = self.message()
        self.t.instrument(ref, '<a href="https://x.test/">x</a>', "")
        forged = hmac.digest(b"not-the-key", f"c:{ref}:0".encode(), "sha256").hex()[:32]
        self.assertIsNone(self.t.record("click", f"{ref}.0.{forged}", method="GET", user_agent=CHROME, ip="1.1.1.1"))

    def test_key_is_created_once_and_survives_restart(self):
        ref = self.message()
        url = self.t.open_url(ref)
        again = Tracker(self.desk)
        self.assertEqual(again.open_url(ref), url)
        with self.desk.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tracking_state").fetchone()[0], 1)

    def test_tracking_base_url_override(self):
        self.settings.tracking_base_url = "https://t.example.com"
        self.assertTrue(self.t.open_url("m1").startswith("https://t.example.com/t/o/m1."))


class InstrumentTests(TrackingBase):
    def test_rewrites_links_keeps_everything_else(self):
        ref = self.message()
        html, _ = self.t.instrument(ref, HTML, "", unsubscribe_url=UNSUB)
        self.assertEqual(self.tracked_idx(html, ref), [0, 1, 2, HONEYPOT_IDX])
        # Untouched: unsubscribe, mailto, tel, anchor, <head> link, commented-out link.
        for keep in (f'href="{UNSUB}"', 'href="mailto:me@acme.test"', 'href="tel:+15555550100"', 'href="#top"',
                     'href="https://cdn.example.com/a.css"', '<a href="https://hidden.test/">comment</a>'):
            self.assertIn(keep, html)
        # Other attributes and anchor text preserved exactly; quote style preserved.
        self.assertRegex(html, r'<a class="btn" href="https://desk.test/t/c/m1\.0\.[0-9a-f]{32}" target="_blank">'
                               r'Book <b>a</b>  call</a>')
        self.assertRegex(html, r"<a href='https://desk\.test/t/c/m1\.2\.[0-9a-f]{32}'>single quoted</a>")
        # Same URL twice -> two indexes; originals and labels stored (entities decoded, label trimmed).
        links = self.links(ref)
        self.assertEqual(links[0], ("https://acme.test/book?a=1&b=2", "Book a call"))
        self.assertEqual(links[1], ("https://acme.test/book?a=1&b=2", "same again"))
        self.assertEqual(links[2], ("https://other.test/x", "single quoted"))
        self.assertEqual(sorted(links), [0, 1, 2, HONEYPOT_IDX])

    def test_pixel_and_honeypot_go_before_body_end(self):
        ref = self.message()
        html, _ = self.t.instrument(ref, HTML, "", unsubscribe_url=UNSUB)
        self.assertEqual(html.count("/t/o/"), 1)
        self.assertRegex(html, rf'<img src="https://desk.test/t/o/{ref}\.[0-9a-f]{{32}}\.gif" width="1" height="1"')
        tail = html[html.index("<!-- <a href"):]
        self.assertLess(tail.index(f"/t/c/{ref}.{HONEYPOT_IDX}."), tail.index("/t/o/"))
        self.assertLess(tail.index("/t/o/"), tail.index("</body>"))
        self.assertIn('style="display:none!important;max-height:0;overflow:hidden" aria-hidden="true" tabindex="-1"></a>', html)

    def test_no_body_tag_appends_and_uppercase_body_is_found(self):
        ref = self.message()
        html, _ = self.t.instrument(ref, "<p><a href='https://x.test/'>x</a></p>", "")
        self.assertTrue(html.endswith(">") and "/t/o/" in html.split("</p>")[1])
        html2, _ = self.t.instrument(self.message(2), "<P>hi</P></BODY>", "")
        self.assertTrue(html2.endswith("</BODY>"))
        self.assertIn("/t/o/", html2.split("</BODY>")[0][-200:])

    def test_idempotent(self):
        ref = self.message()
        once = self.t.instrument(ref, HTML, TEXT, unsubscribe_url=UNSUB)
        links = self.links(ref)
        twice = self.t.instrument(ref, *once, unsubscribe_url=UNSUB)
        self.assertEqual(twice, once)
        self.assertEqual(self.links(ref), links)

    def test_instrumenting_raw_content_again_is_stable(self):
        ref = self.message()
        a = self.t.instrument(ref, HTML, TEXT, unsubscribe_url=UNSUB)
        b = self.t.instrument(ref, HTML, TEXT, unsubscribe_url=UNSUB)
        self.assertEqual(a, b)
        self.assertEqual(len(self.links(ref)), 5)

    def test_plain_text_uses_same_idx_and_skips_unsubscribe_line(self):
        ref = self.message()
        html, text = self.t.instrument(ref, HTML, TEXT, unsubscribe_url=UNSUB)
        lines = text.splitlines()
        self.assertRegex(lines[1], rf"^Book here: https://desk\.test/t/c/{ref}\.0\.[0-9a-f]{{32}}\.$")   # idx 0, '.' kept
        self.assertRegex(lines[2], rf"^Also \(https://desk\.test/t/c/{ref}\.3\.[0-9a-f]{{32}}\) ok$")     # new link -> idx 3
        self.assertEqual(lines[3], f"Unsubscribe: {UNSUB}")
        self.assertEqual(self.links(ref)[3][0], "https://third.test/y")
        self.assertEqual(self.tracked_idx(html, ref), [0, 1, 2, HONEYPOT_IDX])

    def test_text_only_message(self):
        ref = self.message()
        html, text = self.t.instrument(ref, "", "see https://x.test/a and https://x.test/a\n", unsubscribe_url="")
        self.assertEqual(html, "")
        self.assertEqual(self.tracked_idx(text, ref), [0, 1])
        self.assertNotIn(HONEYPOT_IDX, self.links(ref))

    def test_unsubscribe_path_on_own_host_is_never_tracked_even_if_url_differs(self):
        ref = self.message()
        html, _ = self.t.instrument(ref, '<a href="https://desk.test/unsubscribe/9-zzz">u</a>', "")
        self.assertIn('href="https://desk.test/unsubscribe/9-zzz"', html)
        self.assertEqual(self.tracked_idx(html, ref), [HONEYPOT_IDX])

    def test_switches_and_empty_input(self):
        ref = self.message()
        no_click, _ = self.t.instrument(ref, HTML, TEXT, clicks=False)
        self.assertIn('href="https://acme.test/book?a=1&amp;b=2"', no_click)
        self.assertNotIn("/t/c/", no_click)
        self.assertIn("/t/o/", no_click)
        no_open, text = self.t.instrument(ref, HTML, TEXT, opens=False, unsubscribe_url=UNSUB)
        self.assertNotIn("/t/o/", no_open)
        self.assertIn("/t/c/", no_open)
        self.assertEqual(self.t.instrument(ref, HTML, TEXT, opens=False, clicks=False), (HTML, TEXT))
        self.assertEqual(self.t.instrument(ref, "", ""), ("", ""))

    def test_link_without_href_or_with_data_href_untouched(self):
        ref = self.message()
        html, _ = self.t.instrument(ref, '<a name="x" data-href="https://x.test/">n</a><a>bare</a>', "")
        self.assertIn('<a name="x" data-href="https://x.test/">n</a><a>bare</a>', html)

    def test_invalid_ref_rejected(self):
        with self.assertRaises(ValueError):
            self.t.instrument("123", HTML, "")

    def test_instrument_inside_an_open_write_transaction(self):
        ref = self.message()
        with self.desk.db(True) as db:
            html, _ = self.t.instrument(ref, HTML, "", db=db, unsubscribe_url=UNSUB)
        self.assertEqual(len(self.links(ref)), 4)
        self.assertIn("/t/c/", html)


class ClassifyTests(unittest.TestCase):
    def test_head_is_bot(self):
        for kind in ("open", "click"):
            self.assertEqual(classify(kind, method="HEAD", user_agent=CHROME)[:2], ("bot", "head"))

    def test_empty_ua_and_scanner_list_are_bots(self):
        uas = ["", "   ", "Barracuda Networks", "Mimecast Service Checks", "Proofpoint URL Defense",
               "Symantec MessageLabs", "Microsoft Defender for Office 365", "Mozilla/5.0 (compatible; ATP)",
               "Microsoft SafeLinks Protection", "Cisco IronPort", "FireEye", "Trend Micro Deep Discovery",
               "python-requests/2.31", "curl/8.4", "Go-http-client/2.0", "Java/17.0.1",
               "Mozilla/5.0 HeadlessChrome/120", "Googlebot/2.1", "SomeBot/1.0", "web crawler", "Spider 1.0"]
        for ua in uas:
            for kind in ("open", "click"):
                with self.subTest(ua=ua, kind=kind):
                    self.assertEqual(classify(kind, user_agent=ua)[:2], ("bot", "scanner_ua"))

    def test_apple_mpp_open_is_proxy_but_click_is_scanner(self):
        self.assertEqual(classify("open", user_agent="Mozilla/5.0"), ("proxy", "apple_mpp", "apple_mail"))
        self.assertEqual(classify("click", user_agent="Mozilla/5.0")[:2], ("bot", "scanner_ua"))

    def test_real_image_proxies_and_browsers_are_human(self):
        for ua in (GMAIL_PROXY, CHROME, "YahooMailProxy; https://help.yahoo.com/kb/yahoo-mail-proxy-SLN28749.html",
                   "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
                   "Microsoft Office/16.0 (Windows NT 10.0; Microsoft Outlook 16.0)",
                   "Mozilla/5.0 (Linux; Android 12; CUBOT P50) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"):
            with self.subTest(ua=ua):
                self.assertEqual(classify("open", user_agent=ua)[0], "human")
        self.assertEqual(classify("open", user_agent=GMAIL_PROXY)[2], "gmail_proxy")
        self.assertEqual(classify("open", user_agent=CHROME)[2], "browser")

    def test_external_webhook_without_ua_is_human(self):
        self.assertEqual(classify("open", user_agent="", external=True)[0], "human")


class RecordRuleTests(TrackingBase):
    def setUp(self):
        super().setUp()
        self.ref = self.message(sent_at=T0)
        self.t.instrument(self.ref, HTML, "", unsubscribe_url=UNSUB)

    def last(self):
        return self.events(self.ref)[-1]

    def test_human_open_and_click_are_logged_with_context(self):
        self.assertEqual(self.hit("open", self.ref), "")
        self.assertEqual(self.hit("click", self.ref, 2, at=T0 + 7200, ip="198.51.100.4"), "https://other.test/x")
        opened, clicked = self.events(self.ref)
        self.assertEqual((opened["kind"], opened["agent"], opened["link_idx"]), ("open", "human", None))
        self.assertEqual((clicked["kind"], clicked["agent"], clicked["link_idx"]), ("click", "human", 2))
        for ev in (opened, clicked):
            self.assertEqual((ev["message_id"], ev["contact_id"], ev["campaign_id"], ev["step"], ev["variant"]),
                             (1, 1, 5, 1, "B"))
        self.assertEqual(clicked["ua_class"], "browser")

    def test_raw_ip_is_never_stored(self):
        self.hit("open", self.ref, ip="203.0.113.77")
        row = self.last()
        self.assertTrue(re.fullmatch(r"[0-9a-f]{16}", row["ip_hash"]))
        with self.desk.db() as db:
            dump = " ".join(str(v) for r in db.execute("SELECT * FROM email_events") for v in tuple(r))
        self.assertNotIn("203.0.113.77", dump)

    def test_ip_hash_rotates_daily_and_differs_per_ip(self):
        self.hit("open", self.ref, ip="203.0.113.1", at=T0 + 3600)
        self.hit("open", self.ref, ip="203.0.113.2", at=T0 + 3600)
        self.hit("open", self.ref, ip="203.0.113.1", at=T0 + 3600 + 86400)
        a, b, c = [e["ip_hash"] for e in self.events(self.ref)]
        self.assertEqual(len({a, b, c}), 3)

    def test_head_request_redirects_but_counts_as_bot(self):
        self.assertEqual(self.hit("click", self.ref, 0, method="HEAD"), "https://acme.test/book?a=1&b=2")
        self.assertEqual((self.last()["agent"], self.last()["agent_reason"]), ("bot", "head"))
        self.assertIsNone(self.msg(1)["clicked"])

    def test_scanner_ua(self):
        self.hit("click", self.ref, 0, ua="Mimecast Service Checks")
        self.assertEqual((self.last()["agent"], self.last()["agent_reason"]), ("bot", "scanner_ua"))
        self.hit("open", self.ref, ua="", ip="9.9.9.9")
        self.assertEqual((self.last()["agent"], self.last()["agent_reason"]), ("bot", "scanner_ua"))

    def test_apple_mpp_open_is_proxy_and_not_human(self):
        self.hit("open", self.ref, ua="Mozilla/5.0")
        self.assertEqual((self.last()["agent"], self.last()["agent_reason"], self.last()["ua_class"]),
                         ("proxy", "apple_mpp", "apple_mail"))
        self.assertIsNone(self.msg(1)["opened"])

    def test_google_image_proxy_open_is_human(self):
        self.hit("open", self.ref, ua=GMAIL_PROXY)
        self.assertEqual((self.last()["agent"], self.last()["ua_class"]), ("human", "gmail_proxy"))
        self.assertEqual(self.msg(1)["opened"], T0 + 3600)

    def test_click_within_10s_of_send_is_too_fast(self):
        self.hit("click", self.ref, 0, at=T0 + 9)
        self.assertEqual((self.last()["agent"], self.last()["agent_reason"]), ("bot", "too_fast"))
        self.hit("click", self.ref, 1, at=T0 + 10, ip="1.2.3.4")
        self.assertEqual(self.last()["agent"], "human")
        self.assertEqual(self.msg(1)["clicked"], T0 + 10)

    def test_open_within_10s_is_not_too_fast(self):
        self.hit("open", self.ref, at=T0 + 2)
        self.assertEqual(self.last()["agent"], "human")

    def test_burst_of_three_links_in_two_seconds_flags_all(self):
        at = T0 + 600
        for idx, ip in ((0, "a"), (1, "b"), (2, "c")):
            self.hit("click", self.ref, idx, at=at, ip=ip)
        clicks = self.events(self.ref)
        self.assertEqual([(e["agent"], e["agent_reason"]) for e in clicks], [("bot", "burst")] * 3)
        self.assertIsNone(self.msg(1)["clicked"])
        self.assertIsNone(self.msg(1)["opened"])

    def test_two_links_in_two_seconds_or_three_spread_out_are_human(self):
        self.hit("click", self.ref, 0, at=T0 + 600)
        self.hit("click", self.ref, 1, at=T0 + 601)
        self.hit("click", self.ref, 2, at=T0 + 604)
        self.assertEqual({e["agent"] for e in self.events(self.ref)}, {"human"})

    def test_same_link_three_times_is_not_a_burst(self):
        for ip in "abc":
            self.hit("click", self.ref, 0, at=T0 + 600, ip=ip)
        self.assertEqual({e["agent"] for e in self.events(self.ref)}, {"human"})

    def test_burst_downgrades_cache_set_by_first_click(self):
        self.hit("click", self.ref, 0, at=T0 + 600, ip="a")
        self.assertEqual(self.msg(1)["clicked"], T0 + 600)
        self.hit("click", self.ref, 1, at=T0 + 601, ip="b")
        self.hit("click", self.ref, 2, at=T0 + 601, ip="c")
        self.assertIsNone(self.msg(1)["clicked"])
        self.assertIsNone(self.msg(1)["opened"])

    def test_burst_keeps_cache_from_earlier_genuine_open(self):
        self.hit("open", self.ref, at=T0 + 100)
        for idx, ip in ((0, "a"), (1, "b"), (2, "c")):
            self.hit("click", self.ref, idx, at=T0 + 600, ip=ip)
        self.assertEqual(self.msg(1)["opened"], T0 + 100)
        self.assertIsNone(self.msg(1)["clicked"])

    def test_honeypot_click_is_bot_and_flags_neighbours_within_10s(self):
        self.hit("open", self.ref, at=T0 + 595, ip="a")                 # 5 s before -> flagged
        self.hit("open", self.ref, at=T0 + 500, ip="b")                 # long before -> stays human
        self.hit("click", self.ref, 0, at=T0 + 598, ip="c")             # 2 s before -> flagged
        self.hit("click", self.ref, HONEYPOT_IDX, at=T0 + 600, ip="d")
        self.hit("open", self.ref, at=T0 + 609, ip="e")                 # 9 s after -> flagged
        self.hit("open", self.ref, at=T0 + 700, ip="f")                 # 100 s after -> human
        got = [(e["link_idx"], e["at"] - T0, e["agent"], e["agent_reason"]) for e in self.events(self.ref)]
        self.assertEqual(got, [
            (None, 595, "bot", "honeypot"), (None, 500, "human", ""), (0, 598, "bot", "honeypot"),
            (HONEYPOT_IDX, 600, "bot", "honeypot"), (None, 609, "bot", "honeypot"), (None, 700, "human", "")])
        # Cache reflects only the genuine opens.
        self.assertEqual(self.msg(1)["opened"], T0 + 500)
        self.assertIsNone(self.msg(1)["clicked"])

    def test_honeypot_redirects_somewhere_harmless(self):
        self.assertEqual(self.hit("click", self.ref, HONEYPOT_IDX), "https://desk.test/")

    def test_dedup_window(self):
        self.hit("open", self.ref, at=T0 + 1000)
        self.hit("open", self.ref, at=T0 + 1059)                        # same ip, 59 s -> ignored
        self.assertEqual(len(self.events(self.ref)), 1)
        self.hit("open", self.ref, at=T0 + 1061)                        # 61 s after the stored one -> counted
        self.assertEqual(len(self.events(self.ref)), 2)
        self.hit("open", self.ref, at=T0 + 1062, ip="198.51.100.1")     # other ip -> counted
        self.assertEqual(len(self.events(self.ref)), 3)

    def test_dedup_is_per_link_and_per_kind(self):
        self.hit("click", self.ref, 0, at=T0 + 1000)
        self.hit("click", self.ref, 0, at=T0 + 1010)                    # dup
        self.hit("click", self.ref, 1, at=T0 + 1010)                    # different link
        self.hit("open", self.ref, at=T0 + 1010)                        # different kind
        self.assertEqual([(e["kind"], e["link_idx"]) for e in self.events(self.ref)],
                         [("click", 0), ("click", 1), ("open", None)])

    def test_duplicate_still_redirects(self):
        self.hit("click", self.ref, 0, at=T0 + 1000)
        self.assertEqual(self.hit("click", self.ref, 0, at=T0 + 1001), "https://acme.test/book?a=1&b=2")

    def test_bot_hit_does_not_dedup_the_following_human_hit(self):
        self.hit("click", self.ref, 0, at=T0 + 1000, method="HEAD")
        self.hit("click", self.ref, 0, at=T0 + 1001)
        self.assertEqual([e["agent"] for e in self.events(self.ref)], ["bot", "human"])


class CacheTests(TrackingBase):
    def setUp(self):
        super().setUp()
        self.ref = self.message(sent_at=T0)
        self.t.instrument(self.ref, HTML, "", unsubscribe_url=UNSUB)

    def test_human_click_without_open_marks_opened(self):
        self.hit("click", self.ref, 0, at=T0 + 100)
        m = self.msg(1)
        self.assertEqual((m["opened"], m["clicked"]), (T0 + 100, T0 + 100))
        self.assertEqual([e["kind"] for e in self.events(self.ref)], ["click"])    # no synthetic open row

    def test_cache_keeps_first_human_event(self):
        self.hit("open", self.ref, at=T0 + 100)
        self.hit("click", self.ref, 0, at=T0 + 200)
        self.hit("open", self.ref, at=T0 + 900)
        self.hit("click", self.ref, 1, at=T0 + 950)
        m = self.msg(1)
        self.assertEqual((m["opened"], m["clicked"]), (T0 + 100, T0 + 200))

    def test_only_human_events_set_the_cache(self):
        self.hit("open", self.ref, ua="Mozilla/5.0", at=T0 + 100)                         # apple mpp
        self.hit("open", self.ref, ua="curl/8", at=T0 + 100, ip="b")                      # scanner
        self.hit("click", self.ref, 0, at=T0 + 100, ua="curl/8", ip="c")
        self.hit("click", self.ref, 0, at=T0 + 100, method="HEAD", ip="d")
        self.hit("click", self.ref, 1, at=T0 + 3, ip="e")                                 # too fast
        m = self.msg(1)
        self.assertEqual((m["opened"], m["clicked"]), (None, None))
        self.assertEqual({e["agent"] for e in self.events(self.ref)}, {"proxy", "bot"})

    def test_events_for_unknown_message_are_kept(self):
        ghost = "m999"
        self.t.instrument(ghost, '<a href="https://x.test/">x</a>', "")
        self.assertEqual(self.hit("click", ghost, 0), "https://x.test/")
        ev = self.events(ghost)[0]
        self.assertIsNone(ev["message_id"])
        self.assertEqual((ev["step"], ev["variant"]), (0, "A"))


class BulkBase(TrackingBase):
    def setUp(self):
        super().setUp()
        with self.desk.db(True) as db:
            db.execute("INSERT INTO bulk_runs(id,request_id,name,audience,messages,starts,created,eligible) "
                       "VALUES (3,'rq','Run','all','[]',?,?,1)", (T0, T0))
            db.execute("INSERT INTO bulk_attempts(id,run_id,contact_id,step,tried,status,variant) "
                       "VALUES (11,3,1,2,?, 'accepted','B')", (T0,))

    def add_message(self, **extra):
        cols = {"contact_id": 1, "campaign_id": None, "bulk_run_id": 3, "kind": "initial", "body": "b",
                "status": "accepted", "due": T0, "created": T0, "updated": T0, "source_id": "bulk-attempt:11",
                "step": 2, "variant": "B", "send_attempted": T0, **extra}
        with self.desk.db(True) as db:
            return db.execute(f"INSERT INTO messages({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              tuple(cols.values())).lastrowid


class BulkRefTests(BulkBase):
    def test_resolve_m_and_b_refs(self):
        with self.desk.db() as db:
            self.assertIsNone(self.t.resolve_ref(db, "m77"))
            self.assertIsNone(self.t.resolve_ref(db, "b77"))
            self.assertIsNone(self.t.resolve_ref(db, "x1"))
            before = self.t.resolve_ref(db, "b11")
        self.assertEqual(before, {"message_id": None, "contact_id": 1, "campaign_id": None, "bulk_run_id": 3,
                                  "step": 2, "variant": "B", "sent_at": T0})
        mid = self.add_message(send_attempted=T0 + 5)
        with self.desk.db() as db:
            after = self.t.resolve_ref(db, "b11")
            direct = self.t.resolve_ref(db, f"m{mid}")
        self.assertEqual(after["message_id"], mid)
        self.assertEqual(after["sent_at"], T0 + 5)
        self.assertEqual((direct["bulk_run_id"], direct["variant"], direct["step"]), (3, "B", 2))

    def test_events_before_message_row_exists_are_backfilled(self):
        self.t.instrument("b11", HTML, "", unsubscribe_url=UNSUB)
        self.hit("open", "b11", at=T0 + 100)
        self.hit("click", "b11", 0, at=T0 + 200)
        early = self.events("b11")
        self.assertEqual([e["message_id"] for e in early], [None, None])
        self.assertEqual({(e["bulk_run_id"], e["contact_id"], e["variant"], e["step"]) for e in early},
                         {(3, 1, "B", 2)})
        mid = self.add_message()
        self.assertEqual(self.msg(mid)["opened"], None)
        self.hit("open", "b11", at=T0 + 900, ip="other")             # next hit resolves the row and backfills
        self.assertEqual({e["message_id"] for e in self.events("b11")}, {mid})
        m = self.msg(mid)
        self.assertEqual((m["opened"], m["clicked"]), (T0 + 100, T0 + 200))

    def test_explicit_backfill(self):
        self.t.instrument("b11", HTML, "", unsubscribe_url=UNSUB)
        self.hit("click", "b11", 0, at=T0 + 200)
        mid = self.add_message()
        with self.desk.db(True) as db:
            self.t.backfill(db, mid, "b11")
        self.assertEqual(self.events("b11")[0]["message_id"], mid)
        self.assertEqual(self.msg(mid)["clicked"], T0 + 200)

    def test_too_fast_uses_attempt_time_before_message_row_exists(self):
        self.t.instrument("b11", HTML, "", unsubscribe_url=UNSUB)
        self.hit("click", "b11", 0, at=T0 + 4)
        self.assertEqual(self.events("b11")[0]["agent_reason"], "too_fast")


class LegacyAndExternalTests(BulkBase):
    def legacy_token(self, attempt=11):
        from bulk_campaigns import BulkCampaigns
        from test_crm_upgrades import FakeBulkSender
        return BulkCampaigns(self.desk, FakeBulkSender()).open_token(attempt)

    def test_legacy_open_pixel_still_records(self):
        mid = self.add_message()
        token = self.legacy_token()
        self.assertTrue(self.t.legacy_open(token, user_agent=CHROME, ip="203.0.113.5"))
        (event,) = self.events("b11")
        self.assertEqual((event["kind"], event["agent"], event["message_id"], event["bulk_run_id"]),
                         ("open", "human", mid, 3))
        self.assertIsNotNone(self.msg(mid)["opened"])

    def test_legacy_open_rejects_tampered_and_scanners_are_bots(self):
        self.add_message()
        token = self.legacy_token()
        self.assertFalse(self.t.legacy_open(token[:-1] + ("0" if token[-1] != "0" else "1"), user_agent=CHROME, ip="1"))
        self.assertFalse(self.t.legacy_open("11-" + "0" * 32, user_agent=CHROME, ip="1"))
        self.assertFalse(self.t.legacy_open("garbage", user_agent=CHROME, ip="1"))
        self.assertFalse(self.t.legacy_open(token.replace("11-", "12-"), user_agent=CHROME, ip="1"))
        self.assertEqual(self.events(), [])
        self.assertTrue(self.t.legacy_open(token, user_agent="curl/8", ip="1.1.1.1"))
        self.assertEqual(self.events("b11")[0]["agent"], "bot")

    def test_record_external_open_and_click(self):
        mid = self.add_message()
        self.t.record_external(mid, "open", at=T0 + 100, user_agent=CHROME)
        self.t.record_external(mid, "click", at=T0 + 200, url="https://acme.test/offer", user_agent=CHROME)
        self.t.record_external(mid, "click", at=T0 + 500, url="https://acme.test/other", user_agent=CHROME)
        opened, c1, c2 = self.events("m%d" % mid)
        self.assertEqual((opened["agent"], opened["message_id"], opened["bulk_run_id"]), ("human", mid, 3))
        self.assertNotEqual(c1["link_idx"], c2["link_idx"])
        self.assertGreater(c1["link_idx"], HONEYPOT_IDX)
        self.assertEqual(self.links("m%d" % mid)[c1["link_idx"]][0], "https://acme.test/offer")
        m = self.msg(mid)
        self.assertEqual((m["opened"], m["clicked"]), (T0 + 100, T0 + 200))

    def test_record_external_without_ua_is_human_and_with_scanner_ua_is_bot(self):
        mid = self.add_message()
        self.t.record_external(mid, "open", at=T0 + 100)
        self.t.record_external(mid, "click", at=T0 + 300, url="https://x.test/", user_agent="Barracuda")
        self.assertEqual([e["agent"] for e in self.events("m%d" % mid)], ["human", "bot"])

    def test_record_external_ignores_unknown_message_and_kind(self):
        mid = self.add_message()
        self.t.record_external(98765, "open")
        self.t.record_external(mid, "delivered")
        self.assertEqual(self.events(), [])

    def test_record_external_on_message_with_track_ref(self):
        mid = self.add_message(track_ref="b11")
        self.t.record_external(mid, "open", at=T0 + 100, user_agent=CHROME)
        self.assertEqual(self.events("b11")[0]["message_id"], mid)


class RetentionTests(TrackingBase):
    env = {"TRACKING_RETENTION_DAYS": "30"}

    def test_purge_old_deletes_only_expired_events_and_keeps_cache(self):
        now = int(time.time())
        ref = self.message(sent_at=now - 100 * 86400, opened=now - 99 * 86400)
        self.t.instrument(ref, HTML, "", unsubscribe_url=UNSUB)
        self.hit("open", ref, at=now - 40 * 86400, ip="a")
        self.hit("open", ref, at=now - 31 * 86400, ip="b")
        self.hit("open", ref, at=now - 29 * 86400, ip="c")
        self.hit("click", ref, 0, at=now - 1000, ip="d")
        self.assertEqual(self.t.purge_old(), 2)
        self.assertEqual(len(self.events(ref)), 2)
        self.assertEqual(self.msg(1)["opened"], now - 99 * 86400)
        self.assertEqual(self.t.purge_old(), 0)
        self.assertIn(0, self.links(ref))                   # old emails' links keep redirecting


class SettingsAndSchemaTests(TrackingBase):
    def test_defaults(self):
        s = self.settings
        self.assertTrue(s.track_opens and s.track_clicks)
        self.assertFalse(s.track_personal_emails)
        self.assertEqual(s.tracking_retention_days, 395)
        self.assertEqual(s.tracking_base_url, "https://desk.test")

    def test_env_overrides_and_legacy_alias(self):
        env = {"APP_DB": str(self.settings.db)}
        s = Settings({**env, "TRACKING_BASE_URL": "https://t.example.com/", "TRACK_PERSONAL_EMAILS": "true",
                      "TRACKING_RETENTION_DAYS": "7", "TRACK_EMAIL_CLICKS": "false"})
        self.assertEqual((s.tracking_base_url, s.track_personal_emails, s.tracking_retention_days, s.track_clicks),
                         ("https://t.example.com", True, 7, False))
        self.assertFalse(Settings({**env, "TRACK_BULK_OPENS": "false"}).track_opens)      # legacy name still honoured
        self.assertTrue(Settings({**env, "TRACK_BULK_OPENS": "false", "TRACK_EMAIL_OPENS": "true"}).track_opens)
        self.assertFalse(Settings({**env, "TRACK_EMAIL_OPENS": "false"}).track_opens)
        self.assertEqual(Settings({**env, "TRACKING_RETENTION_DAYS": "nope"}).tracking_retention_days, 395)

    def test_enabled_combines_global_switch_and_overrides(self):
        t = self.t
        self.assertTrue(t.enabled("opens") and t.enabled("clicks"))
        self.assertTrue(t.enabled("opens", {}) and t.enabled("clicks", "{}"))
        self.assertFalse(t.enabled("opens", {"opens": False}))
        self.assertTrue(t.enabled("clicks", {"opens": False}))
        self.assertFalse(t.enabled("clicks", '{"clicks": false}'))
        self.assertTrue(t.enabled("clicks", "not json"))
        self.settings.track_clicks = False
        self.assertFalse(t.enabled("clicks", {"clicks": True}))      # global off wins
        with self.assertRaises(ValueError):
            t.enabled("views")

    def test_desk_attaches_tracker_and_migration_is_idempotent(self):
        self.assertIsInstance(self.desk.tracking, Tracker)
        self.desk.migrate()
        again = Desk(self.settings, Providers(self.settings))        # re-run schema + migrate on an existing DB
        with again.db() as db:
            cols = lambda table: {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}  # noqa: E731
            self.assertIn("track_ref", cols("messages"))
            self.assertIn("tracking_json", cols("campaigns"))
            self.assertIn("tracking_json", cols("bulk_runs"))
            self.assertEqual(cols("email_events"), {
                "id", "ref", "message_id", "contact_id", "campaign_id", "bulk_run_id", "step", "variant", "kind",
                "link_idx", "at", "agent", "agent_reason", "ua_class", "ip_hash"})
            self.assertEqual(cols("email_links"), {"ref", "idx", "url", "label"})
            self.assertEqual(cols("tracking_state"), {"id", "key"})
            indexes = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertTrue({"email_event_ref", "email_event_campaign", "email_event_bulk", "email_event_contact",
                             "message_track_ref"} <= indexes)
            self.assertEqual(db.execute("SELECT track_ref FROM messages LIMIT 1").fetchone(), None)

    def test_event_table_constraints(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            with self.desk.db(True) as db:
                db.execute("INSERT INTO email_events(ref,kind,at,agent) VALUES ('m1','open',1,'alien')")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.desk.db(True) as db:
                db.execute("INSERT INTO email_events(ref,kind,at) VALUES ('m1','view',1)")

    def test_message_track_ref_defaults_to_empty(self):
        self.message()
        self.assertEqual(self.msg(1)["track_ref"], "")


if __name__ == "__main__":
    unittest.main()
