# Data pipeline

Builds the golf knowledge base the game runs on: players, grid categories, and
which players satisfy which categories.

## Sources

| Data | Source | License |
|---|---|---|
| Tournament winners, awards, Ryder Cup rosters, World No. 1s | Wikipedia tables (MediaWiki API) | CC BY-SA 4.0: credit Wikipedia in the site footer |
| Hall of Fame, LIV players, college teams, England/Scotland/Wales/N. Ireland, player pool | Wikipedia categories | CC BY-SA 4.0 |
| Men/women, country, birth year, alternate names, fame | Wikidata | CC0 |

Each player's ID is their **Wikidata ID** (e.g. `Q10133`). The pipeline reads
the *links* in a Wikipedia table rather than the names, so name variants and
redirects all resolve to the same player.

## Men's and women's golf (circuits)

Every player is tagged `men` or `women`, and every category `men`, `women` or
`all` (Hall of Fame, countries, colleges). Both circuits are always built.
`circuits:` at the top of `config/categories.yaml` decides which ones the game
generates grids for: LPGA is built but switched off for launch. The coverage
report still covers both, so you can judge when LPGA is ready.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export GOLFGRID_USER_AGENT="GolfGrid/0.1 (https://your-site.example; your-contact)"  # Wikimedia etiquette
.venv/bin/python -m pipeline.build       # -> out/players.json, categories.json, player_categories.json
.venv/bin/python -m pipeline.coverage    # -> out/coverage_men.md, coverage_women.md (answers per cell + sample grids)
```

Responses are cached in `.cache/`, so a re-run makes no network requests.
Use `--refresh` on `build` to re-download (e.g. weekly, after tournaments).

## Fixing data

- **Add a category:** add an entry to `config/categories.yaml`.
- **Fix a wrong or missing player:** edit `config/overrides.yaml`.
- **Review dropped links:** `out/unmatched.json` lists table links that didn't
  resolve to a golfer. Most are harmless (venues, cancelled years), but a
  real player in there means their Wikipedia page has no Wikidata golfer tag.
