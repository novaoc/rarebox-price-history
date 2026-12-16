"""Offline regression coverage for Magic's exact printing identity."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import build_maps as maps


def printing(pid, number, set_key="msh", **kwargs):
    return {"set": set_key, "tcgplayer_id": pid, "collector_number": number, **kwargs}


def product(pid, number=None):
    return {"productId": pid, "extendedData": [{"name": "Number", "value": number}]}


def page(*cards, has_more=False):
    return {"data": list(cards), "has_more": has_more}


class MagicProductMapTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(maps.time, "sleep"))

    def test_joins_verified_print_across_pages_even_when_provider_number_is_stale(self):
        with patch.object(maps, "fetch_json", side_effect=[
            page(printing(696657, "76"), has_more=True),
            page(printing(696990, "78"), printing(696886, "335")),
        ]) as fetch:
            self.assertEqual(maps.mtg_product_map("msh", [
                product(696657, "78"), product(696990, "78"), product(696886, "228"),
                product(9999, "76"),
            ]), {"696657": ["76", 0], "696990": ["78", 0], "696886": ["335", 0]})
            self.assertIn("page=1", fetch.call_args_list[0].args[0])
            self.assertIn("page=2", fetch.call_args_list[1].args[0])

    def test_holds_out_ambiguous_numbers_and_ids_instead_of_choosing_one(self):
        with patch.object(maps, "fetch_json", return_value=page(
            printing(50, "1"), printing(50, "2"),
            printing(60, "6"), printing(60, "6"), printing(61, "6"),
            printing(70, "7", tcgplayer_etched_id=71),
            printing(80, "84a"), printing(80, "84a"),
        )):
            self.assertEqual(maps.mtg_product_map("msh", [product(n) for n in (50, 60, 61, 70, 71, 80)]),
                             {"70": ["7", 0], "80": ["84a", 0]})

    def test_does_not_accept_a_print_from_a_different_set(self):
        with patch.object(maps, "fetch_json", return_value=page(printing(50, "1", set_key="other"))):
            with self.assertRaises(ValueError):
                maps.mtg_product_map("msh", [product(50, "1")])

    def test_partial_catalog_is_not_written_and_daily_retries(self):
        with tempfile.TemporaryDirectory() as scratch:
            paths = Path(scratch)
            output = paths / "products/mtg/msh.json"
            rules = paths / "groups.json"
            routes = {
                f"{maps.TCGCSV}/1/groups": {"results": [{"abbreviation": "MSH", "groupId": 24553}]},
                "https://api.scryfall.com/sets": {"data": [{"code": "msh"}]},
                f"{maps.TCGCSV}/1/24553/products": {"results": [product(696657, "78")]},
                "https://api.scryfall.com/cards/search?q=set%3Amsh&unique=prints&page=1":
                    page(printing(696657, "76"), has_more=True),
                "https://api.scryfall.com/cards/search?q=set%3Amsh&unique=prints&page=2":
                    URLError("Scryfall temporarily unavailable"),
            }

            def fetch(url):
                value = routes[url]
                if isinstance(value, Exception):
                    raise value
                return value

            with (patch.multiple(maps, CATEGORIES={1: "mtg"}, MAPS=paths, NEW_ONLY=True, RETRY_UNMATCHED=False),
                  patch.object(maps, "fetch_json", side_effect=fetch)):
                self.assertEqual(maps.main(), 0)
                self.assertFalse(output.exists())
                self.assertEqual(maps.load_json(rules, {}), {"1": {}})
                routes["https://api.scryfall.com/cards/search?q=set%3Amsh&unique=prints&page=2"] = (
                    page(printing(696990, "78"))
                )
                self.assertEqual(maps.main(), 0)
                self.assertEqual(maps.load_json(output, {}), {"696657": ["76", 0]})
                self.assertEqual(maps.load_json(rules, {}), {"1": {"24553": "msh"}})
                # A second group sharing the code must not overwrite the mapped group.
                routes[f"{maps.TCGCSV}/1/groups"]["results"].append({"abbreviation": "MSH", "groupId": 24554})
                self.assertEqual(maps.main(), 0)
                self.assertEqual(maps.load_json(output, {}), {"696657": ["76", 0]})
                self.assertEqual(maps.load_json(rules, {}), {"1": {"24553": "msh"}})


if __name__ == "__main__":
    unittest.main()
