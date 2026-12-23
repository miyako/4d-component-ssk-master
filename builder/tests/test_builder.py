import hashlib
import io
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from ssk import build, kisai, masters, rvlb

ROOT = Path(__file__).resolve().parents[2]

# SHA-256 of the .data files released in 0.1.64 (記載事項等: 0.1.62, because
# 0.1.64 shipped it empty). Both were built from the same DATA folder.
RELEASED = {
    'コメント': '8cd005264470aa51e8d8e494b095417b815ac5ace7f5a257606f67e2cef2f21b',
    '医薬品': '941232ec75baf0fb994c7cbe8f9c45b97c3598b6a37e8959a9758e1609aed567',
    '記載事項等': 'c569bf6a1846af2f14368429bda73befc82e7c931a60950d67945aa7d1a75682',
    '修飾語': '8d373b23550e2dfa47efe50f59dd969af41569f336f707b7da4d41a0590df5d9',
    '傷病名': '63e1ab3baccd335d025901fb602245be7a6a79f703712d981d49390cb75f0efb',
    '診療行為': 'f007d1b86c97094cb5bd93be000c1804bf8a81b4a02858f5b86f75fa69d9ce8d',
    '単位': '8298c17f03991d07d29de4f833ae0a3c13876c2c7cc84cfcfb54ab359ea82874',
    '地方公費': '7d8dd996df1cfcb26eedeadbcbf0ba51f4e4eeae67443fc435e4dfd8f662150f',
    '特定器材': 'aa9b903987416966001777ff363b343c0ccbc847c13c8387e79b7a570ed5bfb0',
}
# The release runner listed these files unsorted, which decided the ID numbers.
PRICE_ORDER = ('02', '03', '01')
SUBSIDY_ORDER = [int(n) for n in (
    '47 28 32 27 5 22 43 12 1 15 20 46 23 4 35 14 31 24 33 41 39 30 38 40 44 7 2 19 25 6 42 26 '
    '16 29 13 45 21 9 8 11 18 34 37 36 3 17 10').split()]


class ReleasedData(unittest.TestCase):
    """Rebuild release 0.1.64 from the DATA folder of its git tag."""

    @classmethod
    def setUpClass(cls):
        done = subprocess.run(['git', '-C', str(ROOT), 'archive', '0.1.64', 'DATA'], capture_output=True)
        if done.returncode:
            raise unittest.SkipTest('git tag 0.1.64 is not available (fetch tags to run this test)')
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
            tar.extractall(cls.tmp.name, filter='data')
        data = Path(cls.tmp.name) / 'DATA'
        cls.options = {
            'price_files': [next(data.glob(f'tp*_{n}.xlsx')) for n in PRICE_ORDER],
            'subsidy_files': sorted((data / '地方公費').glob('*.xlsx'),
                                    key=lambda p: SUBSIDY_ORDER.index(masters._prefecture(p)))}
        cls.data = data
        cls.old, _ = build.build(data, fix_end_date=False, **cls.options)
        cls.new, _ = build.build(data, **cls.options)

    def test_identical_to_the_release(self):
        for name, digest in RELEASED.items():
            with self.subTest(name):
                self.assertEqual(hashlib.sha256(rvlb.dumps(self.old[name])).hexdigest(), digest)

    def test_end_date_fix_changes_nothing_else(self):
        edited_later = []
        for name in build.ASSETS.values():
            if name == '記載事項等':  # embeds copies of the records compared here
                continue
            for old, new in zip(self.old[name][name], self.new[name][name], strict=True):
                if old != new:
                    # 18 診療行為 ended on 2024-05-31 and were edited afterwards by a
                    # 差分 that left the date blank, so they are 変更区分 5.
                    if old['項目']['変更区分'] not in masters.ENDED:
                        edited_later.append((old['項目']['変更区分'], new['項目']['廃止年月日']))
                    end = {'廃止年月日': new['項目']['廃止年月日']}
                    self.assertEqual({**old, '項目': {**old['項目'], **end}}, new)
        self.assertEqual(edited_later, [('5', '20240531')] * 18)

    def test_ended_records_have_an_end_date(self):
        for name, allowed in (('医薬品', 0), ('特定器材', 0), ('診療行為', 8)):
            open_ended = [r for r in self.new[name][name] if r['項目']['変更区分'] in masters.ENDED
                          and r['項目']['廃止年月日'] == '99999999']
            with self.subTest(name):
                self.assertLessEqual(len(open_ended), allowed)


class Format(unittest.TestCase):
    def test_round_trip(self):
        value = {'a': [None, '𠮷野', 1.5, {'b': ''}], 'r': rvlb.Ref('#/a/3'), rvlb.NATIVE: rvlb.EXPORT_CLASS}
        self.assertEqual(rvlb.loads(rvlb.dumps(value)), value)

    def test_rejects_damage(self):
        blob = rvlb.dumps({'a': 'x'})
        for bad in (blob[:-1], blob + b'\0', b'x' + blob):
            with self.assertRaises(ValueError):
                rvlb.loads(bad)


class Merge(unittest.TestCase):
    def upsert(self, *files):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, rows in enumerate(files):
                paths.append(Path(tmp) / f't_2024010{i + 1}.csv')
                paths[-1].write_bytes('\r\n'.join(','.join(r) for r in rows).encode('cp932'))
            return masters.upsert('特定器材', paths)

    @staticmethod
    def row(change, code, name='', end='99999999'):
        row = [''] * 38
        row[0], row[2], row[4], row[29] = change, code, name, end
        return row

    def test_blank_means_unchanged(self):
        record, = self.upsert([self.row('3', '1', '名称')], [self.row('5', '1')])
        self.assertEqual(record['特定器材名・規格名']['漢字名称'], '名称')
        self.assertEqual(record['項目']['変更区分'], '5')

    def test_ending_keeps_the_record_and_sets_the_date(self):
        record, = self.upsert([self.row('3', '1', '名称')], [self.row('9', '1', '別名', '20240331')])
        self.assertEqual(record['特定器材名・規格名']['漢字名称'], '名称')
        self.assertEqual(record['項目']['廃止年月日'], '20240331')

    def test_ending_an_unknown_record_is_ignored(self):
        self.assertEqual(self.upsert([self.row('9', '1')]), [])

    def test_unknown_change_type_stops(self):
        with self.assertRaises(ValueError):
            self.upsert([self.row('7', '1')])

    def test_number_like_4d(self):
        for text, value in (('', 0), ('1,234.5', 1234.5), ('65-999', 65), ('本人', 0), ('-3', -3)):
            self.assertEqual(masters.number(text), value)


class Names(unittest.TestCase):
    def test_wildcard_and_width(self):
        test = kisai.matcher('ABC@')
        self.assertTrue(test(kisai.fold('ａｂｃ検査')))
        self.assertFalse(test(kisai.fold('xabc')))


class Zip(unittest.TestCase):
    def test_lzma_and_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'a.zip', Path(tmp) / 'b.zip'
            for p in (a, b):
                build.write_zip(p, '単位', b'data')
            self.assertEqual(a.read_bytes(), b.read_bytes())
            with zipfile.ZipFile(a) as z:
                info, = z.infolist()
                self.assertEqual((info.filename, info.compress_type), ('単位.data', zipfile.ZIP_LZMA))


if __name__ == '__main__':
    unittest.main()
