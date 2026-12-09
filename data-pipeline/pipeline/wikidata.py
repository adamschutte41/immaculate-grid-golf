"""Resolve Wikipedia titles to Wikidata IDs and read structured player facts."""
from .wikipedia import API as WIKIPEDIA_API

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
BATCH = 50

HUMAN = "Q5"
GOLFER_OCCUPATIONS = {"Q13156709", "Q490253"}  # golfer, professional golfer
GOLF_SPORTS = {"Q5377", "Q7248073"}  # golf, professional golf

# Country cleanup. Historical/umbrella states map to the modern one, and UK
# golfers are shown by home nation (how golf itself reports them) when known.
COUNTRY_ALIASES = {
    "Q174193": "Q145",  # United Kingdom of Great Britain and Ireland -> United Kingdom
    "Q161885": "Q145",  # Kingdom of Great Britain -> United Kingdom
    "Q756617": "Q35",   # Kingdom of Denmark -> Denmark
    "Q15180": "Q159",   # Soviet Union -> Russia
    "Q29999": "Q55",    # Kingdom of the Netherlands -> Netherlands
}
COUNTRY_LABELS = {"Q148": "China", "Q30": "United States"}  # nicer than Wikidata's labels
UK = "Q145"
HOME_NATIONS = {"Q21", "Q22", "Q25", "Q26"}  # England, Scotland, Wales, Northern Ireland


def _batches(items, n=BATCH):
    items = sorted(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


def titles_to_qids(client, titles):
    """Map each Wikipedia title to a Wikidata QID, following redirects."""
    result = {}
    for batch in _batches(set(titles)):
        data = client.get_json(WIKIPEDIA_API, {
            "action": "query", "prop": "pageprops", "ppprop": "wikibase_item",
            "redirects": 1, "titles": "|".join(batch),
        })["query"]
        alias = {t: t for t in batch}
        for n in data.get("normalized", []):
            alias[n["from"]] = n["to"]
        redirects = {r["from"]: r["to"] for r in data.get("redirects", [])}
        qid_by_title = {
            p["title"]: p["pageprops"]["wikibase_item"]
            for p in data.get("pages", []) if "pageprops" in p
        }
        for t in batch:
            final = alias[t]
            final = redirects.get(final, final)
            if final in qid_by_title:
                result[t] = qid_by_title[final]
    return result


def get_entities(client, qids, props="labels|aliases|claims|sitelinks"):
    entities = {}
    for batch in _batches(set(qids)):
        data = client.get_json(WIKIDATA_API, {
            "action": "wbgetentities", "ids": "|".join(batch), "props": props,
            "languages": "en", "maxlag": 5,
        })
        entities.update({k: v for k, v in data["entities"].items() if "missing" not in v})
    return entities


def claim_ids(entity, prop):
    out = []
    for c in entity.get("claims", {}).get(prop, []):
        if c.get("rank") == "deprecated":
            continue
        value = c["mainsnak"].get("datavalue", {}).get("value")
        if isinstance(value, dict) and "id" in value:
            out.append(value["id"])
    return out


def claim_year(entity, prop):
    for c in entity.get("claims", {}).get(prop, []):
        value = c["mainsnak"].get("datavalue", {}).get("value")
        if isinstance(value, dict) and "time" in value:
            return int(value["time"][1:5])
    return None


def is_golfer(entity):
    return HUMAN in claim_ids(entity, "P31") and bool(
        GOLFER_OCCUPATIONS & set(claim_ids(entity, "P106"))
        or GOLF_SPORTS & set(claim_ids(entity, "P641"))
    )


MEN = {"Q6581097", "Q2449503"}  # male, trans man
WOMEN = {"Q6581072", "Q1052281"}  # female, trans woman


def circuit(entity):
    """Which circuit's grids a player belongs in: "men", "women", or None if unknown."""
    sex = set(claim_ids(entity, "P21"))
    return "men" if sex & MEN else "women" if sex & WOMEN else None


def countries(entity):
    """Country a golfer plays for: "country for sport" (P1532), else citizenship (P27)."""
    sport, citizen = claim_ids(entity, "P1532"), claim_ids(entity, "P27")
    primary = [COUNTRY_ALIASES.get(c, c) for c in (sport or citizen)]
    if UK in primary:
        nations = [c for c in dict.fromkeys(sport + citizen) if c in HOME_NATIONS]
        if nations:
            primary = [c for c in primary if c != UK] + nations
    return list(dict.fromkeys(primary))


def label(entity):
    return entity.get("labels", {}).get("en", {}).get("value")
