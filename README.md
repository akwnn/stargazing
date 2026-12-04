# stargazing

Turn a GitHub repo's stars into a **company-level account list** without spamming anyone.

GitHub stars come from real people. This tool rolls them up to companies, so you can see
where interest is growing inside organisations and contact those companies. You never
contact the individuals.

## What it does

| Step | How |
|---|---|
| **1. Map accounts** | Pulls every stargazer through GitHub's API. Each person's company comes from their profile's company field, or failing that the domain of their public email, commit email or website. Free email providers (Gmail and so on) and universities are ignored. Results are grouped by company and ranked. |
| **2. Read timing** | Each star has a date. A company gets 🔥 **evaluating now** when several of its stars land within a short window recently, which suggests a team is trialling it now. |
| **3. Stack signals** | Forks show someone is customising it. Issues, PRs and commits from people at the company show it is in real use. A commit made with a company email is the strongest sign. Stars + forks + that activity = **HOT**. |
| **4. Slice by vertical** | `--vertical pharma` keeps only pharma and biotech firms and prints the count, as evidence for a pharma offer. |
| **5. Company-level outreach** | The output holds company names, counts and dates only. See [OUTREACH.md](OUTREACH.md). |

## Run it

Needs Python 3.9+ and nothing else. GitHub's GraphQL API needs a token; a fine-grained
token with read-only access to public repositories is enough.

```bash
export GITHUB_TOKEN=<your token>
python3 star_map.py owner/repo                      # every company
python3 star_map.py owner/repo --vertical pharma    # pharma / biotech only
```

It writes to `star_map_out/` (change the folder with `--out`):

- `companies.csv`: one row per company with people, stars, forks, issues, PRs, commits, first and last star, burst size, `evaluating_now`, `signals`, `hot` and `score`.
- `report.md`: a ranked table you can paste into a doc or deck.

### Options

| Flag | Default | Meaning |
|---|---|---|
| `--vertical pharma` | off | keep one vertical only |
| `--min-people N` | 2 | hide companies with fewer than N people, so no one can be identified through their employer |
| `--window D` | 30 | burst window in days |
| `--burst N` | 3 | stars inside the window that count as a burst |
| `--recent D` | 90 | how far back a burst counts as "now" |
| `--max-commits N` | 3000 | how much commit history to scan |
| `--top N` | 50 | rows in `report.md` |
| `--cache FILE` | off | save the raw API data and reuse it on later runs. **It holds personal data: keep it local and delete it when done.** It is ignored by `.gitignore`. |

### Scoring

`score = stargazers + 2×forkers + 3×people with issues/PRs/commits + 5 if evaluating now + 10 if HOT`

## Privacy rules (built in)

- Logins, names and emails are used in memory only to work out the company. They are never written to the output files.
- Companies with fewer than `--min-people` people are left out.
- The repo owner's own activity is left out.
- Output folders and caches are in `.gitignore`. Don't commit or share them beyond your team.

## Limits

- Most GitHub profiles leave the company field blank and keep email private. Expect about 20–40% of stargazers to be matched to a company.
- The company field is self-reported and can be out of date.
- The vertical filter matches keywords plus a list of named firms, so it can produce false matches. Check the list before quoting the number. Merge duplicate names in `ALIASES` and add verticals in `VERTICALS` in `star_map.py`.
- GitHub limits API requests per hour (5,000 points); very large repos may need a second run with `--cache`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
