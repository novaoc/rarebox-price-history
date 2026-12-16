#!/usr/bin/env python3
"""Build the join tables between TCGplayer (tcgcsv) and the card APIs the
Rarebox app uses. Two outputs:

  maps/groups.json
      { "<categoryId>": { "<groupId>": "<setKey>" } }
  maps/products/{game}/{setKey}.json
      { "<productId>": ["<cardKey>", isVariant ? 1 : 0] }

setKey per game matches what the app can derive:
  pokemon     pokemontcg.io set id (sv8, base1) — joined by set NAME
  pokemon-ja  tcgdex set id — tcgplayer group abbreviation IS the tcgdex id
  mtg         Scryfall set code; product IDs joined to exact Scryfall printings
  lorcana     lorcast set code — joined by set name
  one-piece   optcgapi set_id — abbreviation "OP01"→"OP-01", name fallback
  yugioh      slug(group name) — the app slugs ygoprodeck set_name the same way
  riftbound   riftcodex set_id — group abbreviation (OGN/UNL/...), name fallback

Run with --new-only for new groups and outstanding catalog/product repairs.
Existing complete mappings are preserved.
"""

import re
import sys
import time
from urllib.parse import urlencode

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import (  # noqa: E402
    CATEGORIES, MAPS, TCGCSV, err, fetch_json, is_variant_name, load_json, log,
    norm_name, norm_number, product_number, save_json, slug,
)

NEW_ONLY = "--new-only" in sys.argv
RETRY_UNMATCHED = "--retry-unmatched" in sys.argv

# Hand-checked exceptions where name joining fails (extend as logged)
POKEMON_NAME_FIXES = {
    "scarlet and violet base set": "scarlet and violet",
    "sword and shield base set": "sword and shield",
    "sun and moon base set": "sun and moon",
    "xy base set": "xy",
    "black and white base set": "black and white",
    "scarlet and violet 151": "151",
    "base set": "base",
    "scarlet and violet promo cards": "scarlet and violet black star promos",
    "sword and shield promo cards": "swsh black star promos",
    "sun and moon promo cards": "sm black star promos",
    "xy promo cards": "xy black star promos",
    "black and white promo cards": "bw black star promos",
    "trading card game classic": "trading card game classic",
}

# TCGplayer prefixes era tags the API names don't carry ("SM - Team Up")
POKEMON_STRIP_PREFIX = re.compile(r"^(sm|swsh|sv|xy|bw|me|hgss|dp|pl|ex|col)\s+")


POKEMON_SETS = "https://raw.githubusercontent.com/novaoc/rarebox-data/main/catalog/pokemon/sets.json"


def pokemon_set_index():
    sets = fetch_json(POKEMON_SETS)
    if not isinstance(sets, list) or len(sets) < 100:
        raise ValueError("English Pokémon catalog unavailable or incomplete")
    candidates = {}
    for s in sets:
        if s["id"].startswith("x-"):
            continue  # TCGCSV-derived extras can duplicate canonical sets
        name = norm_name(s["name"])
        candidates.setdefault(name, set()).add(s["id"])
    return {name: next(iter(ids)) for name, ids in candidates.items() if len(ids) == 1}


def lorcana_set_index():
    d = fetch_json("https://api.lorcast.com/v0/sets")
    arr = d.get("results", d) or []
    return {norm_name(s["name"]): s["code"] for s in arr}, {s["code"] for s in arr}


def onepiece_set_index():
    arr = fetch_json("https://optcgapi.com/api/allSets/")
    return {norm_name(s["set_name"]): s["set_id"] for s in arr}, {s["set_id"] for s in arr}


def riftbound_set_index():
    d = fetch_json("https://api.riftcodex.com/sets")
    return {norm_name(s["name"]): s["set_id"] for s in d.get("items", [])}, \
           {s["set_id"] for s in d.get("items", [])}


def scryfall_codes():
    d = fetch_json("https://api.scryfall.com/sets")
    codes = {s["code"] for s in d.get("data", [])}
    if not codes:
        raise ValueError("Scryfall set index unavailable or incomplete")
    return codes


def scryfall_product_numbers(set_key):
    """Resolve standard TCGplayer product IDs to this set's exact printings.

    TCGCSV Number values can change after publication. Never use them as
    substitutes for Scryfall's collector numbers, names, or ordering guesses.
    """
    seen = {}
    collisions = set()
    for page in range(1, 25):
        query = urlencode({"q": f"set:{set_key}", "unique": "prints", "page": page})
        listing = fetch_json(f"https://api.scryfall.com/cards/search?{query}")
        cards = listing.get("data")
        if not isinstance(cards, list) or not cards or not isinstance(listing.get("has_more"), bool):
            raise ValueError(f"Incomplete Scryfall print list for {set_key}")
        for card in cards:
            if card.get("set") != set_key:
                raise ValueError(f"Unexpected Scryfall set in print list for {set_key}")
            # Etched-only IDs are not a fallback for this no-finish product map.
            pid = card.get("tcgplayer_id")
            number = (card.get("collector_number") or "").strip().lower()
            if pid and number:
                pid = str(pid)
                if pid in seen and seen[pid] != number:
                    collisions.add(pid)
                seen[pid] = number
        if not listing["has_more"]:
            return {pid: number for pid, number in seen.items() if pid not in collisions}
        time.sleep(0.11)
    raise ValueError(f"Too many pages of Scryfall printings in {set_key}")


def mtg_product_map(set_key, products):
    canonical = scryfall_product_numbers(set_key)
    grouped = {}
    for product in products:
        pid = str(product.get("productId") or "")
        number = canonical.get(pid)
        if number:
            grouped.setdefault(number, set()).add(pid)
    # Format does not tag finish or every product ID in the output chart.
    # Hold out genuine conflicts instead of using name or array-order guesses.
    return {
        next(iter(pids)): [number, 0]
        for number, pids in grouped.items()
        if len(pids) == 1
    }

def map_group(game, g, ctx):
    """Return setKey for a tcgplayer group, or None."""
    abbr = (g.get("abbreviation") or "").strip()
    name = norm_name(g.get("name") or "")
    if game == "pokemon-ja":
        return abbr.lower() if abbr else None
    if game == "mtg":
        code = abbr.lower()
        return code if code in ctx["scry"] else None
    if game == "yugioh":
        return slug(g.get("name") or "")
    if game == "pokemon":
        name = POKEMON_NAME_FIXES.get(name, name)
        hit = ctx["pokemon"].get(name)
        if not hit:
            hit = ctx["pokemon"].get(POKEMON_STRIP_PREFIX.sub("", name))
        if not hit and "promos" in name:
            hit = ctx["pokemon"].get(name.replace("promos", "collection"))
        return hit
    if game == "lorcana":
        hit = ctx["lorcana"].get(name)
        if not hit and abbr and abbr.upper() in ctx["lor_codes"]:
            hit = abbr.upper() if abbr.upper() in ctx["lor_codes"] else None
        if not hit and abbr and abbr in ctx["lor_codes"]:
            hit = abbr
        return hit
    if game == "one-piece":
        m = re.match(r"^(OP|EB|PRB)-?(\d+)$", abbr, re.I)
        if m:
            sid = f"{m.group(1).upper()}-{m.group(2).zfill(2)}"
            if sid in ctx["op_ids"]:
                return sid
        return ctx["one-piece"].get(name)
    if game == "riftbound":
        if abbr and abbr.upper() in ctx["rift_ids"]:
            return abbr.upper()
        return ctx["riftbound"].get(name)
    return None


OP_VARIANT_ALIASES = {"spr": "sp"}


def op_variant_slug(name: str) -> str:
    m = re.search(r"\(((?!.*/)[^)]+)\)\s*$", name or "")
    if not m or not re.search(r"[a-zA-Z]", m.group(1)):
        return ""
    slug = re.sub(r"\s+", "-", m.group(1).strip().lower())
    return OP_VARIANT_ALIASES.get(slug, slug)


def card_key(game, p):
    """Per-game card key from a tcgplayer product. None = not a single card."""
    if game == "mtg":
        raise ValueError("MTG requires the exact Scryfall product join")
    num = product_number(p)
    if game == "riftbound":
        # riftcodex carries tcgplayer_id per printing — key by productId
        return str(p["productId"]) if num else None
    if not num:
        return None
    if game == "one-piece":
        # variant printings (SP/Manga/Alt Art) get suffixed keys matching the
        # app's card ids — they're the cards whose history people actually want
        base = num.split("/")[0].strip().upper()
        v = op_variant_slug(p.get("name", ""))
        return f"{base}#{v}" if v else base
    if game == "yugioh":
        if num.strip().upper() in {"N/A", "N/A.", "-"}:
            return None
        return num.split("/")[0].strip().upper()
    # pokemon / pokemon-ja / lorcana
    return norm_number(num)


def load_set_context(game):
    """Load only the index needed to map this game's pending groups."""
    if game == "pokemon":
        return {"pokemon": pokemon_set_index()}
    if game == "lorcana":
        index, codes = lorcana_set_index()
        return {"lorcana": index, "lor_codes": codes}
    if game == "one-piece":
        index, codes = onepiece_set_index()
        return {"one-piece": index, "op_ids": codes}
    if game == "riftbound":
        index, codes = riftbound_set_index()
        return {"riftbound": index, "rift_ids": codes}
    if game == "mtg":
        return {"scry": scryfall_codes()}
    return {}


def missing_ygo_products(game, set_key):
    # Older runs remembered the set slug even when a newly announced
    # group contained no cards, permanently excluding it from --new-only.
    return (game == "yugioh" and bool(set_key)
            and not load_json(MAPS / "products" / game / f"{set_key}.json", {}))


def main() -> int:
    groups_map = load_json(MAPS / "groups.json", {})
    best_effort = NEW_ONLY and not RETRY_UNMATCHED
    unmatched = []
    skipped = []
    for cat, game in CATEGORIES.items():
        cat_map = groups_map.get(str(cat), {})
        try:
            groups = fetch_json(f"{TCGCSV}/{cat}/groups")["results"]
            if RETRY_UNMATCHED:
                todo = [g for g in groups if cat_map.get(str(g["groupId"])) is None]
            else:
                todo = [g for g in groups if not NEW_ONLY
                        or str(g["groupId"]) not in cat_map
                        or (game in ("pokemon", "mtg") and cat_map[str(g["groupId"])] is None)
                        or missing_ygo_products(game, cat_map.get(str(g["groupId"])))]
            log(f"[{game}] {len(groups)} groups, mapping {len(todo)}")
            if not todo:
                continue
            ctx = load_set_context(game)
        except (OSError, ValueError) as exc:
            if not best_effort:
                raise
            err(f"  [{game}] catalog unavailable ({exc}); keeping existing maps")
            skipped.append(game)
            continue
        groups_map[str(cat)] = cat_map
        for g in todo:
            gid = str(g["groupId"])
            # A repair may fill a missing table, never rename a published group.
            known = cat_map.get(gid) if game == "yugioh" and NEW_ONLY else None
            set_key = known or map_group(game, g, ctx)
            if (game == "yugioh" and NEW_ONLY and not known and set_key in cat_map.values()):
                continue  # another group owns this slug
            if not set_key:
                unmatched.append(f"{game}: {g.get('abbreviation')!r} {g.get('name')!r}")
                cat_map[gid] = None  # English and MTG retry as catalogs catch up
                continue
            if game == "pokemon" and NEW_ONLY and set_key in cat_map.values():
                # The existing product map belongs to a different group.
                continue
            if game == "mtg" and any(owner != gid and mapped == set_key for owner, mapped in cat_map.items()):
                # Do not replace another group's product map even when building all sets.
                continue
            # product map for this set
            try:
                prods = fetch_json(f"{TCGCSV}/{cat}/{g['groupId']}/products")["results"]
            except Exception as e:  # noqa: BLE001
                err(f"  {game}/{set_key}: products fetch failed ({e})")
                # Leave temporary failures pending rather than recording a no-match.
                continue
            if game == "mtg":
                try:
                    pmap = mtg_product_map(set_key, prods)
                except (OSError, ValueError) as exc:
                    if not best_effort:
                        raise
                    err(f"  [{game}] {set_key}: verification unavailable ({exc}); keeping existing map")
                    continue
                if pmap:
                    save_json(MAPS / "products" / game / f"{set_key}.json", pmap)
                    cat_map[gid] = set_key
                # No verified printings yet: retry on the next run.
                time.sleep(0.11)
                continue
            # A printing is only a "variant" to skip when it COLLIDES with another
            # product on the same collector number (e.g. a Mirror Foil sharing the
            # base #). A unique number — secret rares, alt arts, full arts — is its
            # own card people want charted, even if its name has a "(...)" suffix,
            # so keep it. (Riftbound/One Piece key by productId/suffixed id, so
            # every printing is already its own card.)
            by_key = {}
            for p in prods:
                key = card_key(game, p)
                if key:
                    by_key.setdefault(key, []).append(p)
            pmap = {}
            for key, grp in by_key.items():
                if game in ("riftbound", "one-piece") or len(grp) == 1:
                    for p in grp:
                        pmap[str(p["productId"])] = [key, 0]
                    continue
                if game == "yugioh":
                    # Metadata can contain several rarities AND several
                    # artworks of the same rarity at one collector code.
                    # Keep those printings out of the unqualified series.
                    for p in grp:
                        pmap[str(p["productId"])] = [key, 1]
                    continue
                base = next((p for p in grp if not is_variant_name(p.get("name", ""))), grp[0])
                for p in grp:
                    pmap[str(p["productId"])] = [key, 0 if p is base else 1]
            if game in ("pokemon", "yugioh") and not pmap:
                # A set can appear in the catalog before it has numbered products.
                continue
            if pmap:
                save_json(MAPS / "products" / game / f"{set_key}.json", pmap)
            cat_map[gid] = set_key
            time.sleep(0.11)
        save_json(MAPS / "groups.json", groups_map)

    if unmatched:
        log(f"\n{len(unmatched)} unmatched groups (no history for these):")
        for u in unmatched[:60]:
            log(f"  - {u}")
    if skipped:
        err(f"Mapping deferred until the next run: {', '.join(skipped)}")
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
