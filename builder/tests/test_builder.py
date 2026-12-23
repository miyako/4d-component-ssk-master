import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from ssk import build, checks, comment_links, kisai, masters, reconcile, rvlb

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
        cls.built, _ = build.build(data, legacy=True, **cls.options)

    def test_identical_to_the_release(self):
        for name, digest in RELEASED.items():
            with self.subTest(name):
                self.assertEqual(hashlib.sha256(rvlb.dumps(self.built[name])).hexdigest(), digest)


class CurrentData(unittest.TestCase):
    """The data in this checkout against the newest official 全件 files."""

    @classmethod
    def setUpClass(cls):
        cls.data = ROOT / 'DATA'
        cls.result, cls.problems = build.build(cls.data)

    def test_matches_the_official_files(self):
        self.assertEqual(reconcile.mismatches(self.data, self.result), [])

    def test_damage_is_found(self):
        name = '特定器材'
        good = self.result[name][name]
        i = next(i for i, r in enumerate(good) if r['項目']['変更区分'] in masters.ACTIVE)
        ended = next(r for r in good if r['項目']['変更区分'] in masters.ENDED)

        def changed(record, **values):
            return {**record, '項目': {**record['項目'], **values}}
        cases = {
            'lost record': good[:i] + good[i + 1:],
            'wrong price': [*good[:i], {**good[i], '新又は現金額': {**good[i]['新又は現金額'], '新又は現金額': '1.00'}},
                            *good[i + 1:]],
            'ended too early': [*good[:i], changed(good[i], 変更区分='9'), *good[i + 1:]],
            'still active': [changed(r, 変更区分='5') if r is ended else r for r in good],
            'duplicate': [*good, good[i]]}
        self.assertEqual(reconcile.compare(self.data, name, good), [])
        for case, records in cases.items():
            with self.subTest(case):
                self.assertEqual(len(reconcile.compare(self.data, name, records)), 1)

    def test_checks_pass(self):
        self.assertEqual(checks.links(self.result), [])
        self.assertEqual(checks.jumps(self.result, ROOT / 'builder' / 'counts.json'), [])

    def test_broken_link_is_found(self):
        box = self.result['医薬品']
        record = {**box['医薬品'][0], '単位': {**box['医薬品'][0]['単位'], 'コード': '999'}}
        damaged = {**self.result, '医薬品': {**box, '医薬品': [record]}}
        self.assertEqual(len(checks.links(damaged)), 1)

    def test_count_jumps_are_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / 'counts.json'
            self.assertEqual(len(checks.jumps(self.result, baseline)), 1)  # no baseline yet
            checks.accept(self.result, baseline)
            self.assertEqual(checks.jumps(self.result, baseline), [])

            def without(name, n):
                box = self.result[name]
                return {**self.result, name: {**box, name: box[name][n:]}}
            self.assertEqual(len(checks.jumps(without('単位', 1), baseline)), 1)
            # lost records, all records and active records
            self.assertEqual(len(checks.jumps(without('地方公費', 1000), baseline)), 3)
            kisai_box = {**self.result['記載事項等'], '記載事項等': [], '診療行為コード': {}}
            self.assertEqual(len(checks.jumps({**self.result, '記載事項等': kisai_box}, baseline)), 2)

    def test_no_active_record_has_an_end_date(self):
        for name in masters.END_DATE:
            with self.subTest(name):
                self.assertEqual([r[name + 'コード'] for r in self.result[name][name]
                                  if r['項目']['変更区分'] in masters.ACTIVE
                                  and r['項目']['廃止年月日'] != '99999999'], [])

    def test_codes_and_references_resolve(self):
        for name, box in self.result.items():
            for code, ref in box['code'].items():
                record = box[name][int(ref.path.rsplit('/', 1)[1])]
                self.assertEqual(build.code_of(name, record), code)

    def test_comments_match_the_official_table(self):
        rows = masters.read_csv(masters.newest(self.data, comment_links.TABLE)[-1])
        box = self.result['記載事項等']
        self.assertEqual(comment_links.mismatches(rows, box), [])
        code = next(iter(box['診療行為コード']))
        fewer = {**box, '診療行為コード': {k: v for k, v in box['診療行為コード'].items() if k != code}}
        self.assertTrue(comment_links.mismatches(rows, fewer))
        self.assertTrue(comment_links.mismatches(rows[1:], box))

    def test_medicines_get_the_comments_of_their_name(self):
        box = self.result['記載事項等']
        path = masters.newest(self.data, comment_links.MEDICINES)[-1]
        listed = {(n, c) for _, names, entries in comment_links.medicine_items(path)
                  for n in names for _, _, codes in entries for c in codes}
        got = {}
        for code, refs in box['診療行為コード'].items():
            items = [box['記載事項等'][int(ref.path.rsplit('/', 1)[1])] for ref in refs]
            if items[0]['別表'] == 'Ⅱ':
                got[code] = {comment_links.comment_code(c) for i in items for e in i['記載事項']
                             for step in e['steps'] for c in step}
        self.assertTrue(got.keys() <= self.result['医薬品']['code'].keys())
        for name in ('アイモビーグ皮下注７０ｍｇペン', 'オルプロリクス静注用４０００'):
            found = [r['医薬品コード'] for r in self.result['医薬品']['医薬品']
                     if r['医薬品コード'] in got and (r['後発品'] or {}).get('品名') == name]
            with self.subTest(name):
                self.assertEqual(len(found), 1)
                self.assertEqual(got[found[0]], {c for n, c in listed if n == name})

    def test_medicines_come_after_the_other_items(self):
        marks = [r['別表'] for r in self.result['記載事項等']['記載事項等']]
        self.assertEqual(marks, sorted(marks, key='ⅠⅣⅡ'.index))

    def test_every_subsidy_has_plausible_values(self):
        for r in self.result['地方公費']['地方公費']:
            item = r['項目']
            with self.subTest(r['都道府県コード'], number=item['保険番号']):
                self.assertTrue(r['短縮制度名'])
                self.assertLessEqual(item['年齢開始'], item['年齢終了'])
                self.assertIn(item['点数単価'], (0, 10))
                self.assertIn(item['保険公費種別区分'], (2, 3, 7))
                self.assertTrue(all(len(n) == 3 for n in item['限定保険番号']))


class Layout(unittest.TestCase):
    """Damage one source file at a time in a copy of the newest series."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.data = Path(tmp.name)
        (cls.data / 'r08').mkdir()
        for pattern in ('t_*.csv', 't_*.zip', 'z_*', 'b_*', 'rezept-*', 'tp*_03.xlsx', 'ippan*',
                        's_ALL*', 's_20261201*', 'y_ALL20261214*', 'c_ALL*', 'ck_*', 'beppyo*'):
            for p in (ROOT / 'DATA' / 'r08').glob(pattern):
                shutil.copy(p, cls.data / 'r08')

    def test_current_files_pass(self):
        self.assertEqual(checks.layout(self.data), [])

    def test_damage_is_found(self):
        path = self.data / 'r08' / 't_20261130.csv'
        good = path.read_bytes()
        self.addCleanup(path.write_bytes, good)
        first, rest = good.split(b'\r\n', 1)
        cells = first.split(b',')

        def cell(i, value):
            return b','.join([*cells[:i], value, *cells[i + 1:]])
        for case, line in {'extra column': first + b',0', 'data in an unused column': cell(33, b'7'),
                           'other master': cell(1, b'S'), 'bad code': cell(2, b'12')}.items():
            path.write_bytes(line + b'\r\n' + rest)
            with self.subTest(case):
                self.assertEqual(len(checks.layout(self.data)), 1)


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
    def upsert(self, *files, full=(), drift=None):
        """Import the files in order; the indexes in full are 全件 files."""
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i, rows in enumerate(files):
                paths.append(Path(tmp) / f't_2024010{i + 1}.csv')
                paths[-1].write_bytes('\r\n'.join(','.join(r) for r in rows).encode('cp932'))
            whole = {paths[i] for i in full}
            return list(masters.upsert('特定器材', paths, full=whole.__contains__, drift=drift).values())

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

    def test_full_file_overwrites_blanks_and_ends_what_it_omits(self):
        kept, gone = self.upsert([self.row('3', '1', '旧'), self.row('3', '2', '名称')],
                                 [self.row('0', '1', '')], full=[1])
        self.assertEqual(kept['特定器材名・規格名']['漢字名称'], '')
        self.assertEqual((gone['項目']['変更区分'], gone['特定器材名・規格名']['漢字名称']), ('9', '名称'))

    def test_drift_lists_what_the_patches_missed(self):
        drift = []
        self.upsert([self.row('3', '1', '旧'), self.row('3', '2')],
                    [self.row('0', '1', '新'), self.row('0', '3')], full=[1], drift=drift)
        entry, = drift
        self.assertEqual((entry['missing'], entry['extra'], list(entry['fields'].values())), (['3'], ['2'], [1]))

    def test_unlisted_record_takes_the_transition_date(self):
        limited = self.row('3', '2')
        limited[28] = '20240331'
        _, gone = self.upsert([self.row('3', '1'), limited], [self.row('0', '1')], full=[1])
        self.assertEqual(gone['項目']['廃止年月日'], '20240331')

    def test_unknown_change_type_stops(self):
        with self.assertRaises(ValueError):
            self.upsert([self.row('7', '1')])

    def test_number_like_4d(self):
        for text, value in (('', 0), ('1,234.5', 1234.5), ('65-999', 65), ('本人', 0), ('-3', -3)):
            self.assertEqual(masters.number(text), value)


class CommentLinks(unittest.TestCase):
    """Two 診療行為 of one 項番: the second one takes an extra comment."""

    @staticmethod
    def row(kind, item, branch, code, comment, change='0', condition='01'):
        row = [''] * 30
        row[0], row[1], row[2], row[4], row[5], row[8] = change, kind, item, branch, code, comment
        row[11], row[13:17] = '20260601', [condition, '0', '0', '000']
        return row

    def build(self, *rows):
        comments = [{'コメントコード': {'区分': '8', 'パターン': '20', '番号': str(i)}} for i in range(1, 5)]
        items = {'1': comment_links.Item('1', 'A000', '初診料', [
            comment_links.Entry('（甲の場合）\n選択すること。', ['820000002', '820000001']),
            comment_links.Entry('乙を記載すること。', ['820000003'])])}
        with mock.patch.object(comment_links, 'read_items', lambda path, sheet: dict(items) if path else {}):
            return comment_links.build(rows, {'1': True, '8': None}, comments)

    def test_each_code_gets_its_own_comments(self):
        both = [self.row('1', '0001', '01', c, k) for k in ('820000001', '820000002') for c in 'ab']
        items, index, problems = self.build(*both, self.row('1', '0001', '02', 'b', '820000003'),
                                            self.row('1', '0001', '02', 'a', '820000003', change='9'))
        self.assertEqual((index, problems), ({'a': [0], 'b': [1]}, []))
        self.assertEqual([len(i['記載事項']) for i in items], [1, 2])
        first = items[0]['記載事項'][0]
        self.assertEqual((first['qualifier'], first['message']), ('甲の', '選択すること。'))
        self.assertEqual([[c['コメントコード']['番号'] for c in s] for s in first['steps']], [['2', '1']])
        self.assertEqual(first['条件'][0]['条件区分'], '01')

    def test_comment_without_instruction_is_kept_and_reported(self):
        items, _, problems = self.build(self.row('1', '0009', '00', 'a', '820000004'))
        self.assertEqual(len(items[0]['記載事項'][0]['steps']), 1)
        self.assertEqual(len(problems), 3)

    def test_unknown_comment_stops(self):
        with self.assertRaises(ValueError):
            self.build(self.row('1', '0001', '01', 'a', '820000009'))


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

    def test_verify_rejects_other_or_empty_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'a.zip'
            blob = rvlb.dumps(build.container('単位', [{'単位コード': '1', '内容': '分'}]))
            empty = rvlb.dumps(build.container('単位', []))
            build.write_zip(p, '単位', blob)
            build.verify_zip(p, '単位', blob, 1)
            with self.assertRaises(ValueError):
                build.verify_zip(p, '単位', empty, 0)
            build.write_zip(p, '単位', empty)
            with self.assertRaises(ValueError):
                build.verify_zip(p, '単位', empty, 0)


if __name__ == '__main__':
    unittest.main()
