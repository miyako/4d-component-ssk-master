"""Minimal .xlsx reader and writer: every cell is text, the way the 4D import saw it."""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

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


def _letters(i):
    text = ''
    i += 1
    while i:
        i, rest = divmod(i - 1, 26)
        text = chr(65 + rest) + text
    return text


def write(path, rows):
    """Save one sheet of text cells. Equal rows give an equal file."""
    main, office = M[1:-1], R[1:-1]
    package = 'http://schemas.openxmlformats.org/package/2006/'
    kind = 'application/vnd.openxmlformats-officedocument.spreadsheetml.'
    strings, body = {}, []
    for y, row in enumerate(rows, 1):
        cells = ''.join(f'<c r="{_letters(x)}{y}" t="s"><v>{strings.setdefault(text, len(strings))}</v></c>'
                        for x, text in enumerate(row) if text)
        body.append(f'<row r="{y}">{cells}</row>')
    parts = {
        '[Content_Types].xml': f'<Types xmlns="{package}content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{kind}sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{kind}worksheet+xml"/>'
        f'<Override PartName="/xl/sharedStrings.xml" ContentType="{kind}sharedStrings+xml"/></Types>',
        '_rels/.rels': f'<Relationships xmlns="{package}relationships"><Relationship Id="rId1" '
        f'Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': f'<workbook xmlns="{main}" xmlns:r="{office}"><sheets>'
        '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>',
        'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{package}relationships">'
        f'<Relationship Id="rId1" Type="{office}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{office}/sharedStrings" Target="sharedStrings.xml"/></Relationships>',
        'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{main}"><sheetData>{"".join(body)}</sheetData></worksheet>',
        'xl/sharedStrings.xml': f'<sst xmlns="{main}" uniqueCount="{len(strings)}">'
        + ''.join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in strings) + '</sst>'}
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(zipfile.ZipInfo(name), '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + text,
                       zipfile.ZIP_DEFLATED)
