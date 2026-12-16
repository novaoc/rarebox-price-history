import datetime as dt
import sys
import unittest
from unittest.mock import patch
import ingest


class ArchiveDatesTest(unittest.TestCase):
    def test_today_fallback_flushes_the_actual_observation_date(self):
        today = dt.date.today()
        yesterday = today - dt.timedelta(days=1)
        with (patch.object(sys, 'argv', ['ingest.py', '--today']),
              patch.object(ingest, 'sevenzip', return_value='7z'),
              patch.object(ingest, 'load_product_maps', return_value={}),
              patch.object(ingest, 'ingest_date', side_effect=[False, True]) as pulls,
              patch.object(ingest, 'flush') as flush):
            self.assertEqual(ingest.main(), 0)
            self.assertEqual([c.args[0] for c in pulls.call_args_list], [today, yesterday])
            self.assertEqual(flush.call_args.args[1], yesterday)

    def test_missing_backfill_archive_prevents_partial_write(self):
        with (patch.object(sys, 'argv', ['ingest.py', '--backfill', '--dates', '2026-10-01,2026-10-08']),
              patch.object(ingest, 'sevenzip', return_value='7z'),
              patch.object(ingest, 'load_product_maps', return_value={}),
              patch.object(ingest, 'ingest_date', side_effect=[True, False]),
              patch.object(ingest, 'flush') as flush):
            self.assertEqual(ingest.main(), 1)
            flush.assert_not_called()
