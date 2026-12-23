"""記載事項等 from the official コメント関連テーブル.

The table (ck_ALL) says which comments belong to which 診療行為 or 特定器材.
別表Ⅰ and 別表Ⅳ of the 記載要領 supply the instructions. Both use the same 項番.
"""
import re
import unicodedata
from collections import namedtuple

from . import xlsx
from .kisai import clean_name

# コメント記載通知等 -> 別表, workbook, first row, columns of 区分, 名称, 記載事項, コード, 紙レセのみ
Sheet = namedtuple('Sheet', '別表 pattern first 区分 name text code paper')
SHEETS = {'1': Sheet('Ⅰ', 'beppyo1-*.xlsx', 2, 1, 2, 3, 4, 6),
          '8': Sheet('Ⅳ', 'beppyo4-*.xlsx', 2, 2, 3, 4, 5, None)}
HEADERS = {'1': ['項番', '区分', '診療行為名称等', '記載事項', 'レセプト電算処理システム用コード',
                 '左記コードによるレセプト表示文言', '紙レセのみ記載'],
           '8': ['項番', '別表', '区分', '特定保険医療材料の機能区分', '記載事項',
                 'レセプト電算処理システム用コード', '左記コードによるレセプト表示文言']}
TARGETS = {'1': '診療行為', '8': '特定器材'}
TABLE = 'ck_ALL_*.zip'
# Codes that stand for "any": 診療行為 not specified, medicines under 選定療養 or 一部保険外療養.
UNSPECIFIED = {'199999999', '819999999', '811999999'}

# Columns of ck_ALL
変更区分, 通知, 項番, 区分, 枝番, 行為, _, _, コード, _, _, 変更年月日 = range(12)
CONDITIONS = {'条件区分': 13, '非算定理由コメント': 14, '入外区分': 15, '算定回数': 16}

Entry = namedtuple('Entry', 'text codes')
Item = namedtuple('Item', '項番 区分 name entries')


def table(rows, kind):
    """The rows of one 別表 that are in force."""
    return [r for r in rows if r[通知] == kind and r[変更区分] not in ('1', '9')]


def comment_code(record):
    c = record['コメントコード']
    return f"{c['区分']}{int(c['パターン']):02d}{int(c['番号']):06d}"


def plain(text):
    return re.sub(r'\s', '', unicodedata.normalize('NFKC', text))


def read_items(path, sheet):
    """{項番: Item}, without what is written on paper claims only."""
    items = {}
    for row in xlsx.read(path)[0][sheet.first:]:
        if row[0].startswith('※'):
            break
        if row[0].strip():
            number = str(int(row[0]))
            if number in items:
                raise ValueError(f'{path.name}: 項番 {number} appears twice')
            item = items[number] = Item(number, plain(row[sheet.区分]), row[sheet.name].strip(), [])
        if row[sheet.text].strip():
            item.entries.append(Entry(row[sheet.text].strip(), []))
        if sheet.paper is not None and row[sheet.paper].strip():
            continue
        item.entries[-1].codes.extend(re.findall(r'\d{9}', row[sheet.code]))
    return items


def _instruction(text):
    m = re.match(r'（(.*?)場合等?）[ \t]*\n\s*(.*)', text, re.S)
    return {'qualifier': m[1], 'message': m[2]} if m else {'message': text}


def _steps(rows):
    """Split the table's rows for one 診療行為 into choices: {(枝番, conditions): {code: 変更年月日}}"""
    steps = {}
    for r in rows:
        key = (r[枝番], *(r[i] for i in CONDITIONS.values()))
        steps.setdefault(key, {})[r[コード]] = r[変更年月日]
    return tuple((key, tuple(codes.items())) for key, codes in steps.items())


def _describe(key, dates):
    return {'枝番': key[0], **dict(zip(CONDITIONS, key[1:])), '変更年月日': max(dates)}


def _entry(text, parts, comments):
    return {**_instruction(text), 'steps': [[comments[c] for c, _ in codes] for _, codes in parts],
            '条件': [_describe(key, [date for _, date in codes]) for key, codes in parts]}


def _entries(item, steps, texts, comments, problems):
    """記載事項 of one item for the 診療行為 that share these steps."""
    placed = {}
    for key, codes in steps:
        wanted = {code for code, _ in codes}
        overlap = [len(wanted & set(e.codes)) for e in item.entries]
        if overlap and max(overlap):
            where = overlap.index(max(overlap))
        else:
            where = (len(item.entries), key)  # not under this 項番 in the workbook
        placed.setdefault(where, []).append((key, codes))
    out = []
    for i, entry in enumerate(item.entries):
        # Steps and choices in the order of the workbook
        def order(code):
            return entry.codes.index(code) if code in entry.codes else len(entry.codes)
        parts = [(key, sorted(codes, key=lambda c: order(c[0]))) for key, codes in placed.pop(i, [])]
        parts.sort(key=lambda part: order(part[1][0][0]))
        if parts:
            out.append(_entry(entry.text, parts, comments))
    for (_, key), parts in placed.items():
        code = parts[0][1][0][0]
        text = texts.get(code, '')
        if not text:
            problems.add(f'別表の項番 {item.項番} has no instruction for コメント {code} (枝番 {key[0]})')
        out.append(_entry(text, parts, comments))
    return out


def build(rows, workbooks, コメント):
    """Return (記載事項等, {診療行為コード or 特定器材コード: [index into 記載事項等]}, problems).

    An item is repeated when its 診療行為 do not all take the same comments, so
    every code leads to exactly the comments that the official table lists.
    """
    comments = {comment_code(r): r for r in コメント}
    result, index, problems = [], {}, set()
    for kind, sheet in SHEETS.items():
        items = read_items(workbooks[kind], sheet)
        texts = {c: e.text for item in items.values() for e in item.entries for c in e.codes}
        by_item = {}
        for r in table(rows, kind):
            if r[コード] not in comments:
                raise ValueError(f'コメント関連テーブル: コメント {r[コード]} does not exist')
            by_item.setdefault(str(int(r[項番])), []).append(r)
        for number in by_item.keys() - items.keys():
            r = by_item[number][0]
            problems.add(f'別表{sheet.別表} has no 項番 {number} ({r[区分]})')
            items[number] = Item(number, plain(r[区分]), r[区分], [])
        for number, item in sorted(items.items(), key=lambda i: int(i[0])):
            found = by_item.get(number, [])
            unknown = {c for e in item.entries for c in e.codes} - {r[コード] for r in found}
            if unknown:
                problems.add(f'別表{sheet.別表} 項番 {number}: not in the コメント関連テーブル: {", ".join(sorted(unknown))}')
            targets = {}
            for r in found:
                targets.setdefault(r[行為], []).append(r)
            groups = {}
            for code, own in targets.items():
                groups.setdefault(_steps(own), []).append(code)
            for steps, codes in groups.items():
                for code in codes:
                    index.setdefault(code, []).append(len(result))
                result.append({
                    '別表': sheet.別表, '項番': number, '区分': item.区分, '診療行為名称等': item.name,
                    '診療行為名称': clean_name(item.name),
                    '記載事項': _entries(item, steps, texts, comments, problems),
                    '診療行為コード': ','.join(codes)})
    return result, dict(sorted(index.items())), sorted(problems)


def mismatches(rows, box, limit=20):
    """Compare the finished 記載事項等 with the official table, pair by pair."""
    wanted = {(r[行為], r[コード]) for kind in SHEETS for r in table(rows, kind)}
    got = set()
    for code, refs in box['診療行為コード'].items():
        for ref in refs:
            item = box['記載事項等'][int(ref.path.rsplit('/', 1)[1])]
            got |= {(code, comment_code(c)) for e in item['記載事項'] for step in e['steps']
                    for c in step if 'コメントコード' in c}
    return ([f'記載事項等: {a} lacks コメント {b}' for a, b in sorted(wanted - got)[:limit]]
            + [f'記載事項等: {a} should not have コメント {b}' for a, b in sorted(got - wanted)[:limit]])
