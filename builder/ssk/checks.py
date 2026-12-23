"""Checks that must pass before a release is written."""
import json
import re

from . import columns, comment_links, masters, reconcile, xlsx

# Columns per row, マスター種別 (医保, 労災) and code format of each CSV master.
LAYOUT = {
    '診療行為': (150, 'SR', r'\d{9}'), '医薬品': (42, 'Y', r'\d{9}'), '特定器材': (38, 'TU', r'\d{9}'),
    'コメント': (30, 'CD', r'\d'), '傷病名': (46, 'B', r'\d{7}'), '修飾語': (19, 'Z', r'\d{4}'),
}
PATTERNS = {**masters.SOURCES, '傷病名': ('b_*', None), '修飾語': ('z_*', None)}
# Zero-based columns that hold data but were never imported.
# コメント: 選択式コメント識別, 変更年月日, 廃止年月日, コメントコード, 公表順序番号
NOT_IMPORTED = {'コメント': {19, 20, 21, 22, 23}, '傷病名': {28}}

PRICE_HEADER = ['区分', '薬価基準収載医薬品コード', '成分名', '規格', '', '', '', '品名', 'メーカー名',
                '診療報酬において加算等の算定対象となる後発医薬品', '先発医薬品',
                '同一剤形・規格の後発医薬品がある先発医薬品', '薬価', '経過措置による使用期限', '備考']
GENERIC_HEADER = ['区分', '一般名コード', '一般名処方の標準的な記載', '成分名', '規格', '一般名処方加算対象',
                  '例外コード', '同一剤形・規格内の最低薬価', '備考']
SPECIAL_HEADER = ['区分', '一般名コード', '一般名処方の標準的な記載', '成分名', '規格',
                  '薬価基準収載医薬品コード', '品名', '', '', '', 'メーカー名']

TOLERANCE = 0.10


def _blank(text):
    return not text.strip('0 ')


def layout(data):
    """Every file of the newest series has the layout the importer expects."""
    found = []
    for name, patterns in PATTERNS.items():
        width, kinds, code = LAYOUT[name]
        cols = getattr(columns, name + '_COLUMNS') + getattr(columns, name + '_COLUMNS_R08', [])
        known = {0} | {i for _, i in cols} | NOT_IMPORTED.get(name, set())
        for pattern in filter(None, patterns):
            files = masters.csv_files(data, pattern)
            for path in [p for p in files if p.parent == files[-1].parent]:
                rows = masters.read_csv(path)
                widths = sorted({len(r) for r in rows})
                if widths != [width]:
                    found.append(f'{path.name}: {widths} columns, expected {width}')
                    continue
                if bad := next((r for r in rows if r[1] not in kinds or not re.fullmatch(code, r[2])), None):
                    found.append(f'{path.name}: unexpected マスター種別 or code: {bad[1:3]}')
                unknown = [i + 1 for i in range(width) if i not in known and any(not _blank(r[i]) for r in rows)]
                if unknown:
                    found.append(f'{path.name}: data in columns that are not imported: {unknown}')
    for path in masters.newest(data, 'tp*.xlsx'):
        if list(xlsx.read(path)[0][0]) != PRICE_HEADER:
            found.append(f'{path.name}: the header row has changed')
    for path in masters.newest(data, 'ippanmeishohoumaster_*.xlsx'):
        sheets = xlsx.read(path)
        if len(sheets) < 2 or list(sheets[0][2]) != GENERIC_HEADER or list(sheets[1][2][:11]) != SPECIAL_HEADER:
            found.append(f'{path.name}: the sheets or header rows have changed')
    for path in masters.newest(data, comment_links.TABLE)[-1:]:
        rows = masters.read_csv(path)
        if bad := next((r for r in rows if len(r) != 30 or r[0] not in masters.ACTIVE | masters.ENDED
                        or not re.fullmatch(r'\d{9}', r[5]) or not re.fullmatch(r'\d{9}', r[8])), None):
            found.append(f'{path.name}: unexpected row: {bad[:9]}')
        elif any(any(r[18:]) for r in rows):
            found.append(f'{path.name}: data in columns that were unused')
    sheets = [(sheet.pattern, comment_links.HEADERS[kind]) for kind, sheet in comment_links.SHEETS.items()]
    for pattern, header in [*sheets, (comment_links.MEDICINES, comment_links.MEDICINE_HEADER)]:
        for path in masters.newest(data, pattern):
            head = xlsx.read(path)[0][1]
            if [re.sub(r'\s', '', c) for c in head[:len(header)]] != header:
                found.append(f'{path.name}: the header row has changed')
    return found


def links(result):
    """Codes that point to another record have a target."""
    found = []

    def check(name, record, code, target):
        if code and not _blank(code) and code not in result[target]['code']:
            found.append(f'{name} {record[name + "コード"]}: {target} {code} does not exist')
    for name in ('医薬品', '特定器材'):
        for r in result[name][name]:
            check(name, r, r['単位']['コード'], '単位')
    for r in result['診療行為']['診療行為']:
        if r['項目']['変更区分'] not in masters.ACTIVE:
            continue
        check('診療行為', r, r['項目']['データ規格コード'], '単位')
        for i in '1234':
            check('診療行為', r, r['項目']['年齢加算' + i]['注加算診療行為コード'], '診療行為')
    for r in result['傷病名']['傷病名']:
        check('傷病名', r, r['項目']['移行先コード'], '傷病名')
    ended = {r[name + 'コード'] if name != 'コメント' else comment_links.comment_code(r)
             for name in ('診療行為', '特定器材', '医薬品', 'コメント') for r in result[name][name]
             if r['項目']['変更区分'] in masters.ENDED}
    for code in result['記載事項等']['診療行為コード']:
        if code in ended or code not in comment_links.UNSPECIFIED and not any(
                code in result[name]['code'] for name in ('医薬品', *comment_links.TARGETS.values())):
            found.append(f'記載事項等: {code} has ended or does not exist')
    used = {comment_links.comment_code(c) for item in result['記載事項等']['記載事項等'] for e in item['記載事項']
            for step in e['steps'] for c in step if 'コメントコード' in c}
    found += [f'記載事項等: コメント {code} has ended' for code in sorted(used & ended)]
    return found


def counts(result):
    """{master: [all records, active records]}"""
    out = {}
    for name, box in result.items():
        rows = box[name]
        active = [r for r in rows if r.get('項目', {}).get('変更区分', '0') in masters.ACTIVE]
        out[name] = [len(rows), len(active)]
    out['記載事項等'][1] = len(result['記載事項等']['診療行為コード'])
    return out


def jumps(result, baseline):
    """Compare the record counts with the accepted ones."""
    if not baseline.exists():
        return [f'{baseline.name} is missing; run with --accept-counts to create it']
    before, now = json.loads(baseline.read_text('utf-8')), counts(result)
    found = []
    for name in now:
        old, new = before.get(name), now[name]
        if old is None:
            found.append(f'{name}: no accepted count')
            continue
        # 記載事項等 is rebuilt each time; every other master only grows.
        if name != '記載事項等' and new[0] < old[0]:
            found.append(f'{name}: {old[0] - new[0]:,} records were lost ({old[0]:,} to {new[0]:,})')
        for label, a, b in zip(('records', 'active records'), old, new):
            if abs(b - a) > TOLERANCE * a:
                found.append(f'{name}: {label} went from {a:,} to {b:,}')
    return found


def accept(result, baseline):
    lines = [f'  {json.dumps(n, ensure_ascii=False)}: {json.dumps(c)}' for n, c in counts(result).items()]
    baseline.write_text('{\n' + ',\n'.join(lines) + '\n}\n', 'utf-8')


def run(data, result, baseline):
    """Return every reason not to release."""
    rows = masters.read_csv(masters.newest(data, comment_links.TABLE)[-1])
    return (layout(data) + links(result) + reconcile.mismatches(data, result)
            + comment_links.mismatches(rows, result['記載事項等']) + jumps(result, baseline))
