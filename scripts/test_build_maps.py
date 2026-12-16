"""Offline regression coverage for the scheduled set mapper."""
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import build_maps as m


class DailyMappingTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.maps = Path(temp)
        self.enterContext(patch.multiple(m, MAPS=self.maps, NEW_ONLY=True,
                                         RETRY_UNMATCHED=False,
                                         CATEGORIES={68: "one-piece", 85: "pokemon-ja"}))
        self.enterContext(patch.object(m.time, "sleep"))
        self.old = {"68": {"10": "OP-01"}, "85": {}}
        m.save_json(self.maps / "groups.json", self.old)
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def run_mapper(self, routes):
        def fetch(url):
            value = routes[url]
            if isinstance(value, Exception):
                raise value
            return value
        with patch.object(m, "fetch_json", side_effect=fetch):
            return m.main()

    def groups(self):
        return m.load_json(self.maps / "groups.json", {})

    def test_catalog_timeout_does_not_block_other_games(self):
        self.assertEqual(self.run_mapper({
            f"{m.TCGCSV}/68/groups": {"results": [{"groupId": 11, "abbreviation": "OP02"}]},
            "https://optcgapi.com/api/allSets/": URLError(TimeoutError()),
            f"{m.TCGCSV}/85/groups": {"results": [{"groupId": 22, "abbreviation": "SV1"}]},
            f"{m.TCGCSV}/85/22/products": {"results": [{"productId": 42, "extendedData": [
                {"name": "Number", "value": "001/100"}]}]},
        }), 0)
        self.assertEqual(self.groups()["68"], {"10": "OP-01"})
        self.assertEqual(self.groups()["85"], {"22": "sv1"})
        self.assertEqual(m.load_json(self.maps / "products/pokemon-ja/sv1.json", {}),
                         {"42": ["1", 0]})
        self.assertIn("Mapping deferred until the next run: one-piece", self.stderr.getvalue())

    def test_no_new_groups_skips_the_catalog(self):
        self.assertEqual(self.run_mapper({
            f"{m.TCGCSV}/68/groups": {"results": [{"groupId": 10}]},
            f"{m.TCGCSV}/85/groups": {"results": []},
        }), 0)
        self.assertEqual(self.groups(), self.old)

    def test_product_timeout_is_retried_next_run(self):
        routes = {
            f"{m.TCGCSV}/68/groups": {"results": []},
            f"{m.TCGCSV}/85/groups": {"results": [{"groupId": 22, "abbreviation": "SV1"}]},
            f"{m.TCGCSV}/85/22/products": URLError(TimeoutError()),
        }
        self.assertEqual(self.run_mapper(routes), 0)
        self.assertNotIn("22", self.groups()["85"])
        routes[f"{m.TCGCSV}/85/22/products"] = {"results": []}
        self.assertEqual(self.run_mapper(routes), 0)
        self.assertEqual(self.groups()["85"]["22"], "sv1")

    def test_english_catalog_updates_a_previous_miss_without_rewriting_known_groups(self):
        self.old["3"] = {"10": "base1", "24837": None}
        m.save_json(self.maps / "groups.json", self.old)
        catalog = [{"id": f"set{i}", "name": f"Set {i}"} for i in range(100)]
        catalog += [
            {"id": "me55", "name": "30th Celebration"},
            {"id": "x-30c", "name": "ME: 30th Celebration"},
            {"id": "me55c", "name": "30th Celebration: Classic Collection"},
        ]
        routes = {
            f"{m.TCGCSV}/3/groups": {"results": [
                {"groupId": 10, "name": "Base Set"},
                {"groupId": 24837, "name": "ME: 30th Celebration Classic Collection"},
            ]},
            m.POKEMON_SETS: catalog,
            f"{m.TCGCSV}/3/24837/products": {"results": []},
        }
        with patch.object(m, "CATEGORIES", {3: "pokemon"}):
            self.assertEqual(self.run_mapper(routes), 0)
            self.assertIsNone(self.groups()["3"]["24837"])
            routes[f"{m.TCGCSV}/3/24837/products"]["results"] = [
                {"productId": 42, "extendedData": [
                    {"name": "Number", "value": "001/030"}]}
            ]
            self.assertEqual(self.run_mapper(routes), 0)
        self.assertEqual(self.groups()["3"], {"10": "base1", "24837": "me55c"})
        self.assertEqual(m.load_json(self.maps / "products/pokemon/me55c.json", {}),
                         {"42": ["1", 0]})

    def test_ygo_preannouncement_is_retried_without_overwriting_existing_maps(self):
        self.old["2"] = {"24707": "magnificent-monsters", "42": "ready"}
        m.save_json(self.maps / "groups.json", self.old)
        ready = self.maps / "products/yugioh/ready.json"
        m.save_json(ready, {"87": ["COMPLETE-EN000", 0]})
        target = self.maps / "products/yugioh/magnificent-monsters.json"
        endpoint = f"{m.TCGCSV}/2/24707/products"
        routes = {
            f"{m.TCGCSV}/2/groups": {"results": [
                {"groupId": 24707, "name": "Changed catalog display name"},
                {"groupId": 42, "name": "Ready"},
            ]},
            endpoint: {"results": []},
        }
        with patch.object(m, "CATEGORIES", {2: "yugioh"}):
            self.assertEqual(self.run_mapper(routes), 0)
            self.assertFalse(target.exists())
            m.save_json(target, {})
            routes[endpoint]["results"] = [
                {"productId": pid, "name": name, "extendedData": [{"name": "Number", "value": num}]}
                for pid, name, num in [(1, "A", "MAMO-EN001"), (714622, "B (GMR)", "MAMO-EN012"),
                                       (714723, "B", "MAMO-EN012"), (77, "Unknown", "N/A")]]
            self.assertEqual(self.run_mapper(routes), 0)
            got = m.load_json(target, {})
            self.assertEqual(got["1"], ["MAMO-EN001", 0])
            self.assertEqual(got["714622"], ["MAMO-EN012", 1])
            self.assertEqual(got["714723"], ["MAMO-EN012", 1])
            self.assertNotIn("77", got)
            self.assertEqual(m.load_json(ready, {}), {"87": ["COMPLETE-EN000", 0]})
            self.assertEqual(self.groups(), self.old)
            del routes[endpoint]
            self.assertEqual(self.run_mapper(routes), 0)

    def test_explicit_rebuild_still_raises_on_catalog_timeout(self):
        with patch.object(m, "NEW_ONLY", False), self.assertRaises(URLError):
            self.run_mapper({
                f"{m.TCGCSV}/68/groups": {"results": [{"groupId": 10}]},
                "https://optcgapi.com/api/allSets/": URLError(TimeoutError()),
            })


if __name__ == "__main__":
    unittest.main()
