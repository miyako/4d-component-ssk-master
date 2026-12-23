"""Minimal .xlsx reader: every cell as text, the way the 4D import saw it."""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def _string(node):
    """Text of a string item, without phonetic guides (<rPh>)."""
    return ''.join(t.text or '' for child in node if child.tag != M + 'rPh'
                   for t in child.iter(M + 't'))


def _number(text):
    value = float(text)
    return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)


def _column(ref):
    n = 0
    for c in re.match(r'[A-Z]+', ref)[0]:
        n = n * 26 + ord(c) - 64
    return n - 1


class Row(list):
    """A row of text cells; reading past the last cell gives an empty string."""

    def __getitem__(self, i):
        if isinstance(i, int) and i >= len(self):
            return ''
        return super().__getitem__(i)


def read(path):
    """Return the workbook's sheets, in order, as lists of Row."""
    with zipfile.ZipFile(path) as z:
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [_string(si) for si in ET.fromstring(z.read('xl/sharedStrings.xml'))]
        rels = {r.get('Id'): r.get('Target')
                for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        sheets = []
        for sheet in ET.fromstring(z.read('xl/workbook.xml')).iter(M + 'sheet'):
            target = posixpath.normpath(posixpath.join('/xl', rels[sheet.get(R + 'id')]))[1:]
            rows = []
            for row in ET.fromstring(z.read(target)).iter(M + 'row'):
                cells = Row()
                for c in row.iter(M + 'c'):
                    i = _column(c.get('r')) if c.get('r') else len(cells)
                    cells.extend([''] * (i + 1 - len(cells)))
                    kind, v = c.get('t'), c.find(M + 'v')
                    if kind == 'inlineStr':
                        cells[i] = _string(c.find(M + 'is'))
                    elif v is None or v.text is None:
                        pass
                    elif kind == 's':
                        cells[i] = strings[int(v.text)]
                    elif kind in ('str', 'b', 'e', 'd'):
                        cells[i] = v.text
                    else:
                        cells[i] = _number(v.text)
                number = int(row.get('r') or len(rows) + 1)
                rows.extend(Row() for _ in range(number - 1 - len(rows)))
                rows.append(cells)
            sheets.append(rows)
        return sheets
