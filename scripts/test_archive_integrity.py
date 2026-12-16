"""No network or 7z binary required. Fixtures use archive paths from TCGCSV."""
import datetime as dt
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ingest


class ArchiveIntegrityTest(unittest.TestCase):
    def pull(self, date, categories, *, bad=None, duplicate=False, empty=None):
        day = dt.date.fromisoformat(date)
        maps = {(cat, gid): (name, 'set', {'7': ('card', False)})
                for cat, name in ingest.CATEGORIES.items() for gid in ('1', '2')}
        store = defaultdict(lambda: defaultdict(dict))
        seen = {(name, 'set', 'card', 'normal'): (ingest.day_num(day), 5)
                for name in ingest.CATEGORIES.values()} if duplicate else {}

        def extract(cmd, **kwargs):
            root = Path(cmd[3][2:]) / date
            for cat in categories:
                base = root / str(cat) / '1'
                base.mkdir(parents=True)
                rows = [] if cat == empty else [{'productId': 7, 'marketPrice': 5}]
                (base / 'prices').write_text(json.dumps({'success': True, 'results': rows}))
                if cat == 3 and bad is not None:
                    second = base.parent / '2'
                    second.mkdir()
                    (second / 'prices').write_text(bad)
            return SimpleNamespace(returncode=0)

        with tempfile.TemporaryDirectory() as tmp, patch.object(ingest, 'download', return_value=True), \
                patch.object(ingest.subprocess, 'run', side_effect=extract):
            ok = ingest.ingest_date(day, maps, store, seen, '7zz', Path(tmp))
        return ok, len(store)

    def test_old_archives_do_not_require_untracked_games(self):
        self.assertEqual(self.pull('2024-02-08', [1, 2, 3, 68, 71]), (True, 5))
        self.assertEqual(self.pull('2024-12-12', [1, 2, 3, 68, 71, 85]), (True, 6))

    def test_accepts_optional_early_data_and_rejects_missing_required_games(self):
        self.assertEqual(self.pull('2024-12-05', [1, 2, 3, 68, 71, 85]), (True, 6))
        self.assertFalse(self.pull('2024-12-12', [1, 2, 3, 68, 71])[0])
        self.assertFalse(self.pull('2025-10-09', [1, 2, 3, 68, 71, 85])[0])
        self.assertFalse(self.pull('2026-12-16', ingest.CATEGORIES, empty=89)[0])

    def test_no_change_is_not_treated_as_no_input(self):
        self.assertEqual(self.pull('2026-12-16', ingest.CATEGORIES, duplicate=True), (True, 0))

    def test_valid_empty_group_is_allowed_but_invalid_group_fails_whole_day(self):
        self.assertTrue(self.pull('2026-12-16', ingest.CATEGORIES, bad='{"results":[]}')[0])
        for bad in ['{broken', '{"results":{}}', '{"success":false,"results":[]}',
                    '{"results":[{}]}', '{"results":[{"productId":7,"marketPrice":-1}]}',
                    '{"results":[{"productId":7,"midPrice":NaN}]}']:
            with self.subTest(bad=bad):
                self.assertFalse(self.pull('2026-12-16', ingest.CATEGORIES, bad=bad)[0])


if __name__ == '__main__':
    unittest.main()
