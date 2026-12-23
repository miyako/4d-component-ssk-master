import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ssk import orca, xlsx

LINK = '<a href="https://x/p43-a_mastertable{}.pdf">t</a> ({})'


def words(width=3, income=('本人', '低所得', ''), numbers=(('141', 0, 2), ('142', 2, 3)), blank=()):
    """A small table: columns 40 points apart, rows 10 points apart."""
    def word(text, x, y):
        return orca.Word(x - 4, y - 3, x + 4, y + 3, text)
    out = [orca.Word(40, 0, 80, 6, '設定項目名')]
    for i, name in enumerate(orca.ROWS):
        y = 10 * i + 13
        out.append(orca.Word(40, y - 3, 90, y + 3, name))
        amount = i >= len(orca.HEAD)
        for k in range(width):
            text = '1' if amount else income[k] if name == '※所得情報' else ''
            if text and (i, k) not in blank:
                out.append(word(text, 140 + 40 * k, y))
        if name not in orca.OPTIONAL and not amount:
            for number, a, b in numbers:
                text = {'保険番号': number, '年齢（開始－終了）': '0－18'}.get(name, '7')
                out.append(word(text, 140 + 20 * (a + b - 1), y))
    return out


class Table(unittest.TestCase):
    def test_a_number_covers_its_income_levels(self):
        rows, notes = orca.table(words())
        self.assertEqual(rows[0], ('保険番号', ['141', '141', '142']))
        self.assertEqual((rows[9][1], notes), (['0－18'] * 3, []))

    def test_numbers_without_a_new_income_level_are_told_apart_by_position(self):
        rows, _ = orca.table(words(4, ('本人', '低所得', '低年金', ''), (('341', 0, 1), ('142', 1, 3), ('143', 3, 4))))
        self.assertEqual(rows[0][1], ['341', '142', '142', '143'])

    def test_what_does_not_fit_is_refused(self):
        for case in (words(numbers=(('141', 0, 2),)), words(income=('本人', '高所得', '')), words()[:-60]):
            with self.assertRaises(orca.Unreadable):
                orca.table(case)

    def test_an_empty_amount_is_reported(self):
        _, notes = orca.table(words(blank={(20, 2)}))
        self.assertEqual(notes, ['1日上限回数: empty for 保険番号 142'])

    def test_values(self):
        for name, text, value in (('1月上限額', '0※', '0'), ('年齢（開始－終了）', '3－15▲', '3-15'),
                                  ('年齢（開始－終了）', '0', '0-0'), ('限定保険番号', '190,290', '190\n290')):
            self.assertEqual(orca._clean(name, text), value)
        with self.assertRaises(orca.Unreadable):
            orca._clean('点数単価', '0-18')


class Page(unittest.TestCase):
    page = ('2026-12-31までの設定ガイド' + LINK.format('-20261231', '2025-10-15')
            + '2027-01-01からの設定ガイド' + LINK.format('', '2026-12-21'))

    def test_the_table_that_is_valid_today(self):
        for today, name in (('2026-12-31', 'p43-a_mastertable-20261231.pdf'), ('2027-01-01', 'p43-a_mastertable.pdf')):
            self.assertTrue(orca.current(self.page, '', today)[0].endswith(name))
        self.assertEqual(orca.current(self.page, '', '2027-01-01')[1], '2026-12-21')

    def test_the_other_variant_and_a_missing_table(self):
        page = LINK.format('', '2026-01-01') + LINK.format('_etc', '2026-01-02')
        self.assertEqual(orca.current(page, '_etc')[1], '2026-01-02')
        with self.assertRaises(orca.Unreadable):
            orca.current('moved')


class Update(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.seen = Path(tmp.name), {}
        self.book = self.data / '地方公費' / '6. 山形県.xlsx'
        self.book.parent.mkdir()
        xlsx.write(self.book, [['保険番号', '999']])
        self.web = mock.Mock(get=lambda url: LINK.format('', '2026-01-01').encode())
        for target, value in (('shutil.which', '/bin/pdftotext'), ('read', ([['1']] * len(orca.SAVED), []))):
            patch = mock.patch(f'ssk.orca.{target}', return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def update(self, **options):
        return orca.update(self.data, self.web, self.seen, **options)

    def test_converts_once_and_adds_the_shared_schemes(self):
        self.assertEqual(self.update(), (['地方公費/6. 山形県.xlsx: table of 2026-01-01'], []))
        self.assertEqual(xlsx.read(self.book)[0][0], ['保険番号', '1', '1'])
        self.assertEqual(self.update(), ([], []))

    def test_an_unreadable_table_leaves_the_workbook_and_is_tried_again(self):
        before = self.book.read_bytes()
        with mock.patch('ssk.orca.read', side_effect=orca.Unreadable('x')):
            messages, alerts = self.update()
        self.assertEqual((messages, len(alerts), self.book.read_bytes()), ([], 2, before))
        self.assertEqual(len(self.update()[0]), 1)

    def test_check_only_and_missing_tool(self):
        self.assertEqual(len(self.update(dry_run=True)[0]), 2)
        with mock.patch('ssk.orca.shutil.which', return_value=None):
            self.assertIn('not installed', self.update()[1][0])
        self.assertEqual(self.seen, {})


if __name__ == '__main__':
    unittest.main()
