"""Distinct product IDs may map to the same collector + finish in old maps."""
import datetime as dt
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ingest


class ConflictingProductsTest(unittest.TestCase):
    def pull(self, rows, *, prior=None):
        day = dt.date(2026, 12, 16)
        m = {(1, '24553'): ('mtg', 'msh', {'696657': ('78', False), '696990': ('78', False)})}
        store = defaultdict(lambda: defaultdict(dict))
        key = ('mtg', 'msh', '78', 'normal')
        seen = {key: (ingest.day_num(day) - 1, prior)} if prior is not None else {}

        def extract(cmd, **kwargs):
            target = Path(cmd[3][2:]) / day.isoformat() / '1' / '24553'
            target.mkdir(parents=True)
            (target / 'prices').write_text(json.dumps({'success': True, 'results': [
                {'productId': pid, 'marketPrice': price, 'subTypeName': sub}
                for pid, price, sub in rows]}))
            return SimpleNamespace(returncode=0)

        with tempfile.TemporaryDirectory() as tmp, patch.object(ingest, 'download', return_value=True), \
                patch.object(ingest.subprocess, 'run', side_effect=extract), \
                patch.object(ingest, 'CATEGORIES', {1: 'mtg'}):
            self.assertTrue(ingest.ingest_date(day, m, store, seen, '7zz', Path(tmp)))
        return store.get(('mtg', 'msh'), {}).get('78', {}), seen.get(key)

    def test_conflicts_skip_in_both_orders_and_leave_previous_quote_alone(self):
        quotes = [(696657, 0.15, 'Normal'), (696990, 0.07, 'Normal')]
        for rows in [quotes, reversed(quotes)]:
            actual, last = self.pull(rows, prior=0.15)
            self.assertEqual(actual, {})
            self.assertEqual(last, (ingest.day_num(dt.date(2026, 12, 15)), 0.15))

    def test_identical_quotes_collapse_and_other_finishes_are_independent(self):
        rows = [(696657, 0.15, 'Normal'), (696990, 0.15, 'normal'),
                (696657, 0.28, 'Foil'), (696990, 0.25, 'Foil')]
        actual, _ = self.pull(rows)
        self.assertEqual(actual, {'normal': [[ingest.day_num(dt.date(2026, 12, 16)), 0.15]]})

    def test_provenance_ambiguity_does_not_overwrite_existing_history(self):
        quotes = [(696657, 0.15, 'Normal'), (696990, 0.07, 'Normal')]
        actual, last = self.pull(quotes)
        self.assertEqual(actual, {})
        self.assertIsNone(last)


if __name__ == '__main__':
    unittest.main()
