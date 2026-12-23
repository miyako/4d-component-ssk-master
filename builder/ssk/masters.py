"""Import the CSV and Excel masters in DATA/ (port of the 4D _*.regenerate methods)."""
import csv
import io
import re
import zipfile
from pathlib import Path

from . import columns, xlsx

# 変更区分: 0 継続, 1 抹消, 2 復活, 3 新規, 5 変更, 9 廃止
ACTIVE = {'0', '2', '3', '5'}
ENDED = {'1', '9'}


def number(text):
    """4D's Num(): the number formed by the numeric characters, or 0."""
    kept = re.sub(r'[^0-9.\-]', '', text)
    m = re.match(r'-?\d+(\.\d*)?|-?\.\d+', kept)
    return float(m[0]) if m else 0.0


# ---- CSV ---------------------------------------------------------------

def csv_files(data, *patterns):
    """Matching .csv/.zip files, oldest first by the date in the name."""
    found = [p for pattern in patterns for p in data.glob(pattern)
             if p.suffix.lower() in ('.csv', '.txt', '.zip')]

    def date(path):
        m = re.search(r'(\d{8})', path.stem)
        if not m:
            raise ValueError(f'{path.name}: no date in the file name')
        return m[1], path.name
    return sorted(found, key=date)


def read_csv(path):
    raw = path.read_bytes()
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members = [i for i in z.infolist() if not i.is_dir()]
            if len(members) != 1:
                raise ValueError(f'{path.name}: expected one file in the zip, found {len(members)}')
            raw = z.read(members[0])
    # 4D decodes 0x817C as MINUS SIGN; Python picks FULLWIDTH HYPHEN-MINUS.
    text = raw.decode('cp932').replace('\uff0d', '\u2212')
    rows = []
    for row in csv.reader(io.StringIO(text, newline=''), strict=True):
        if row and row != ['\x1a']:
            rows.append(row)
    return rows


def _put(record, path, value, keep_blank):
    for key in path[:-1]:
        record = record[key]
    if not (keep_blank and value == '' and record.get(path[-1]) is not None):
        record[path[-1]] = value


def _ordered(records, fields):
    """Number the records and list their fields in 4D table order."""
    return [{'ID': i, **{f: r[f] for f in fields if f in r}}
            for i, r in enumerate(records, 1)]


FIELDS = {
    '傷病名': ('傷病名コード', '項目', '傷病名称'),
    '修飾語': ('修飾語コード', '項目', '修飾語名称'),
    'コメント': ('コメントコード', '項目', 'コメント文'),
    '特定器材': ('特定器材コード', '特定器材名・規格名', '単位', '新又は現金額', '旧金額', '項目', '基本漢字名称'),
    '診療行為': ('診療行為コード', '診療行為省略名称', '新又は現点数', '旧点数', '項目', '基本漢字名称'),
    '医薬品': ('医薬品コード', '医薬品名・規格名', '単位', '新又は現金額', '旧金額', '項目', '基本漢字名称', '一般名処方マスタ'),
}
# Column of 廃止年月日. コメント has none.
END_DATE = {'医薬品': 30, '特定器材': 29, '診療行為': 87}


def upsert(name, files, fix_end_date=True):
    """Apply full and 差分 files in order.

    A blank cell in a later file means "unchanged". Ended records keep their
    other fields; the 4D version also left 廃止年月日 at 99999999, which
    fix_end_date=False reproduces.
    """
    objects = getattr(columns, name + '_OBJECTS')
    cols = getattr(columns, name + '_COLUMNS')
    records = {}
    for path in files:
        for line, row in enumerate(read_csv(path), 1):
            change = row[0]
            if change not in ACTIVE | ENDED:
                raise ValueError(f'{path.name}:{line}: unknown 変更区分 {change!r}')
            key = tuple(row[2:5]) if name == 'コメント' else row[2]
            record = records.get(key)
            if record is None:
                if change in ENDED:
                    continue
                record = records[key] = {}
                for obj in objects:
                    _put(record, obj, {}, False)
            record['項目']['変更区分'] = change
            if change in ACTIVE:
                for field, i in cols:
                    if i < len(row):
                        _put(record, field, row[i], True)
            elif fix_end_date and name in END_DATE:
                _put(record, ('項目', '廃止年月日'), row[END_DATE[name]], True)
    return _ordered(records.values(), FIELDS[name])


def replace(name, files):
    """傷病名 and 修飾語 are published whole, so exactly one file is expected."""
    if len(files) != 1:
        raise ValueError(f'{name}: expected one file, found {[f.name for f in files]}')
    cols = getattr(columns, name + '_COLUMNS')
    records = {}
    for row in read_csv(files[0]):
        if row[2] not in records and row[0] == '9':
            continue
        record = records.setdefault(row[2], {})
        record['項目'] = {'変更区分': row[0]}
        for field, i in cols:
            _put(record, field, row[i], False)
    return _ordered(records.values(), FIELDS[name])


# ---- Excel -------------------------------------------------------------

def generic_names(path):
    """一般名処方マスタ: the main sheet and the 例外コード sheet."""
    sheets = xlsx.read(path)
    main = []
    for r in sheets[0][3:]:
        main.append({
            'ID': len(main) + 1, '一般名コード': r[1],
            '項目': {'区分': r[0], '成分名': r[3], '規格': r[4], '一般名処方加算対象': r[5],
                   '例外コード': r[6], '同一剤形・規格内の最低薬価': number(r[7]), '備考': r[8]},
            '一般名処方の標準的な記載': r[2]})
    special, last = [], [''] * 5
    for r in sheets[1][3:] if len(sheets) > 1 else []:
        last = [r[i] or last[i] for i in range(5)]
        special.append({
            'ID': len(special) + 1, '一般名コード': last[1],
            '項目': {'区分': last[0], '成分名': last[3], '規格': last[4],
                   '薬価基準収載医薬品コード': r[5], '品名': r[9], 'メーカー名': r[10],
                   '診療報酬において加算等の算定対象となる後発医薬品': r[11], '先発医薬品': r[12],
                   '同一剤形・規格の後発医薬品がある先発医薬品': r[13], '薬価': number(r[14]),
                   '経過措置による使用期限': r[15], '備考': r[16]},
            '一般名処方の標準的な記載': last[2]})
    return main, special


def price_list(paths):
    """薬価基準収載品目リスト (tp*.xlsx)."""
    items = []
    for path in paths:
        for r in xlsx.read(path)[0][1:]:
            items.append({
                'ID': len(items) + 1, '薬価基準収載医薬品コード': r[1], '品名': r[7], 'メーカー名': r[8],
                '項目': {'区分': r[0], '成分名': r[2], '規格': r[3],
                       '診療報酬において加算等の算定対象となる後発医薬品': r[9], '先発医薬品': r[10],
                       '同一剤形・規格の後発医薬品がある先発医薬品': r[11], '薬価': number(r[12]),
                       '経過措置による使用期限': r[13], '備考': r[14]}})
    return items


def join_medicines(medicines, main, special, prices):
    """Attach 一般名 and 後発品 to each 医薬品 by 薬価基準コード."""
    by_prefix, by_code, by_price = {}, {}, {}
    for g in main:
        by_prefix.setdefault(g['一般名コード'][:9], g)
    for g in special:
        by_code.setdefault(g['項目']['薬価基準収載医薬品コード'], g)
    for p in prices:
        by_price.setdefault(p['薬価基準収載医薬品コード'], p)
    for m in medicines:
        code = m['項目']['薬価基準コード']
        if code:
            m['一般名'] = by_prefix.get(code[:9]) or by_code.get(code)
            m['後発品'] = by_price.get(code)
    return medicines


def _prefecture(path):
    m = re.match(r'\d+', path.stem)
    if not m:
        raise ValueError(f'{path.name}: no prefecture number in the file name')
    return int(m[0])


def local_subsidies(paths):
    """地方公費: one workbook per prefecture, one column per scheme."""
    items = []
    for path in paths:
        code = f'{_prefecture(path):02d}'
        rows = xlsx.read(path)[0]
        if len(rows) <= 33:
            raise ValueError(f'{path.name}: only {len(rows)} rows')
        for x in range(1, len(rows[0])):
            value = node = {}
            for row in rows[:33]:
                label, text = row[0], row[x]
                if label == '※所得情報':
                    node['所得情報'] = text
                elif label == 'レセプト請求（印刷）':
                    node['レセプト請求'] = number(text)
                elif label.startswith('年齢（'):
                    m = re.search(r'(\d+)-(\d+)', text)
                    if m:
                        node['年齢開始'], node['年齢終了'] = float(m[1]), float(m[2])
                elif label in ('外来負担区分', '入院負担区分'):
                    node = value[label] = {label: number(text)}
                elif label == '短縮制度名':
                    node[label] = text
                elif label == '法別番号':
                    node[label] = f'{int(number(text)):02d}'
                elif label == '保険番号':
                    node[label] = f'{int(number(text)):03d}'
                else:
                    node[label] = number(text)
            if len(rows) > 34 and len(rows[34]) > x:
                value[rows[34][0]] = [s.strip() for s in rows[34][x].split('\n') if s.strip()]
            value['都道府県コード'] = code
            name = value.pop('短縮制度名', None)
            value.pop('公費負担者番号', None)
            value.pop('都道府県名', None)
            items.append({'ID': len(items) + 1, '法別番号': value['法別番号'],
                          '都道府県コード': code, '短縮制度名': name, '項目': value})
    return items


def load(data, fix_end_date=True, price_files=None, subsidy_files=None):
    """Read everything in DATA/ and return {master name: records}.

    price_files and subsidy_files override the default order, which only
    affects the ID numbers.
    """
    data = Path(data)
    generic = sorted(data.glob('ippanmeishohoumaster_*.xlsx'))
    if len(generic) != 1:
        raise ValueError(f'一般名処方: expected one file, found {[f.name for f in generic]}')
    prices = price_files or sorted(data.glob('tp*.xlsx'))
    subsidies = subsidy_files or sorted((data / '地方公費').glob('*.xlsx'), key=_prefecture)
    result = {
        'コメント': upsert('コメント', csv_files(data, 'c_*') + csv_files(data, 'rezept-master-06*')),
        '傷病名': replace('傷病名', csv_files(data, 'b_*')),
        '修飾語': replace('修飾語', csv_files(data, 'z_*')),
        '診療行為': upsert('診療行為', csv_files(data, 's_*') + csv_files(data, 'rezept-master-01*'), fix_end_date),
        '特定器材': upsert('特定器材', csv_files(data, 't_*') + csv_files(data, 'rezept-master-03*'), fix_end_date),
        '医薬品': join_medicines(upsert('医薬品', csv_files(data, 'y_*'), fix_end_date),
                              *generic_names(generic[0]), price_list(prices)),
        '地方公費': local_subsidies(subsidies),
        '単位': [{'単位コード': c, '内容': n} for c, n in columns.単位],
    }
    for name, records in result.items():
        if not records:
            raise ValueError(f'{name}: no records')
    return result
