#!/usr/bin/env python3
"""
star_map.py - turn a repo's GitHub stars into a company-level account list.

    export GITHUB_TOKEN=ghp_...            # any token; public_repo/read scope is enough
    python3 star_map.py owner/repo                 # all companies
    python3 star_map.py owner/repo --vertical pharma
    python3 star_map.py owner/repo --out report/ --min-people 2

What it does (and the privacy rules it keeps):
  1. Maps accounts   - pulls stargazers, reads each profile's company field and the
                       domain of any public / commit email, groups them by company.
  2. Reads timing    - every star has a date; flags companies with a burst of stars
                       inside a short window ("evaluating now").
  3. Stacks signals  - forks (customising it) + issues/PRs/commits from people at the
                       company (running it for real). All three = HOT account.
  4. Slices vertical - --vertical pharma keeps pharma/biotech firms only.
  5. Company level   - the output files contain company names, counts and dates ONLY.
                       No logins, names or email addresses are ever written to disk,
                       and companies with fewer than --min-people people are dropped so
                       a single person can't be singled out. Outreach goes to the
                       company's AI/IT lead - never to the individual stargazers.
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

API = "https://api.github.com/graphql"

# ---------------------------------------------------------------- normalising

FREE_MAIL = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "yahoo.com", "ymail.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "pm.me", "gmx.com", "gmx.de", "gmx.net", "web.de", "mail.ru",
    "yandex.ru", "yandex.com", "qq.com", "163.com", "126.com", "foxmail.com", "zoho.com",
    "fastmail.com", "hey.com", "tutanota.com", "users.noreply.github.com",
    "github.com", "github.io", "gitlab.io", "medium.com", "linkedin.com", "twitter.com",
    "x.com", "substack.com", "vercel.app", "netlify.app", "about.me",
}
SECOND_LEVEL = {"co", "com", "ac", "org", "net", "gov", "edu"}  # co.uk, com.au, ...
SUFFIXES = re.compile(
    r"[,.]?\s+(inc|incorporated|llc|ltd|limited|gmbh|ag|sa|s\.a\.|plc|corp|corporation|"
    r"co|company|bv|b\.v\.|ab|oy|srl|spa|kk|pty|group|holdings?)\.?$", re.I)
NOISE = {"", "none", "n/a", "na", "-", "self", "self-employed", "freelance", "freelancer",
         "student", "home", "personal", "independent", "me", "myself", "unemployed",
         "retired", "open source", "opensource", "github"}
ALIASES = {  # merge common spellings; extend as you see duplicates
    "google llc": "google", "alphabet": "google", "deepmind": "google deepmind",
    "facebook": "meta", "meta platforms": "meta", "aws": "amazon",
    "amazon web services": "amazon", "msft": "microsoft",
    "genentech": "roche / genentech", "roche": "roche / genentech",
    "janssen": "johnson & johnson", "j&j": "johnson & johnson", "jnj": "johnson & johnson",
    "bms": "bristol myers squibb", "bristol-myers squibb": "bristol myers squibb",
    "msd": "merck", "glaxosmithkline": "gsk", "eli lilly": "eli lilly", "lilly": "eli lilly",
}

PHARMA = re.compile(
    r"pharma|\bbio\b|bio(?:tech|science|pharm|med|therap|labs?\b)|therapeutic|genomic|genetic|biolog|bioinformat|"
    r"life ?science|clinical|oncolog|vaccin|diagnostic|medicine|drug|molecul|"
    r"pfizer|novartis|roche|genentech|merck|msd|astrazeneca|gsk|glaxo|sanofi|bayer|"
    r"lilly|abbvie|amgen|gilead|regeneron|moderna|biogen|vertex|bristol|takeda|"
    r"novo ?nordisk|boehringer|johnson|janssen|illumina|thermo ?fisher|danaher|"
    r"iqvia|recursion|insitro|isomorphic|benchling|schrodinger|biontech|csl|"
    r"daiichi|astellas|eisai|otsuka|ucb|servier|ipsen|lonza|grail|23andme|10x genomics",
    re.I)
VERTICALS = {"pharma": PHARMA}


def norm_company(raw):
    if not raw:
        return None
    s = raw.strip().splitlines()[0]
    s = re.split(r"\s[|/·•]\s|,\s(?=@)", s)[0]          # "Acme | ex-Foo" -> "Acme"
    s = s.lstrip("@").strip().lower()
    s = re.sub(r"https?://", "", s).strip("/ ")
    for _ in range(2):
        s = SUFFIXES.sub("", s).strip(" ,.")
    if s in NOISE or len(s) < 2:
        return None
    return ALIASES.get(s, s)


def domain_of(value):
    if not value:
        return None
    v = value.lower().strip()
    v = v.split("@")[-1] if "@" in v else re.sub(r"^https?://", "", v).split("/")[0]
    v = v.removeprefix("www.")
    if "." not in v or v in FREE_MAIL or any(v.endswith("." + f) for f in FREE_MAIL):
        return None
    return v


def company_from_domain(domain):
    if not domain:
        return None
    parts = domain.split(".")
    if parts[-1] in {"edu"} or "edu" in parts[-2:] or "ac" in parts[-2:]:
        return None                                       # universities: not accounts
    if len(parts) >= 3 and parts[-2] in SECOND_LEVEL:
        name = parts[-3]
    else:
        name = parts[-2] if len(parts) >= 2 else parts[0]
    return ALIASES.get(name, name)


def resolve(person):
    """Best company guess for one person: profile company, then email/website domain."""
    return (norm_company(person.get("company"))
            or company_from_domain(domain_of(person.get("email")))
            or company_from_domain(domain_of(person.get("commit_email")))
            or company_from_domain(domain_of(person.get("websiteUrl"))))

# ---------------------------------------------------------------- fetching


def gql(token, query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    for attempt in range(5):
        req = urllib.request.Request(API, data=body, headers={
            "Authorization": f"bearer {token}", "Content-Type": "application/json",
            "User-Agent": "star-map-script"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.load(r)
            if "errors" in out and not out.get("data"):
                raise RuntimeError(out["errors"])
            return out["data"]
        except Exception as e:  # noqa: BLE001 - retry anything transient
            if attempt == 4:
                raise
            print(f"  retry ({e})", file=sys.stderr)
            time.sleep(2 ** attempt * 2)


USER_FIELDS = "login company email websiteUrl"


def paged(token, owner, name, conn_query, path, limit):
    """Generic cursor pager over repository{ <conn>(first:100, after:$c) }."""
    q = f"""query($o:String!,$n:String!,$c:String){{ repository(owner:$o,name:$n){{
          {conn_query} }} rateLimit{{remaining resetAt}} }}"""
    cursor, rows = None, []
    while True:
        data = gql(token, q, {"o": owner, "n": name, "c": cursor})
        conn = data["repository"]
        for key in path:
            conn = conn[key] if conn else None
        if not conn:
            break
        rows.extend(conn.get("edges") or conn.get("nodes") or [])
        rl = data["rateLimit"]
        print(f"  {path[-1]}: {len(rows)} (rate limit left {rl['remaining']})",
              file=sys.stderr)
        if not conn["pageInfo"]["hasNextPage"] or (limit and len(rows) >= limit):
            break
        cursor = conn["pageInfo"]["endCursor"]
    return rows


def fetch(token, repo, max_commits):
    owner, name = repo.split("/", 1)
    page = "pageInfo{hasNextPage endCursor}"
    print("Fetching stargazers...", file=sys.stderr)
    stars = paged(token, owner, name,
                  f"stargazers(first:100,after:$c){{ {page} edges{{ starredAt node{{ {USER_FIELDS} }} }} }}",
                  ["stargazers"], 0)
    print("Fetching forks...", file=sys.stderr)
    forks = paged(token, owner, name,
                  f"forks(first:100,after:$c){{ {page} nodes{{ createdAt owner{{ login "
                  f"... on User{{ company email websiteUrl }} "
                  f"... on Organization{{ orgName:name email websiteUrl }} }} }} }}",
                  ["forks"], 0)
    print("Fetching issues and PRs...", file=sys.stderr)
    author = f"author{{ login ... on User{{ company email websiteUrl }} }}"
    issues = paged(token, owner, name,
                   f"issues(first:100,after:$c){{ {page} nodes{{ createdAt {author} }} }}",
                   ["issues"], 0)
    prs = paged(token, owner, name,
                f"pullRequests(first:100,after:$c){{ {page} nodes{{ createdAt {author} }} }}",
                ["pullRequests"], 0)
    print("Fetching commits...", file=sys.stderr)
    commits = paged(token, owner, name,
                    f"defaultBranchRef{{ target{{ ... on Commit{{ history(first:100,after:$c){{ {page} "
                    f"nodes{{ committedDate author{{ email user{{ {USER_FIELDS} }} }} }} }} }} }} }}",
                    ["defaultBranchRef", "target", "history"], max_commits)
    return {"stars": stars, "forks": forks, "issues": issues, "prs": prs, "commits": commits}

# ---------------------------------------------------------------- analysis


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def analyse(raw, repo_owner, window_days, burst_min, recent_days, now=None):
    now = now or datetime.now(timezone.utc)
    acc = defaultdict(lambda: {"stargazers": set(), "star_dates": [], "forks": set(),
                               "work_users": set(), "issues": 0, "prs": 0, "commits": 0})
    skip = {repo_owner.lower()}

    for e in raw["stars"]:
        p = e["node"]
        c = resolve(p)
        if c:
            acc[c]["stargazers"].add(p["login"])
            acc[c]["star_dates"].append(parse_ts(e["starredAt"]))

    for f in raw["forks"]:
        o = f.get("owner") or {}
        c = resolve({"company": o.get("company") or o.get("orgName"), "email": o.get("email"),
                     "websiteUrl": o.get("websiteUrl")})
        if c:
            acc[c]["forks"].add(o.get("login"))

    for kind, items in (("issues", raw["issues"]), ("prs", raw["prs"])):
        for it in items:
            a = it.get("author") or {}
            if not a or a.get("login", "").lower() in skip:
                continue
            c = resolve(a)
            if c:
                acc[c][kind] += 1
                acc[c]["work_users"].add(a["login"])

    for cm in raw["commits"]:
        a = cm.get("author") or {}
        u = a.get("user") or {}
        if (u.get("login") or "").lower() in skip:
            continue
        # A commit email on a company domain is the strongest "work account" signal.
        c = company_from_domain(domain_of(a.get("email"))) or resolve(u)
        if c:
            acc[c]["commits"] += 1
            acc[c]["work_users"].add(u.get("login") or a.get("email"))

    rows = []
    win, recent_cut = timedelta(days=window_days), now - timedelta(days=recent_days)
    for comp, d in acc.items():
        dates = sorted(d["star_dates"])
        # largest burst: most stars inside any window_days-long window
        best, best_start, j = 0, None, 0
        for i in range(len(dates)):
            while dates[i] - dates[j] > win:
                j += 1
            if i - j + 1 > best:
                best, best_start = i - j + 1, dates[j]
        recent = sum(1 for t in dates if t >= recent_cut)
        evaluating = best >= burst_min and best_start and best_start >= recent_cut - win
        people = d["stargazers"] | d["forks"] | d["work_users"]
        has_star, has_fork = bool(dates), bool(d["forks"])
        has_work = d["issues"] + d["prs"] + d["commits"] > 0
        score = (len(d["stargazers"]) + 2 * len(d["forks"]) + 3 * len(d["work_users"])
                 + (5 if evaluating else 0) + (10 if has_star and has_fork and has_work else 0))
        rows.append({
            "company": comp,
            "people": len(people),
            "stars": len(dates),
            "forks": len(d["forks"]),
            "issues": d["issues"], "prs": d["prs"], "commits": d["commits"],
            "first_star": dates[0].date().isoformat() if dates else "",
            "last_star": dates[-1].date().isoformat() if dates else "",
            f"stars_last_{recent_days}d": recent,
            f"max_stars_in_{window_days}d": best,
            "evaluating_now": "yes" if evaluating else "",
            "signals": "+".join(s for s, on in (("star", has_star), ("fork", has_fork),
                                                 ("work", has_work)) if on),
            "hot": "HOT" if has_star and has_fork and has_work else "",
            "score": score,
        })
    rows.sort(key=lambda r: (-r["score"], r["company"]))
    return rows


def write_outputs(rows, args, totals):
    os.makedirs(args.out, exist_ok=True)
    csv_path = os.path.join(args.out, "companies.csv")
    with open(csv_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["company"])
        w.writeheader()
        w.writerows(rows)

    md = [f"# Star map: {args.repo}" + (f" ({args.vertical})" if args.vertical else ""),
          "", f"Generated {datetime.now(timezone.utc):%Y-%m-%d}. "
          f"{totals['stars']} stargazers, {totals['resolved']} matched to a company "
          f"({totals['companies']} companies before filters).",
          "", "Company-level only. No individual names, logins or emails are included, "
          f"and companies with fewer than {args.min_people} people are left out.", ""]
    hot = [r for r in rows if r["hot"]]
    evalu = [r for r in rows if r["evaluating_now"]]
    md += [f"**{len(rows)} companies** · **{len(hot)} hot** (star + fork + work activity) · "
           f"**{len(evalu)} evaluating now** (burst of stars recently)", ""]
    if args.vertical:
        md += [f"**{args.vertical} count: {len(rows)} companies, "
               f"{sum(r['people'] for r in rows)} people.**", ""]
    md += ["| # | Company | People | Stars | Forks | Issues/PRs | Commits | Burst | Signals | |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    burst_col = f"max_stars_in_{args.window}d"
    for i, r in enumerate(rows[: args.top], 1):
        md.append(f"| {i} | {r['company']} | {r['people']} | {r['stars']} | {r['forks']} | "
                  f"{r['issues'] + r['prs']} | {r['commits']} | {r[burst_col]}"
                  f"{' 🔥' if r['evaluating_now'] else ''} | {r['signals']} | {r['hot']} |")
    md += ["", "## Outreach rule", "",
           "Contact each company's AI or IT lead with a company-level offer (support, "
           "Terminals). Never name, mention or email the individuals who starred, forked or "
           "opened issues."]
    md_path = os.path.join(args.out, "report.md")
    with open(md_path, "w") as fh:
        fh.write("\n".join(md) + "\n")
    return csv_path, md_path


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", help="owner/repo")
    ap.add_argument("--vertical", choices=sorted(VERTICALS), help="keep only this vertical")
    ap.add_argument("--out", default="star_map_out", help="output folder")
    ap.add_argument("--min-people", type=int, default=2,
                    help="hide companies with fewer people (privacy floor, default 2)")
    ap.add_argument("--window", type=int, default=30, help="burst window in days")
    ap.add_argument("--burst", type=int, default=3, help="stars in window that count as a burst")
    ap.add_argument("--recent", type=int, default=90, help="'recent' horizon in days")
    ap.add_argument("--max-commits", type=int, default=3000, help="commit history depth")
    ap.add_argument("--top", type=int, default=50, help="rows in report.md")
    ap.add_argument("--cache", help="reuse/save raw API data at this path (contains "
                    "personal data - keep it local and delete when done)")
    args = ap.parse_args()

    if args.cache and os.path.exists(args.cache):
        raw = json.load(open(args.cache))
    else:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            sys.exit("Set GITHUB_TOKEN (GitHub's GraphQL API needs a token).")
        raw = fetch(token, args.repo, args.max_commits)
        if args.cache:
            json.dump(raw, open(args.cache, "w"))

    rows = analyse(raw, args.repo.split("/")[0], args.window, args.burst, args.recent)
    totals = {"stars": len(raw["stars"]), "companies": len(rows),
              "resolved": sum(r["stars"] for r in rows)}
    rows = [r for r in rows if r["people"] >= args.min_people]
    if args.vertical:
        rx = VERTICALS[args.vertical]
        rows = [r for r in rows if rx.search(r["company"])]
    csv_path, md_path = write_outputs(rows, args, totals)
    print(f"\n{len(rows)} companies -> {csv_path}\nreport -> {md_path}")
    for r in rows[:10]:
        print(f"  {r['score']:>4}  {r['company']:<30} {r['signals']:<16} "
              f"{'🔥' if r['evaluating_now'] else ''} {r['hot']}")


if __name__ == "__main__":
    main()
