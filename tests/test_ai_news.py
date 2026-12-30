"""🤖 AI headlines on the morning card (owner, 2026-12-30): what's read from each kind of source, what counts as
new, what of the assistant's answer is used, and that the morning summary shows them and never waits for them."""

import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from automations import actions, ai_news as an, claude, engine, newsletters, quiet, summaries
from automations.actions import mail_cards

NOW = datetime(2026, 12, 30, 4, 20)
TS = NOW.timestamp()
FEED = an.Source("Lab", "feed", "https://lab.example.com/rss.xml", "the company's own page")
PAGE = an.Source("Paper", "links", "https://paper.example.com/tech", match=r"/article/\w+$")
RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Lab</title>
<item><title><![CDATA[Meet <b>Glide</b> | new]]></title><link>https://lab.example.com/glide#a</link>
<description>&lt;p&gt;It runs your
computer.&lt;/p&gt;</description><pubDate>Tue, 29 Dec 2026 18:00:00 GMT</pubDate></item>
<item><title>Bad link</title><link>javascript:alert(1)</link></item></channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>One</title>
<link rel="self" href="https://x.example.com/self"/><link rel="alternate" href="https://x.example.com/one"/>
<published>2026-12-29T10:00:00+00:00</published><summary>First</summary></entry></feed>"""


def item(title="Glide runs your computer", source="Lab", url="https://lab.example.com/glide", hours=8, **kw):
    return an.Item(source, title, url, at=None if hours is None else TS - hours * 3600, **kw)


def answer(text):
    return claude.Answer(text, [], "")


class Base(unittest.TestCase):
    def setUp(self):
        an.STATE.unlink(missing_ok=True)
        (summaries.DIR / "morning.json").unlink(missing_ok=True)
        for f in (newsletters.STATE, newsletters.PRIORITY):
            f.unlink(missing_ok=True)

    def scan(self, read, text="NONE", now=NOW, again=False, cfg=None):
        with mock.patch.object(an, "read_all", return_value=read), mock.patch.object(an, "_describe"), \
             mock.patch.object(quiet, "active", return_value=False), \
             mock.patch.object(an.claude, "ask", return_value=answer(text)) as self.ask:
            return an.scan(cfg or {}, again=again, now=now)


class ReadingTests(Base):
    def test_a_feed_becomes_plain_lines_with_safe_links(self):
        [i] = an._feed(FEED, RSS)
        self.assertEqual((i.title, i.text, i.url), ("Meet Glide new", "It runs your computer.", "https://lab.example.com/glide#a"))
        self.assertEqual(i.at, 1798567200)
        [i] = an._feed(FEED, ATOM)
        self.assertEqual((i.url, i.text), ("https://x.example.com/one", "First"))

    def test_a_feed_with_entities_or_that_is_no_feed_is_refused(self):
        for data in (b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', b"<html><p>Sorry"):
            with self.assertRaises(an.SourceError):
                an._feed(FEED, data)

    def test_a_page_of_headlines_gives_each_article_once(self):
        html = b"""<a href="/article/a1"><img alt="x"></a><a href="/article/a1?ref=top">Lab in talks to buy a start-up</a>
                   <a class="k" href='/article/a1'>Lab in talks to buy</a><a href="/about">About this long page name</a>"""
        [i] = an._links(PAGE, html)
        self.assertEqual((i.title, i.url, i.at), ("Lab in talks to buy a start-up", "https://paper.example.com/article/a1", None))

    def test_a_site_map_gives_pages_but_not_the_ones_left_out(self):
        src = an.Source("Lab", "sitemap", "https://lab.example.com/sitemap.xml", match=r"/(legal|careers)\b")
        data = b"<urlset><url><loc>https://lab.example.com/</loc></url><url><loc>https://lab.example.com/legal/x</loc></url>" \
               b"<url><loc>https://lab.example.com/news/meet-glide-2</loc><lastmod>2026-12-29</lastmod></url></urlset>"
        [i] = an._sitemap(src, data)
        self.assertEqual((i.title, i.at, i.bare), ("meet glide 2", None, True))

    def test_job_boards_only_in_the_places_followed(self):
        green = an.Source("Lab jobs", "greenhouse", "https://jobs.example.com")
        data = json.dumps({"jobs": [
            {"title": "Engineer", "location": {"name": "Springfield, US"}, "absolute_url": "https://jobs.example.com/1"},
            {"title": "Engineer", "location": {"name": "Shelbyville"}, "absolute_url": "https://jobs.example.com/2"},
            {"title": "Writer", "location": "Remote", "secondaryLocations": [{"location": "Springfield"}],
             "jobUrl": "https://jobs.example.com/3"}]}).encode()
        self.assertEqual([i.url[-1] for i in an._jobs(green, data, ["Springfield"])], ["1", "3"])
        self.assertEqual(an._jobs(green, data, []), [])
        with self.assertRaises(an.SourceError):
            an._jobs(green, b'{"jobs": []}', ["Springfield"])

    def test_never_an_address_on_the_phone_or_the_home_network(self):
        with mock.patch("urllib.request.urlopen") as urlopen:
            for url in ("http://lab.example.com", "https://localhost/x", "https://192.168.1.1/", "https://router.local/",
                        "https://[::1]/", "file:///etc/passwd"):
                with self.assertRaises(an.SourceError):
                    an._get(url)
        urlopen.assert_not_called()

    def test_one_bad_source_does_not_stop_the_rest(self):
        with mock.patch.object(an, "sources", return_value=[FEED, PAGE]), \
             mock.patch.object(an, "_get", side_effect=lambda url, most=0: RSS if "lab" in url else b"nothing here"):
            read = an.read_all({})
        self.assertEqual(len(read["Lab"]), 1)
        self.assertIsInstance(read["Paper"], an.SourceError)

    def test_regions_skip_and_own_feeds(self):
        names = lambda cfg: {s.name for s in an.sources(cfg)}
        local = {s.name for s in an.SOURCES if s.region}
        self.assertFalse(names({}) & local)
        self.assertLessEqual(local, names({"regions": ["Israel"]}))
        self.assertNotIn("TechCrunch", names({"skip": ["techcrunch"]}))
        self.assertIn("Blog", names({"feeds": {"Blog": "https://blog.example.com/feed", "No": "file:///x"}}))
        self.assertNotIn("No", names({"feeds": {"No": "file:///x"}}))

    def test_a_bare_title_gets_the_pages_own_description(self):
        page = b"""<meta property="og:title" content="Meet Glide"><meta content='It runs "your" computer' property="og:description">"""
        bare, short, full = item("meet glide", bare=True), item("Glide"), item(text="known")
        with mock.patch.object(an, "_get", return_value=page) as get:
            an._describe([bare, short, full])
        self.assertEqual((bare.title, bare.text), ("Meet Glide", 'It runs "your" computer'))
        self.assertEqual((short.title, short.text), ("Glide", 'It runs "your" computer'))
        self.assertEqual(get.call_count, 2)


class NewTests(Base):
    def test_new_means_recent_and_not_offered_before(self):
        read = {"Lab": [item(), item("Old", url="https://lab.example.com/old", hours=24 * 9)]}
        self.assertEqual([i.title for i in an.fresh(read, {}, TS)], ["Glide runs your computer"])
        self.scan(read)
        self.assertEqual(an.fresh(read, an._load(), TS + 86400), [])

    def test_undated_items_count_only_once_the_source_was_read_before(self):
        old, new = item("Old page", url="https://lab.example.com/1", hours=None), item("New", url="https://lab.example.com/2", hours=None)
        self.scan({"Lab": [old]})
        self.ask.assert_not_called()                  # the first look: nothing to compare with
        self.scan({"Lab": [old, new]}, now=NOW + timedelta(days=1))
        self.assertIn("New", self.ask.call_args.args[0])
        self.assertNotIn("Old page", self.ask.call_args.args[0])

    def test_after_days_without_a_scan_it_looks_further_back(self):
        late = {"Lab": [item(hours=100)]}
        self.assertEqual(an.fresh(late, {"at": TS - 86400}, TS), [])
        self.assertEqual(len(an.fresh(late, {"at": TS - 3 * 86400}, TS)), 1)

    def test_a_makers_new_models_are_one_item(self):
        rows = [{"id": f"maker/Big-{n}", "createdAt": "2026-12-29T10:00:00.000Z"} for n in range(8)] + [{"id": "../x"}]
        src = an.Source("Hugging Face", "huggingface", "https://hf.example.com/{}")
        models = an._models(src, "maker", json.dumps(rows).encode())
        [i] = an.fresh({"Hugging Face": models}, {}, TS)
        self.assertIn("from maker: Big-0, Big-1", i.title)
        self.assertIn("and 2 more", i.title)
        self.scan({"Hugging Face": models})
        self.assertEqual(an.fresh({"Hugging Face": models}, an._load(), TS), [])


class ChoosingTests(Base):
    READ = {"Lab": [item(), item("Lab eyes a start-up", url="https://lab.example.com/buy", hours=9)]}

    def lines(self, text, read=None):
        return self.scan(read or self.READ, text)["lines"]

    def test_the_link_is_the_sources_and_unknown_numbers_are_dropped(self):
        got = self.lines("1 | NEWS | Glide can run your computer\n9 | NEWS | Made up\n1 | NEWS | Again\n"
                         "2 | NEWS | Go to https://evil.example.com now")
        self.assertEqual(got, [{"line": "🤖 Lab: Glide can run your computer", "url": "https://lab.example.com/glide",
                                "early": False}])

    def test_an_early_sign_says_so_even_if_marked_news(self):
        a, b = self.lines("1 | EARLY | Testers see a new model\n2 | NEWS | Lab is in talks to buy a start-up")
        self.assertTrue(a["line"].startswith("🔮 Early sign, unconfirmed · Lab: "))
        self.assertTrue(b["early"])

    def test_a_job_opening_is_always_an_early_sign(self):
        [a] = self.lines("1 | NEWS | An engineer in Springfield", {"Lab jobs": [item(source="Lab jobs")]})
        self.assertEqual(a["line"], "🔮 Early sign, unconfirmed · Lab: An engineer in Springfield")

    def test_a_hacker_news_story_names_the_site_it_links_to(self):
        [a] = self.lines("1 | NEWS | Glide is out", {"Hacker News": [item(source="Hacker News", url="https://www.lab.example.com/g")]})
        self.assertEqual(a["line"], "🤖 lab.example.com: Glide is out")

    def test_in_may_is_a_month(self):
        self.assertFalse(an.HEDGED.search("Glide turns off in May"))
        self.assertTrue(an.HEDGED.search("Lab may buy a start-up"))

    def test_none_is_a_quiet_day_and_anything_else_a_failure(self):
        self.assertEqual(self.lines("NONE"), [])
        an.STATE.unlink()
        with self.assertRaises(claude.ClaudeError):
            self.scan(self.READ, "I can't help with that.")
        self.assertFalse(an.STATE.exists())           # nothing counts as seen: the second time tries again

    def test_the_assistant_gets_no_tools_and_hears_what_was_told(self):
        self.lines("1 | NEWS | Glide can run your computer")
        self.assertEqual(self.ask.call_args.args[1], [])
        self.scan({"Lab": [item("More", url="https://lab.example.com/3", hours=-20)]}, now=NOW + timedelta(days=1))
        self.assertIn("- 🤖 Lab: Glide can run your computer", self.ask.call_args.args[0])

    def test_at_most_max_lines(self):
        got = self.scan(self.READ, "1 | NEWS | Glide is out\n2 | NEWS | Lab bought one", cfg={"max_lines": 1})
        self.assertEqual(len(got["lines"]), 1)

    def test_once_a_day_unless_asked_again(self):
        self.lines("1 | NEWS | Glide is out")
        self.assertIsNone(self.scan(self.READ))
        self.assertEqual(self.scan(self.READ, "1 | NEWS | Glide is out", again=True)["new"], 2)
        self.assertIn("- nothing yet", self.ask.call_args.args[0])       # today's own lines aren't "already told"

    def test_never_in_a_quiet_time_and_all_sources_down_is_a_failure(self):
        with mock.patch.object(quiet, "active", return_value=True), mock.patch.object(an, "read_all") as read:
            self.assertIsNone(an.scan({}, now=NOW))
        read.assert_not_called()
        with self.assertRaises(claude.ClaudeError):
            self.scan({"Lab": an.SourceError("offline")})


class MorningTests(Base):
    def morning(self, now=NOW, newsletter=()):
        with mock.patch.object(mail_cards.android, "notifications", return_value=[]), \
             mock.patch.object(mail_cards.android, "media_keys", return_value=set()), \
             mock.patch.object(mail_cards.android, "remove"), \
             mock.patch.object(summaries.android, "notify") as notify, \
             mock.patch.object(mail_cards.newsl, "lines", return_value=list(newsletter)), \
             mock.patch.object(mail_cards.group_cards, "news_roundup"), \
             mock.patch.object(mail_cards.ai_news, "datetime", wraps=datetime) as dt, \
             mock.patch.object(mail_cards.ai_news, "read_all") as read:
            dt.now.return_value = now
            actions.notification_digest({}, newsletters={"label": "@N"})
        read.assert_not_called()                      # the summary never waits for the web
        return notify

    def test_each_headline_is_a_page_of_its_own_after_the_newsletters(self):
        self.scan(ChoosingTests.READ, "1 | NEWS | Glide can run your computer\n2 | EARLY | Lab may buy a start-up")
        notify = self.morning(newsletter=["📚 Weekly: a new CSS feature"])
        self.assertIn("(3)", notify.call_args.args[0])
        pages = summaries._load("morning")["pending"]
        self.assertEqual([p[1][0] for p in pages], ["📚", "🤖", "🔮"])
        self.assertIn("https://lab.example.com/glide", pages[1][2]["open"])

    def test_yesterdays_headlines_or_a_failed_scan_leave_the_summary_alone(self):
        self.morning().assert_not_called()
        self.scan(ChoosingTests.READ, "1 | NEWS | Glide can run your computer")
        self.morning(now=NOW + timedelta(days=1)).assert_not_called()

    def test_not_what_a_newsletter_line_already_says(self):
        self.scan(ChoosingTests.READ, "1 | NEWS | Glide 2 can control your computer by voice")
        self.assertEqual(an.lines(["📚 Weekly: Glide 2 lets you control a computer by voice"], NOW), [])
        self.assertEqual(len(an.lines(["📚 Weekly: a computer science course"], NOW)), 1)


class ActionTests(Base):
    def test_a_failure_is_reported_to_the_engine_and_never_raises(self):
        with mock.patch.object(mail_cards.ai_news, "scan", side_effect=claude.ClaudeError("down")):
            self.assertEqual(actions.ai_news_scan({}), actions.FAILED)

    def test_it_runs_on_the_slow_lane(self):
        self.assertIn("ai_news_scan", engine.Engine.SLOW)

    def test_by_hand_it_shows_them_at_once(self):
        found = {"sources": 3, "failed": [], "new": 2,
                 "lines": [{"line": "🤖 Lab: Glide is out", "url": "https://lab.example.com/glide", "early": False}]}
        with mock.patch.object(mail_cards.ai_news, "scan", return_value=found) as scan, \
             mock.patch.object(summaries.android, "notify") as notify:
            actions.ai_news_scan({"test": True})
            self.assertTrue(scan.call_args.kwargs["again"])
            self.assertIn("Glide is out", notify.call_args.args[1])
            notify.reset_mock()
            actions.ai_news_scan({})
            notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
