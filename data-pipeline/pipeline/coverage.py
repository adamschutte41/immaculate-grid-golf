"""Coverage report: are there enough answers for every grid cell?

Reads out/*.json from build.py and writes out/coverage.md with:
  * how many category pairs make a playable cell (>= MIN_ANSWERS answers)
  * how many partners each category has (low = hard to use in grids)
  * a few sample grids generated with the same rules the real generator will use

Writes one report per circuit (out/coverage_men.md, out/coverage_women.md),
including circuits that are switched off in config, so they can be evaluated.

Usage (from data-pipeline/):
    .venv/bin/python -m pipeline.coverage [--circuit men] [--seed 7] [--grids 5]
"""
import argparse
import itertools
import json
import random
from collections import Counter
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "out"

MIN_ANSWERS = 3      # a cell needs at least this many correct answers
MIN_CATEGORY = 5     # ignore tiny categories entirely
SUBSET_LIMIT = 0.9   # skip pairs where one category is (nearly) inside the other
MAX_PER_TYPE = {"country": 2, "college": 2}  # per grid, keeps grids varied


def load(circuit):
    """Categories, memberships and players restricted to one circuit."""
    players = {p["id"]: p for p in json.loads((OUT / "players.json").read_text())
               if p["circuit"] == circuit}
    cats = {c["id"]: c for c in json.loads((OUT / "categories.json").read_text())
            if c["circuit"] in (circuit, "all")}
    members = {k: set(v) & players.keys()
               for k, v in json.loads((OUT / "player_categories.json").read_text()).items() if k in cats}
    usable = {cid for cid, m in members.items() if len(m) >= MIN_CATEGORY}
    return cats, members, players, usable


def pair_ok(a, b, cats, members):
    if cats[a]["group"] == cats[b]["group"]:
        return False
    both = members[a] & members[b]
    if len(both) < MIN_ANSWERS:
        return False
    return len(both) / min(len(members[a]), len(members[b])) < SUBSET_LIMIT


def make_grid(rng, cats, members, usable, partners, tries=5000):
    ids = sorted(usable)
    for _ in range(tries):
        rows = rng.sample(ids, 3)
        cols_pool = [c for c in ids if c not in rows and all(c in partners[r] for r in rows)]
        if len(cols_pool) < 3:
            continue
        cols = rng.sample(cols_pool, 3)
        types = Counter(cats[c]["type"] for c in rows + cols)
        if any(types[t] > n for t, n in MAX_PER_TYPE.items()):
            continue
        if len({cats[c]["type"] for c in rows + cols}) < 3:
            continue  # want a mix: e.g. not six tournaments
        return rows, cols
    return None


def report(circuit, enabled, seed=7, n_grids=5):
    cats, members, players, usable = load(circuit)
    partners = {c: set() for c in usable}
    for a, b in itertools.combinations(sorted(usable), 2):
        if pair_ok(a, b, cats, members):
            partners[a].add(b)
            partners[b].add(a)

    n_pairs = len(usable) * (len(usable) - 1) // 2
    n_ok = sum(len(p) for p in partners.values()) // 2
    lines = [
        f"# Grid coverage report: {circuit}" + ("" if enabled else " (circuit disabled in config)"), "",
        f"- **{len(players)}** golfers, **{len(cats)}** categories "
        f"(**{len(usable)}** with >= {MIN_CATEGORY} players)",
        f"- **{n_ok} / {n_pairs}** category pairs make a playable cell "
        f"(>= {MIN_ANSWERS} answers, different groups, not near-subsets)", "",
        "## Categories", "",
        "| Category | Type | Players | Playable partners |", "|---|---|---:|---:|",
    ]
    order = sorted(usable, key=lambda c: (cats[c]["type"] in ("country", "college"), -len(partners[c])))
    for cid in order:
        c = cats[cid]
        lines.append(f"| {c['label']} | {c['type']} | {len(members[cid])} | {len(partners[cid])} |")
    too_small = sorted(set(cats) - usable)
    if too_small:
        lines += ["", f"Too small to use: {', '.join(cats[c]['label'] for c in too_small)}"]

    rng = random.Random(seed)
    lines += ["", "## Sample grids", "",
              "Each cell: number of correct answers, then the three most famous answers.", ""]
    for i in range(n_grids):
        grid = make_grid(rng, cats, members, usable, partners)
        if not grid:
            lines.append("_Could not generate a grid with these rules._")
            break
        rows, cols = grid
        # Diagnostic: how many cells could one player fill? High = boring grid.
        fits = Counter(q for r in rows for c in cols for q in members[r] & members[c])
        star, n_fit = fits.most_common(1)[0]
        lines += [f"### Grid {i + 1}", "",
                  f"Most versatile answer: {players[star]['name']} fits {n_fit}/9 cells.", "",
                  "| | " + " | ".join(cats[c]["label"] for c in cols) + " |",
                  "|---" * (len(cols) + 1) + "|"]
        for r in rows:
            cells = []
            for c in cols:
                ans = sorted(members[r] & members[c], key=lambda q: -players[q]["fame"])
                cells.append(f"**{len(ans)}**: " + ", ".join(players[q]["name"] for q in ans[:3]))
            lines.append(f"| **{cats[r]['label']}** | " + " | ".join(cells) + " |")
        lines.append("")

    path = OUT / f"coverage_{circuit}.md"
    path.write_text("\n".join(lines) + "\n")
    print(f"{circuit}: {lines[2]}\n{lines[3]}\n  -> {path.relative_to(OUT.parent)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--circuit", help="men or women (default: every circuit in config)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--grids", type=int, default=5)
    args = parser.parse_args()
    circuits = json.loads((OUT / "circuits.json").read_text())
    for name in [args.circuit] if args.circuit else circuits:
        report(name, circuits[name]["enabled"], args.seed, args.grids)
