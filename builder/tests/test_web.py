import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from ssk import build, rvlb, web


class Pack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.zips, self.out = Path(tmp.name) / 'dist', Path(tmp.name) / 'data'
        self.zips.mkdir()
        self.fill('a')

    def fill(self, text):
        for number, name in build.ASSETS.items():
            build.write_zip(self.zips / f'data.{number}.zip', name, rvlb.dumps({'dataClassName': name, name: [text]}))

    def pack(self, live, day):
        return web.pack(self.zips, self.out, live, datetime(2026, 12, day, 20, tzinfo=timezone.utc))

    def test_bundle_has_all_nine_files(self):
        status = self.pack({}, 23)
        self.assertEqual(status, json.loads((self.out / 'status.json').read_text('utf-8')))
        self.assertTrue(status['bundle']['file'].startswith('ssk-master-20261224-'))  # the date in Japan
        with zipfile.ZipFile(self.out / status['bundle']['file']) as z:
            self.assertEqual(z.namelist(), [f'data.{i}.zip' for i in range(1, 10)])
            self.assertEqual(z.read('data.1.zip'), (self.zips / 'data.1.zip').read_bytes())
        self.assertEqual([f['records'] for f in status['files']], [1] * 9)

    def test_date_changes_only_with_the_data(self):
        first = self.pack({}, 1)
        self.assertEqual(self.pack(first, 2), first)
        self.fill('b')
        second = self.pack(first, 3)
        self.assertEqual(second['updated'], '2026-12-03T20:00:00Z')
        self.assertEqual(len(list(self.out.glob('*.zip'))), 1)


if __name__ == '__main__':
    unittest.main()
