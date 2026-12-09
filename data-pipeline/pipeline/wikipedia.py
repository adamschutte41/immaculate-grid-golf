"""Extract player article titles from Wikipedia tables and categories.

We never trust names as text. We collect the *links* in a table column, which
point at article titles, and later resolve those to Wikidata IDs. That gives us
entity resolution for free: "Fuzzy Zoeller" and "Frank Urban Zoeller" are the
same article and therefore the same ID.
"""
import re
from collections import Counter
from urllib.parse import unquote

from bs4 import BeautifulSoup

API = "https://en.wikipedia.org/w/api.php"
_SKIP_NS = ("File:", "Help:", "Category:", "Template:", "Wikipedia:", "Special:", "Portal:")


def _span(cell, attr):
    m = re.match(r"\d+", str(cell.get(attr, "1")))
    return max(1, int(m.group())) if m else 1


def table_grid(table):
    """Expand a table into a rectangular grid of cells, honoring rowspan/colspan."""
    grid, pending = [], {}  # pending: col index -> [cell, rows remaining]
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue  # row of a nested table
        cells = iter(tr.find_all(["td", "th"], recursive=False))
        row, col, cell = [], 0, None
        cell = next(cells, None)
        while cell is not None or col in pending:
            if col in pending:
                held = pending[col]
                row.append(held[0])
                held[1] -= 1
                if held[1] == 0:
                    del pending[col]
                col += 1
                continue
            rowspan, colspan = _span(cell, "rowspan"), _span(cell, "colspan")
            for _ in range(colspan):
                row.append(cell)
                if rowspan > 1:
                    pending[col] = [cell, rowspan - 1]
                col += 1
            cell = next(cells, None)
        grid.append(row)
    return grid


def cell_text(cell):
    return cell.get_text(" ", strip=True)


def cell_links(cell):
    """Article titles linked from a cell, ignoring footnotes and flag icons."""
    titles = []
    for a in cell.find_all("a", href=True):
        if a.find_parent("sup") or a.find_parent(class_="flagicon"):
            continue
        href = a["href"]
        if not href.startswith("/wiki/"):
            continue
        title = unquote(href[len("/wiki/"):]).split("#")[0].replace("_", " ")
        if title and not title.startswith(_SKIP_NS):
            titles.append(title)
    return titles


def _section_of(table):
    heading = table.find_previous(["h2", "h3", "h4"])
    return heading.get_text(" ", strip=True) if heading else ""


def _find_col(headers, needle):
    needle = needle.lower()
    for i, h in enumerate(headers):
        if needle in h.lower():
            return i
    return None


def page_html(client, page):
    data = client.get_json(API, {"action": "parse", "page": page, "prop": "text", "redirects": 1})
    return data["parse"]["text"]


def titles_from_table(client, spec):
    """Return Counter(title -> number of matching rows) for a `wiki_table` spec.

    spec keys: page, header_has (list of header substrings every matching table
    must have), column (header substring to read links from), optional section
    (substring of the heading above the table), optional min {column, value}.
    """
    soup = BeautifulSoup(page_html(client, spec["page"]), "html.parser")
    counts, tables_used = Counter(), 0
    for table in soup.select("table.wikitable"):
        if spec.get("section") and spec["section"].lower() not in _section_of(table).lower():
            continue
        grid = table_grid(table)
        if not grid:
            continue
        headers = [cell_text(c) for c in grid[0]]
        if not all(_find_col(headers, h) is not None for h in spec.get("header_has", [])):
            continue
        wanted = spec["column"] if isinstance(spec["column"], list) else [spec["column"]]
        cols = [i for i in (_find_col(headers, w) for w in wanted) if i is not None]
        min_rule = spec.get("min")
        min_col = _find_col(headers, min_rule["column"]) if min_rule else None
        if not cols:
            continue
        tables_used += 1
        for row in grid[1:]:
            if all(c.name == "th" for c in row):
                continue  # repeated header row
            if min_rule:
                if min_col is None or min_col >= len(row):
                    continue
                m = re.search(r"\d+", cell_text(row[min_col]))
                if not m or int(m.group()) < min_rule["value"]:
                    continue
            # Count each player once per row even if linked twice.
            links = [t for col in cols if col < len(row) for t in cell_links(row[col])]
            for title in dict.fromkeys(links):
                counts[title] += 1
    if tables_used == 0:
        raise RuntimeError(f"No table matched spec {spec}")
    return counts


def _category_members(client, category, cmtype):
    titles, params = [], {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": f"Category:{category}",
        "cmtype": cmtype,
        "cmlimit": 500,
    }
    while True:
        data = client.get_json(API, params)
        titles += [m["title"] for m in data["query"]["categorymembers"]]
        if "continue" not in data:
            return titles
        params = dict(params, **data["continue"])


def titles_from_category(client, category):
    return Counter({t: 1 for t in _category_members(client, category, "page")})


# "Texas Longhorns men's golfers", and also "Oklahoma State Cowboys golfers".
TEAM_CATEGORY = re.compile(r"^Category:(.+?) (?:men's |women's )?golfers$")


def college_teams(client, parents, max_depth=2):
    """Walk "College men's golfers in the United States"-style category trees.

    Returns {team name: Counter(title)} where men's and women's programs of the
    same school share one entry (e.g. "Texas Longhorns"). State-level grouping
    categories ("College men's golfers in Texas") are walked, not returned.
    """
    teams, seen = {}, set()
    frontier = [(p, 0) for p in parents]
    while frontier:
        cat, depth = frontier.pop()
        for sub in _category_members(client, cat, "subcat"):
            if sub in seen:
                continue
            seen.add(sub)
            name = sub[len("Category:"):]
            m = TEAM_CATEGORY.match(sub)
            if m and not name.lower().startswith(("college ", "junior college")):
                teams.setdefault(m.group(1), Counter()).update(titles_from_category(client, name))
            elif depth + 1 < max_depth:
                frontier.append((name, depth + 1))
    return teams
