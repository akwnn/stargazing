import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import star_map as sm  # noqa: E402

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def ts(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def user(login, company=None, email=None, site=None):
    return {"login": login, "company": company, "email": email, "websiteUrl": site}


def fake_raw():
    stars = [{"starredAt": ts(5 + i), "node": user(f"pf{i}", "@Pfizer Inc.")} for i in range(4)]
    stars += [{"starredAt": ts(200 + 90 * i), "node": user(f"ms{i}", "Microsoft")} for i in range(3)]
    stars += [{"starredAt": ts(10), "node": user("g1", email="a@genentech.com")},
              {"starredAt": ts(12), "node": user("r1", "Roche")},
              {"starredAt": ts(3), "node": user("solo", "Tiny Biotech")},
              {"starredAt": ts(3), "node": user("x", email="x@gmail.com")}]
    return {
        "stars": stars,
        "forks": [{"createdAt": ts(4), "owner": user("pf0", "Pfizer")}],
        "issues": [{"createdAt": ts(2), "author": user("pf1", "pfizer")}],
        "prs": [],
        "commits": [{"committedDate": ts(1), "author": {"email": "dev@pfizer.com", "user": None}},
                    {"committedDate": ts(1), "author": {"email": "me@owner.dev",
                                                        "user": {"login": "owner"}}}],
    }


class Normalise(unittest.TestCase):
    def test_company_names(self):
        self.assertEqual(sm.norm_company("@Pfizer Inc."), "pfizer")
        self.assertEqual(sm.norm_company("Acme Corp | ex-Foo"), "acme")
        self.assertEqual(sm.norm_company("Genentech"), "roche / genentech")
        self.assertIsNone(sm.norm_company("Freelance"))

    def test_domains(self):
        self.assertIsNone(sm.domain_of("someone@gmail.com"))
        self.assertEqual(sm.company_from_domain(sm.domain_of("a@novartis.com")), "novartis")
        self.assertEqual(sm.company_from_domain("gsk.co.uk"), "gsk")
        self.assertIsNone(sm.company_from_domain("cs.stanford.edu"))
        self.assertIsNone(sm.company_from_domain("ox.ac.uk"))


class Analyse(unittest.TestCase):
    def setUp(self):
        rows = sm.analyse(fake_raw(), "owner", 30, 3, 90, now=NOW)
        self.by = {r["company"]: r for r in rows}

    def test_hot_and_evaluating(self):
        pf = self.by["pfizer"]
        self.assertEqual(pf["hot"], "HOT")
        self.assertEqual(pf["evaluating_now"], "yes")
        self.assertEqual(pf["people"], 5)
        self.assertEqual(pf["commits"], 1)

    def test_slow_stars_are_not_a_burst(self):
        self.assertEqual(self.by["microsoft"]["evaluating_now"], "")

    def test_owner_and_free_mail_excluded(self):
        self.assertNotIn("owner", self.by)
        self.assertNotIn("gmail", self.by)

    def test_aliases_merge(self):
        self.assertEqual(self.by["roche / genentech"]["stars"], 2)

    def test_no_personal_data_in_rows(self):
        text = repr(list(self.by.values()))
        for leak in ("pf0", "pf1", "g1", "dev@pfizer.com", "a@genentech.com"):
            self.assertNotIn(leak, text)


class Vertical(unittest.TestCase):
    def test_pharma(self):
        rx = sm.VERTICALS["pharma"]
        for name in ("pfizer", "roche / genentech", "acme therapeutics", "novo nordisk"):
            self.assertTrue(rx.search(name), name)
        for name in ("microsoft", "stripe", "biography press"):
            self.assertFalse(rx.search(name), name)


if __name__ == "__main__":
    unittest.main()
