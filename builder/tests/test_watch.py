import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from ssk import report, watch


def master(*rows):
    out = io.StringIO()
    csv.writer(out).writerows([*r, *[''] * 20] for r in rows)
    return out.getvalue().encode('cp932')


class Site(watch.Web):
    """A small copy of the official pages."""

    def __init__(self):
        self.files = {}
        self.fetched = []
        for number, letter in watch.KIHON_PAGES.items():
            names = [f'{letter}_ALL20270101.zip'] + ['ck_ALL_20270101.zip'] * (letter == 'c')
            self.kihon(number, *names)
        self.files[watch.PRICES.format(2026)] = ''.join(
            f'<a href="xls/tp20261215-01_0{i}.xlsx">x</a>' for i in (1, 2, 3)).encode()
        self.files[watch.GENERIC.format(26)] = (
            b'<a href="/x/ippanmeishohoumaster_261204.xlsx">x</a><a href="/x/ippanmeishohoumaster_250814.xlsx">x</a>')
        self.files[watch.INSTRUCTIONS] = ''.join(
            f'<a href="/content/{i}.xlsx">{label}［1KB］</a>'
            for i, label in enumerate(('別表Ⅰ', '別表Ⅱ', '別表Ⅳ', '別表Ⅰ（訪問看護）', '別添（別表１）'))).encode()
        self.rousai('令和6年6月改定版', '令和8年6月改定版')

    def kihon(self, number, *names, count=1):
        url = f'{watch.KIHON}kihonmasta_{number}.html'
        self.files[url] = '<meta charset="utf-8"><table>{}</table>'.format(''.join(
            f'<tr><td><a href="f/{n}">改定分</a></td><td>{count}件</td></tr>' for n in names)).encode()

    def rousai(self, *sections):
        self.files[watch.ROUSAI] = ''.join(
            f'<p class="m">・{s}</p><table>' + ''.join(
                f'<tr><td><a href="/content/{i}{j}.csv">{label}［Excel形式：1KB］</a></td><td>令和8年11月4日</td></tr>'
                for j, label in enumerate(watch.ROUSAI_FILES)) + '</table>'
            for i, s in enumerate(sections)).encode()

    def get(self, url):
        self.fetched.append(url)
        return self.files[url] if url in self.files else self.content(url)

    def content(self, url):
        out = io.BytesIO()
        with watch.zipfile.ZipFile(out, 'w') as z:
            z.writestr('xl/workbook.xml' if url.endswith('.xlsx') else 'a.csv', master(['0', 'T', '1']))
        return master(['0', 'T', '1']) if url.endswith('.csv') else out.getvalue()

    def stamp(self, url):
        return {'modified': str(hash(self.files.get(url))), 'size': 1}

    def exists(self, url):
        return url in self.files


class Watch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.site = Path(tmp.name), Site()

    def test_downloads_once(self):
        messages, alerts = watch.update(self.data, self.site)
        self.assertEqual((len(messages), alerts), (17, []))
        self.assertEqual(len(list((self.data / 'r08').iterdir())), 17)
        self.assertIn('ippanmeishohoumaster_261204.xlsx', watch.load_manifest(self.data))
        self.site.fetched.clear()
        self.assertEqual(watch.update(self.data, self.site), ([], []))
        self.assertFalse([u for u in self.site.fetched if not u.endswith('.html')])

    def test_check_only_changes_nothing(self):
        self.assertEqual(len(watch.update(self.data, self.site, dry_run=True)[0]), 17)
        self.assertEqual(list(self.data.iterdir()), [])

    def test_new_replaced_and_short_files(self):
        watch.update(self.data, self.site)
        self.site.kihon('05', 't_ALL20270101.zip', 't_20270101.csv', count=3)
        messages, _ = watch.update(self.data, self.site)
        self.assertEqual(messages, ['t_20270101.csv: new, 1 rows (the page says 3)'])
        self.site.files[watch.KIHON + 'f/t_20270101.csv'] = master(['0', 'T', '1'], ['0', 'T', '2'], ['0', 'T', '3'])
        self.assertEqual(watch.update(self.data, self.site)[0], ['t_20270101.csv: replaced, 3 rows'])

    def test_known_file_is_adopted_silently(self):
        watch.update(self.data, self.site)
        (self.data / 'manifest.json').unlink()
        self.assertEqual(watch.update(self.data, self.site)[0], [])
        self.assertEqual(len(watch.load_manifest(self.data)), 17)

    def test_skipped_file_is_left_alone(self):
        (self.data / 'manifest.json').write_text(json.dumps({'t_ALL20270101.zip': {'skipped': 'x'}}), 'utf-8')
        self.assertEqual(len(watch.update(self.data, self.site)[0]), 16)

    def test_new_price_list_replaces_the_old_one(self):
        watch.update(self.data, self.site)
        page = watch.PRICES.format(2026)
        self.site.files[page] = self.site.files[page].replace(b'tp20261215-01_01', b'tp20270115-01_01')
        watch.update(self.data, self.site)
        self.assertEqual(sorted(p.name for p in (self.data / 'r08').glob('tp*')),
                         ['tp20261215-01_02.xlsx', 'tp20261215-01_03.xlsx', 'tp20270115-01_01.xlsx'])

    def test_new_comment_table_replaces_the_old_one(self):
        watch.update(self.data, self.site)
        self.site.kihon('06', 'c_ALL20270101.zip', 'ck_ALL_20270201.zip', 'ck_ALL_20270101.zip')
        watch.update(self.data, self.site)
        self.assertEqual([p.name for p in (self.data / 'r08').glob('c*')].count('ck_ALL_20270201.zip'), 1)
        self.assertEqual(len(list((self.data / 'r08').glob('ck_*'))), 1)

    def test_rousai_uses_the_section_of_this_series(self):
        self.assertEqual([i.url.rsplit('/', 1)[1] for i in watch.rousai(self.site)], ['10.csv', '11.csv', '12.csv'])

    def test_page_changes_are_reported_and_do_not_stop_the_rest(self):
        self.site.files[watch.GENERIC.format(26)] = b'moved'
        self.site.files[watch.PRICES.format(2027)] = b''
        self.site.rousai('令和8年6月改定版', '令和10年6月改定版')
        messages, alerts = watch.update(self.data, self.site)
        self.assertEqual((len(messages), len(alerts)), (16, 3))

    def test_error_page_is_not_saved(self):
        self.site.files[watch.KIHON + 'f/t_20270101.csv'] = b'<html>busy</html>'
        self.site.kihon('05', 't_ALL20270101.zip', 't_20270101.csv')
        with self.assertRaises(ValueError):
            watch.update(self.data, self.site)
        self.assertFalse((self.data / 'r08' / 't_20270101.csv').exists())

    def test_release_name(self):
        path = self.data / 'package.json'
        path.write_text('{\n\t"version": "1",\n\t"release_name": "2025年9月5日"\n}\n', 'utf-8')
        watch.set_release_name(path, watch.datetime(2027, 1, 4))
        self.assertEqual(path.read_text('utf-8'), '{\n\t"version": "1",\n\t"release_name": "2027年1月4日"\n}\n')


class Report(unittest.TestCase):
    @staticmethod
    def box(*records):
        return {'特定器材': {'特定器材': [
            {'ID': i, '特定器材コード': code, '特定器材名・規格名': {'漢字名称': name},
             '新又は現金額': {'新又は現金額': price}, '項目': {'変更区分': kind, '廃止年月日': end}}
            for i, (code, name, price, kind, end) in enumerate(records)]}}

    def test_compare(self):
        no = '99999999'
        before = self.box(('1', 'a', '10', '0', no), ('2', 'b', '10', '0', no), ('3', 'c', '10', '0', no),
                          ('4', 'd', '10', '9', no), ('6', 'f', '', '0', no))
        after = self.box(('5', 'e', '10', '3', no), ('1', 'a', '10', '5', no), ('2', 'b', '12', '5', no),
                         ('3', 'c', '10', '9', '20270331'), ('4', 'd', '10', '2', no), ('6', 'f', '0.00', '0', no))
        self.assertEqual(report.compare('特定器材', before, after), {
            '追加': [('5', 'e', ''), ('4', 'd', '復活')],
            '変更': [('2', 'b', '新又は現金額/新又は現金額: 10 → 12')],
            '廃止': [('3', 'c', '20270331')]})

    def test_official_text_is_literal(self):
        self.assertEqual(report._cell('@a|`b`'), "`@a｜'b'`")


if __name__ == '__main__':
    unittest.main()
