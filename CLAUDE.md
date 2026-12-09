# Golf Grid (working name: immaculate-grid-golf)

A daily 3×3 golf trivia grid, in the style of the "Immaculate Grid" format from
sports-reference.com but about professional golf (PGA Tour first). Each row and
column is a category (e.g. "Masters champion", "Oklahoma State Cowboys",
"Ryder Cup (Europe)"). The player names a golfer who fits both categories for
each cell, with 9 guesses total and a rarity score.

## Owner constraints & preferences

- **Very little capital.** Must run on the **AWS free tier** (owner has an AWS account).
  The only expected cost is a domain (~$12/yr).
- **Monetization later.** Ads and maybe a paid archive after launch. Leave room
  for an ad slot in the layout, and don't use anything that blocks commercial use.
- **LPGA:** the data is built and kept, but the game launches **men's only**. The
  owner wants to evaluate LPGA later.
- **Design:** reuse the *layout* of the original (3×3 grid with category labels,
  guess counter, search popup, rarity summary) but with **its own name, colors
  and look**. **No PGA Tour, Masters or LIV logos**, because they are trademarks.
  Use text labels.
- Autocomplete must show **nothing until the user types**.

## Agreed architecture (not built yet beyond the data pipeline)

```
CloudFront ──► S3 (static site, players.json, grids)
     └──────► Lambda Function URL (POST /guess, GET /grid/today)
                    └──► DynamoDB (guess counts only)
EventBridge (daily) ──► Lambda (activate grid, cache stats)
```

- **Reference data** (players, categories, memberships) is small and static. It is
  built offline into JSON files and served from S3. It is **not** stored in a database.
- **DynamoDB** (one table, always-free tier, 25 read/25 write capacity) stores only guess tallies:
  `PK=GRID#<date>` with `SK=META` | `CELL#r#c#P#<qid>` (atomic ADD) | `CELL#r#c#TOTAL` | `STATS`.
- Use **Lambda Function URLs instead of API Gateway** (API Gateway is free only
  for a limited period). **Skip Route 53** ($0.50/mo per domain); use registrar DNS or Cloudflare's free DNS.
  Set an AWS **budget alarm at $1** on day one. AWS changed its free tier in July
  2025: check which plan the account is on.
- Infrastructure as code: **AWS SAM**.
- Planned stack: frontend **React + Vite + TypeScript**. Data pipeline is
  **Python**. Lambda language not decided yet.

## Game rules & scoring (agreed design)

- 9 guesses total; a wrong guess uses one up. A player can be used only once per grid.
- Guesses are **validated on the server** so answers aren't exposed in the browser.
- No accounts at launch: an anonymous ID in localStorage, and today's game
  state kept in localStorage.
- **Cell rarity:** the % of correct guesses in that cell that named this player.
  **Grid rarity score:** the sum of the 9 cell rarities, with empty or wrong cells
  counting as 100. Lower is better (range about 0 to 900). Show "X/9 correct" alongside.
- **Early days with few players:** smooth with a fame-based starting value:
  `rarity = (count + α·prior) / (total + α)`, α ≈ 20, prior = the player's share
  of `fame` among the valid answers for that cell.
- **Autocomplete:** ship the full player list (`players.json`, sorted by fame)
  to the browser and search there. Ignore accents ("aberg" finds Åberg), match
  aliases, show the top ~8 results. **Search all players**, not just valid answers,
  or the search box gives away the answer.

## Grid generation rules (prototyped in `coverage.py`)

- Every cell needs **≥ 3 answers**.
- Two categories in the same `group` never face each other across the grid
  (countries vs countries, colleges vs colleges, Ryder USA vs Ryder Europe).
- Skip pairs where one category is ≥ 90% inside the other (e.g. Masters × Major champion).
- At most 2 countries and 2 colleges per grid, and at least 3 category types per grid.
- **TODO:** cap the number of answers per cell, or reduce how often "United States"
  is used. It makes cells with 40–60 answers, which are too easy.
- Plan: pre-generate ~30 days at a time and **review them by hand** before publishing.

## Repo layout

```
CLAUDE.md                 this file
.gitignore                ignores .venv, .cache, out/
data-pipeline/
  README.md               how to run, data sources, licenses
  requirements.txt        requests, beautifulsoup4, pyyaml
  config/categories.yaml  all categories, circuits on/off, player pool, country/college rules
  config/overrides.yaml   manual fixes: golfers (force in), add, remove, rename
  pipeline/http.py        disk-cached, rate-limit-aware Wikimedia client
  pipeline/wikipedia.py   table parsing (rowspan/colspan), category + college-team walking
  pipeline/wikidata.py    title→QID resolution, entities, is_golfer, circuit, countries
  pipeline/build.py       builds out/*.json
  pipeline/coverage.py    per-circuit coverage report + sample grids
  out/                    (gitignored) build outputs
  .cache/                 (gitignored, ~125 MB) raw API responses
```

## Data pipeline: how it works

Run from `data-pipeline/` (uses system Python 3.9; any 3.9+ works):

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pipeline.build       # add --refresh to re-download everything
.venv/bin/python -m pipeline.coverage    # optional: --circuit men|women --seed N --grids N
```

**On a new machine, `.cache/` and `out/` won't exist**, so the first build has to
download ~600 requests. With Wikipedia's rate limits this takes **roughly 10–20
minutes**. Run it in the background. Later builds use the cache and are fast.

### Sources (all free)
- **Wikipedia tables** (MediaWiki `action=parse`): winners of the majors and other
  events, award winners, Ryder and Solheim Cup rosters, World No. 1s, money lists,
  Olympic medalists.
- **Wikipedia categories:** Hall of Fame, LIV players, college teams (walked
  2 levels under "College men's/women's golfers in the United States"),
  England/Scotland/Wales/Northern Ireland golfers, and the player pool (PGA Tour, European
  Tour, LPGA Tour and Ladies European Tour golfers).
- **Wikidata** (`wbgetentities`): sex/gender (P21) → circuit, country for sport
  (P1532), else citizenship (P27), birth year (P569), schools (P69, stored but
  not used for categories), English aliases, and `fame` = the number of sitelinks
  (how many language Wikipedias cover the player).
- Licenses: Wikipedia is CC BY-SA, so **the site footer must credit Wikipedia**. Wikidata is CC0.
- Rejected: scraping pgatour.com (forbidden by its terms, and the pages are hard to scrape) and DataGolf
  (paid, ~$30/mo; possible later). ESPN's unofficial golf API is a possible
  future source for full tournament results (undocumented and can change without notice).

### Key design decisions
- **Players are identified by Wikidata ID** (e.g. Tiger = `Q10993`). Tables are read
  by their *links*, not their text, so name variants and redirects resolve to the
  same player. Links that don't resolve to a golfer (World War II, venues,
  COVID cancellations, non-player Hall of Fame members) are dropped and listed
  in `out/unmatched.json` for review.
- `is_golfer` accepts occupation golfer `Q13156709` **or** professional golfer
  `Q490253`, or sport golf `Q5377` or professional golf `Q7248073`. Tiger is only
  tagged "professional golfer", and at first he was silently dropped because of this.
- **Circuits:** every player is `men` or `women`. Every category is `men`, `women`
  or `all` (Hall of Fame, countries, colleges). `circuits:` in categories.yaml
  turns grid generation on or off per circuit. Currently men is enabled and women is disabled.
- **Countries:** historical and umbrella countries map to the modern one (`COUNTRY_ALIASES`
  in wikidata.py). UK players get their home nation from the Wikipedia
  categories. Some labels are tidied (`COUNTRY_LABELS`: "China", "United States").
- **Colleges:** the team category name is the label (e.g. "Texas Longhorns"). The pattern also
  matches categories without "men's" (e.g. "Oklahoma State Cowboys golfers").
- `union` categories (Major champion, 2+ majors) count rows across the four major
  winner tables.
- **Wikipedia rate-limits heavily (HTTP 429).** The client spaces requests 1s apart,
  waits as long as the `Retry-After` header says, and caches every response. Set the
  `GOLFGRID_USER_AGENT` env var to include a site and contact before any public use (Wikimedia asks for this).

## Current status (as of 2026-12-09)

Last build: **3,557 golfers** (2,558 men, 999 women) and **132 categories**
(40 hand-defined, 25 countries, 61 colleges, plus unions).
- Men: 110 usable categories, **458 playable category pairs**. Sample grids look
  good: the most versatile player fits only 3–6 of the 9 cells.
- Women: 68 usable categories, 202 pairs. **Not ready.** One player can fit all
  9 cells (Korda or Inbee Park). LPGA needs mid-tier tournaments, as the men's side did.
- Could not find clean sources yet for: Presidents Cup rosters, Race to Dubai,
  and the Rolex Player of the Year page (covered by the LPGA Tour awards table).
- **Nothing has been committed yet.** The repo's remote is GitHub `immaculate-grid-golf`.

## Next steps (planned order)

1. ~~Data proof of concept~~ ✅ done
2. **Grid generator and review tool:** turn `make_grid` in coverage.py into a real
   generator (no repeated category within 7 days, cap answers per cell, output `grids/<date>.json`).
3. **Frontend running locally** with fake guess counts: 3×3 grid, search popup with
   autocomplete, guess counter, summary and shareable emoji grid, footer crediting Wikipedia, ad slot placeholder.
4. **Lambda + DynamoDB** for checking guesses and calculating rarity.
5. **Deploy with SAM** behind CloudFront, set the budget alarm, then a soft launch with friends.
6. Later: enable LPGA once it has more categories, use Wikipedia pageviews as a
   better fame score, add ads and a paid archive, and refresh the data weekly
   (GitHub Action running `build --refresh`).
