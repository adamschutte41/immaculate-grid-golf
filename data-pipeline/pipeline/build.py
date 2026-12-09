"""Build players.json / categories.json / player_categories.json.

Usage (from data-pipeline/):
    .venv/bin/python -m pipeline.build            # uses the on-disk cache
    .venv/bin/python -m pipeline.build --refresh  # re-download everything
"""
import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from . import wikidata as wd
from .http import CachedClient
from .wikipedia import college_teams, titles_from_category, titles_from_table

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"


def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def display_name(title):
    return re.sub(r"\s*\([^)]*\)$", "", title)  # "Tom Kite (golfer)" -> "Tom Kite"


def fetch_titles(client, source):
    if source["type"] == "wiki_table":
        return titles_from_table(client, source)
    if source["type"] == "wiki_category":
        return titles_from_category(client, source["category"])
    raise ValueError(f"Unknown source type {source['type']}")


def build(refresh=False):
    config = yaml.safe_load((ROOT / "config/categories.yaml").read_text())
    overrides = yaml.safe_load((ROOT / "config/overrides.yaml").read_text()) or {}
    client = CachedClient(refresh=refresh)

    # 1. Collect raw article titles for every Wikipedia-sourced category.
    raw = {}  # category id -> Counter(title -> rows)
    for cat in config["categories"]:
        if cat["source"]["type"] in ("wiki_table", "wiki_category"):
            print(f"fetching {cat['id']}", flush=True)
            raw[cat["id"]] = fetch_titles(client, cat["source"])
            if not raw[cat["id"]]:
                print(f"  WARNING: {cat['id']} returned nothing")
    pool_titles = set()
    for source in config.get("player_pool", []):
        print(f"fetching pool {source.get('category')}", flush=True)
        pool_titles |= set(fetch_titles(client, source))
    college_cfg = config.get("colleges")
    teams = {}
    if college_cfg:
        print("fetching college team categories", flush=True)
        teams = college_teams(client, college_cfg["parents"])
        teams = {t: c for t, c in teams.items() if len(c) >= college_cfg["min_players"]}

    # 2. Resolve titles -> Wikidata IDs, then keep only humans who are golfers.
    all_titles = pool_titles.union(*[set(c) for c in raw.values()], *[set(c) for c in teams.values()])
    print(f"resolving {len(all_titles)} titles to Wikidata", flush=True)
    qid_of = wd.titles_to_qids(client, all_titles)
    print(f"fetching {len(set(qid_of.values()))} Wikidata entities", flush=True)
    entities = wd.get_entities(client, set(qid_of.values()))
    # Some golfers' Wikidata entries lack the "golfer" tag; overrides.yaml can force them in.
    forced = {qid_of[t] for t in overrides.get("golfers") or [] if t in qid_of}
    golfers = {q: e for q, e in entities.items() if wd.is_golfer(e) or q in forced}

    # Home nations for UK golfers (title lookups only; no extra entity fetches).
    country_cfg = config.get("countries", {})
    nation_of = {}
    for nation_qid, cats in (country_cfg.get("home_nations") or {}).items():
        titles = set().union(*[set(titles_from_category(client, c)) for c in cats])
        for qid in wd.titles_to_qids(client, titles).values():
            nation_of[qid] = nation_qid

    # 3. Player records.
    players = {}
    for qid, ent in golfers.items():
        title = ent.get("sitelinks", {}).get("enwiki", {}).get("title")
        name = overrides.get("rename", {}).get(qid) or display_name(title or wd.label(ent) or qid)
        countries = wd.countries(ent)
        if qid in nation_of and (not countries or wd.UK in countries):
            countries = [c for c in countries if c != wd.UK] + [nation_of[qid]]
        players[qid] = {
            "id": qid,
            "name": name,
            "aliases": sorted({a["value"] for a in ent.get("aliases", {}).get("en", [])} - {name}),
            "circuit": wd.circuit(ent),
            "born": wd.claim_year(ent, "P569"),
            "countries": list(dict.fromkeys(countries)),
            "schools": wd.claim_ids(ent, "P69"),
            # How many language Wikipedias cover the player: a free fame proxy,
            # used later as the rarity prior and to rank autocomplete results.
            "fame": len(ent.get("sitelinks", {})),
        }

    # 4. Category memberships (category id -> Counter(qid -> rows)).
    members, unmatched = {}, {}

    def to_qids(titles):
        counts, missing = Counter(), []
        for title, n in titles.items():
            qid = qid_of.get(title)
            if qid in players:
                counts[qid] += n
            else:
                missing.append(title)
        return counts, sorted(missing)

    for cid, titles in raw.items():
        members[cid], unmatched[cid] = to_qids(titles)

    categories = {}
    for cat in config["categories"]:
        src = cat["source"]
        if src["type"] == "union":
            total = Counter()
            for other in src["of"]:
                total.update(members[other])
            members[cat["id"]] = Counter({q: n for q, n in total.items() if n >= src["min_total"]})
        categories[cat["id"]] = {
            "id": cat["id"], "label": cat["label"], "type": cat["type"],
            "circuit": cat.get("circuit", "all"), "group": cat.get("group", cat["id"]),
        }

    # 5. Country categories (Wikidata) and college categories (Wikipedia teams).
    place_ids = {i for p in players.values() for i in p["countries"] + p["schools"]}
    place_labels = {q: wd.label(e) for q, e in wd.get_entities(client, place_ids, "labels").items()}
    place_labels.update({q: l for q, l in wd.COUNTRY_LABELS.items() if q in place_labels})
    by_country = defaultdict(Counter)
    for qid, p in players.items():
        for c in p["countries"]:
            by_country[c][qid] = 1
    for place, counts in by_country.items():
        name = place_labels.get(place)
        if name and len(counts) >= country_cfg.get("min_players", 15):
            cid = f"country_{slug(name)}"
            members[cid] = counts
            categories[cid] = {"id": cid, "label": name, "type": "country", "circuit": "all",
                               "group": "country", "wikidata": place}
    for team, titles in teams.items():
        counts, _ = to_qids(titles)
        if len(counts) >= college_cfg["min_players"]:
            cid = f"college_{slug(team)}"
            members[cid] = counts
            categories[cid] = {"id": cid, "label": team, "type": "college", "circuit": "all",
                               "group": "college"}

    # 6. Manual overrides.
    for cid, qids in (overrides.get("add") or {}).items():
        for q in qids:
            members.setdefault(cid, Counter())[q] += 1
    for cid, qids in (overrides.get("remove") or {}).items():
        for q in qids:
            members.get(cid, Counter()).pop(q, None)

    # 7. Write outputs. Players are sorted most-famous first.
    for p in players.values():
        p["countries"] = [place_labels.get(c, c) for c in p["countries"]]
        p["schools"] = [place_labels.get(s, s) for s in p["schools"]]
    for cid, cat in categories.items():
        cat["count"] = len(members.get(cid, ()))
    player_categories = {cid: sorted(members.get(cid, ())) for cid in categories}
    OUT.mkdir(exist_ok=True)
    dump = lambda name, obj: (OUT / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False))
    dump("players.json", sorted(players.values(), key=lambda p: (-p["fame"], p["name"])))
    dump("categories.json", sorted(categories.values(), key=lambda c: (c["type"], -c["count"])))
    dump("player_categories.json", player_categories)
    dump("circuits.json", config.get("circuits", {}))
    dump("unmatched.json", unmatched)

    by_circuit = Counter(p["circuit"] for p in players.values())
    print(f"\n{len(players)} golfers ({dict(by_circuit)}), {len(categories)} categories "
          f"({client.network_calls} network requests)")
    for cid, cat in categories.items():
        if cat["type"] not in ("country", "college"):
            miss = len(unmatched.get(cid, []))
            print(f"  {cat['circuit']:5} {cid:24} {cat['count']:4} players"
                  + (f"  ({miss} unmatched links)" if miss else ""))
    n_country = sum(c["type"] == "country" for c in categories.values())
    n_college = sum(c["type"] == "college" for c in categories.values())
    print(f"  + {n_country} country categories, {n_college} college categories")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="ignore the cache and re-download")
    build(parser.parse_args().refresh)
