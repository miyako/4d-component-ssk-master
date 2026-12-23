"""地方公費 from the tables (保険番号マスタ) that the ORCA project publishes as PDF.

Each prefecture has a page with its table. The table is saved as DATA/地方公費/NN. 県名.xlsx,
followed by the schemes that every prefecture shares. Needs pdftotext (poppler).
"""
import hashlib
import html
import re
import shutil
import subprocess
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import xlsx

PAGE = 'https://www.orca.med.or.jp/receipt/users/chihoukouhi/{}'
SHARED = 'zentodouhuken-master.html'
FOLDER = '地方公費'
# Some prefectures have a second table for other cities, which differs in one or two schemes.
VARIANT = {7: '_etc'}

HEAD = ['保険番号', '法別番号', '短縮制度名', '保険公費種別区分', '法別番号チェック区分', '検証番号チェック区分',
        '受給者検証番号チェック区分', '公費主保区分', '限定保険番号', '年齢（開始－終了）', '点数単価',
        'レセプト負担金額', 'レセプト請求（印刷）', 'レセプト記載', '※所得情報']
AMOUNTS = ['外来負担区分', '1回負担割合', '1回固定額', '1回上限額', '1日上限額', '1日上限回数',
           '1月院内上限額', '1月院外上限額', '1月上限回数', '薬剤負担', '入院負担区分', '1回負担割合',
           '1回固定額', '1回上限額', '1日上限額', '1日上限回数', '1月上限額', '1月上限回数',
           '1日食事助成額', '食事療養費']
ROWS = HEAD + AMOUNTS
# The workbooks keep the order of the rows that the 4D import expects.
SAVED = [r for r in ROWS if r != '限定保険番号'] + ['限定保険番号']
OPTIONAL = {'限定保険番号', '※所得情報'}
ALIASES = {'保険・公費種別区分': '保険公費種別区分', '所得者情報': '※所得情報'}
# A 保険番号 with several 所得情報 spans one column for each of them, in this order.
INCOME = ['', '本人', '低所得', '低年金']


class Unreadable(Exception):
    """The table does not look the way this module expects."""


def plain(text):
    text = unicodedata.normalize('NFKC', text)
    return re.sub(r'(?<=\d)[−―‐－ーｰ]|[−―‐－ーｰ](?=\d)|^[−―‐－ーｰ]$|(?<=開始)[−―‐－ーｰ]', '-', text)


class Word:
    def __init__(self, x0, y0, x1, y1, text):
        self.x0, self.x1, self.x, self.y = x0, x1, (x0 + x1) / 2, (y0 + y1) / 2
        self.text = text


def pages(path):
    done = subprocess.run(['pdftotext', '-bbox', str(path), '-'], capture_output=True, check=True)
    pattern = r'<word xMin="([\d.-]+)" yMin="([\d.-]+)" xMax="([\d.-]+)" yMax="([\d.-]+)">(.*?)</word>'
    for page in done.stdout.decode('utf-8').split('<page ')[1:]:
        yield [Word(*map(float, m[:4]), html.unescape(m[4])) for m in re.findall(pattern, page)]


def _key(text):
    return re.sub(r'[※\s]', '', plain(text))


def _labels(words):
    """[(row name, word)] from top to bottom."""
    names = {**{_key(r): r for r in ROWS}, **{_key(a): r for a, r in ALIASES.items()}}
    top = next((w for w in words if plain(w.text) == '設定項目名'), None)
    if not top:
        raise Unreadable('no 設定項目名')
    found = [(names[_key(w.text)], w) for w in words
             if _key(w.text) in names and abs(w.x0 - top.x0) < 6 and w.y > top.y]
    return sorted(found, key=lambda f: f[1].y)


def _merge(words):
    """Join the words of one cell, e.g. 0 － 999."""
    out = []
    for w in sorted(words, key=lambda w: w.x0):
        last = out[-1] if out else None
        if last and (w.x0 - last.x1 < 1 or plain(w.text).startswith('-') or plain(last.text).endswith('-')):
            out[-1] = Word(last.x0, w.y, w.x1, w.y, last.text + w.text)
        else:
            out.append(w)
    return out


def _split(numbers, a, b, centre):
    """Divide columns a..b between several 保険番号, each centred over its own columns."""
    if len(numbers) < 2:
        return [(a, b)]
    found = []

    def place(i, start, done):
        if i == len(numbers):
            if start == b:
                found.append(done)
            return
        for end in range(start + 1, b + 1):
            if abs((centre[start] + centre[end - 1]) / 2 - numbers[i].x) < 3:
                place(i + 1, end, [*done, (start, end)])

    place(0, a, [])
    if len(found) != 1:
        raise Unreadable(f'保険番号: {[w.text for w in numbers]} do not divide {b - a} columns')
    return found[0]


def table(words):
    """Return ([(row name, [text of each column])], notes about the source)."""
    labels = _labels(words)
    order = [name for name, _ in labels]
    expected = [r for r in ROWS if r not in OPTIONAL or r in order]
    if order != expected:
        raise Unreadable(f'unexpected rows: {order}')
    left, ys = max(w.x1 for _, w in labels), [w.y for _, w in labels]
    rows, notes = [], []
    for i, name in enumerate(order):
        above = (ys[max(i - 1, 0)] + ys[i]) / 2 if i else ys[0] - (ys[1] - ys[0]) / 2
        below = (ys[i] + ys[i + 1]) / 2 if i + 1 < len(ys) else ys[-1] + (ys[-1] - ys[-2]) / 2
        rows.append(_merge(w for w in words if above <= w.y < below and w.x0 > left - 1))

    # A 保険番号 that is not in use has a name and no values.
    for unused in [w for w in rows[order.index('短縮制度名')] if w.text == '未使用']:
        notes.append('未使用: ' + ', '.join(w.text for w in rows[0] if abs(w.x - unused.x) < 3))
        for i in range(3):
            rows[i] = [w for w in rows[i] if abs(w.x - unused.x) >= 3]

    # The amounts have one cell in every column.
    amounts = rows[-len(AMOUNTS):]
    width = max(map(len, amounts))
    full = [r for r in amounts if len(r) == width]
    if len(full) < len(AMOUNTS) * 3 / 4:
        raise Unreadable(f'uneven columns: {[len(r) for r in amounts]}')
    centre = [sorted(r[i].x for r in full)[len(full) // 2] for i in range(width)]
    middle = [(a + b) / 2 for a, b in zip(centre, centre[1:])]
    edges = [2 * centre[0] - middle[0], *middle, 2 * centre[-1] - middle[-1]] if middle else [left, float('inf')]

    def by_column(name, cells):
        texts = [''] * width
        for w in cells:
            k = next((k for k in range(width) if edges[k] <= w.x < edges[k + 1]), None)
            if k is None or texts[k]:
                raise Unreadable(f'{name}: {w.text!r} is not under a column of its own')
            texts[k] = w.text
        return texts

    income = by_column('※所得情報', rows[order.index('※所得情報')]) if '※所得情報' in order else [''] * width
    if unknown := set(income) - set(INCOME):
        raise Unreadable(f'※所得情報: {unknown}')
    level = [INCOME.index(text) for text in income]
    starts = [k for k in range(width) if not k or not level[k - 1] or level[k] <= level[k - 1]]
    groups = []
    for a, b in zip(starts, [*starts[1:], width]):
        numbers = [w for w in rows[0] if edges[a] <= w.x < edges[b]]
        groups += _split(numbers, a, b, centre)

    def by_group(name, cells):
        texts = [''] * width
        inside = [[] for _ in groups]
        for w in cells:
            fits = [i for i, (a, b) in enumerate(groups) if edges[a] <= w.x < edges[b]]
            if len(fits) != 1:
                raise Unreadable(f'{name}: {w.text!r} is not under one 保険番号')
            inside[fits[0]].append(w.text)
        for (a, b), found in zip(groups, inside):
            if name.startswith('年齢') and len(found) == 2 and b - a == 1 and all(f.isdecimal() for f in found):
                notes.append(f'{name}: no dash in {" ".join(found)}')
                found = ['－'.join(found)]
            if len(found) == 1:
                found *= b - a
            if not found and name == '限定保険番号':
                found = [''] * (b - a)
            if len(found) != b - a:
                raise Unreadable(f'{name}: {found} for {b - a} columns')
            texts[a:b] = found
        return texts

    out = []
    for i, (name, cells) in enumerate(zip(order, rows)):
        if name == '※所得情報':
            texts = income
        elif i >= len(order) - len(AMOUNTS):
            texts = by_column(name, cells)
        else:
            texts = by_group(name, cells)
        if name not in OPTIONAL and '' in texts:
            notes.append(f'{name}: empty for 保険番号 '
                         + ', '.join(out[0][1][k] for k, t in enumerate(texts) if not t))
        out.append((name, texts))
    return out, notes


def _clean(name, text):
    """The value without the marks that point to a footnote."""
    text = re.sub(r'[※▲★\s]', '', plain(text)) if name not in ('短縮制度名', '※所得情報') else text.strip()
    if name.startswith('年齢') and text.isdecimal():
        text = f'{text}-{text}'  # 0 means under one year old
    if name == '限定保険番号':
        text = '\n'.join(re.findall(r'[^,、]+', text))
    shape = {'保険番号': r'\d{3}', '法別番号': r'\d{1,3}', '短縮制度名': r'.+', '年齢（開始－終了）': r'\d+-\d+',
             '※所得情報': r'.*', '限定保険番号': r'(\d{3}(\n\d{3})*)?', '1日上限回数': r'\d*'}.get(name, r'\d+')
    if not re.fullmatch(shape, text):
        raise Unreadable(f'{name}: {text!r}')
    return text


def read(path):
    """Return (rows as saved in a workbook, without labels; notes) of a whole PDF."""
    out, notes = [[] for _ in SAVED], []
    for words in pages(path):
        found, more = table(words)
        notes += more
        width = len(found[0][1])
        todo = list(found)
        for row, name in zip(out, SAVED):
            texts = next((t for n, t in todo if n == name), None)
            if texts is not None:
                todo.remove((name, texts))
            row += [_clean(name, t) for t in texts or [''] * width]
    if not out[0]:
        raise Unreadable('no table')
    keys = list(zip(out[0], out[SAVED.index('短縮制度名')], out[SAVED.index('※所得情報')]))
    if twice := {k for k in keys if keys.count(k) > 1}:
        raise Unreadable(f'保険番号 appear twice: {sorted(twice)}')
    return out, notes


def current(page, variant='', today=None):
    """(address, 更新日) of the table that is valid today.

    A page lists the last table up to a date (までの設定ガイド) and the one from the next day.
    """
    today = today or f'{datetime.now(timezone(timedelta(hours=9))):%Y-%m-%d}'
    old, standing = [], []
    pattern = r'(\d{4}-\d\d-\d\d)までの|からの|href="([^"]*_mastertable([^"]*)\.pdf)"[^>]*>.*?</a>(?=(.{0,300}))'
    until = ''
    for m in re.finditer(pattern, page, re.S):
        if m[1] or not m[2]:
            until = m[1] or ''
            continue
        kind, dated = re.fullmatch(r'(_etc)?(.*)', m[3]).groups()
        if (kind or '') != variant or (dated and not until):
            continue
        date = re.search(r'\d{4}-\d\d-\d\d', re.sub(r'<[^>]+>', '', m[4]))
        found = (html.unescape(m[2]), date[0] if date else '')
        if not until:
            standing.append(found)
        elif dated and until >= today:
            old.append((until, *found))
    if old:
        return min(old)[1:]
    if len(standing) != 1:
        raise Unreadable(f'{len(standing)} current tables on the page')
    return standing[0]


def update(data, web, seen, dry_run=False, today=None):
    """Convert the tables that changed; return (messages, alerts)."""
    folder = data / FOLDER
    names = {int(re.match(r'\d+', p.name)[0]): p for p in folder.glob('*.xlsx')}
    messages, alerts, tables = [], [], {}
    addresses = {0: PAGE.format(SHARED), **{n: PAGE.format(f'p{n:02d}/index.html') for n in names}}

    def look(n):
        try:
            return current(web.get(addresses[n]).decode('utf-8', 'replace'), VARIANT.get(n, ''), today)
        except (Unreadable, OSError) as e:
            return e

    with ThreadPoolExecutor(4) as pool:
        found = dict(zip(addresses, pool.map(look, addresses)))
    for n, result in found.items():
        if isinstance(result, Exception):
            alerts.append(f'地方公費: {addresses[n]}: {result}')
    found = {n: r for n, r in found.items() if not isinstance(r, Exception)}

    def key(n):
        return f'{FOLDER}/{n:02d}'

    changed = {n for n, (url, date) in found.items()
               if (url, date) != tuple(seen.get(key(n), {}).get(k) for k in ('url', 'updated'))}
    if 0 in changed:
        changed = set(found)  # every workbook ends with the shared schemes
    if not changed:
        return messages, alerts
    if dry_run:
        return [f'地方公費 {n:02d}: new table of {found[n][1]}' for n in sorted(changed)], alerts
    if not shutil.which('pdftotext'):
        return messages, [*alerts, f'地方公費: {len(changed)} new tables, but pdftotext is not installed']
    if 0 not in found:
        return messages, alerts

    def fetch(n):
        raw = web.get(found[n][0])
        with tempfile.NamedTemporaryFile(suffix='.pdf') as f:
            f.write(raw)
            f.flush()
            return hashlib.sha256(raw).hexdigest(), *read(f.name)

    for n in sorted(changed | {0}):
        try:
            tables[n] = fetch(n)
        except (Unreadable, OSError, subprocess.CalledProcessError) as e:
            alerts.append(f'地方公費: {found[n][0]}: {e}')
    if 0 not in tables:
        return messages, alerts
    for n, (digest, rows, notes) in sorted(tables.items()):
        seen[key(n)] = {'url': found[n][0], 'updated': found[n][1], 'sha256': digest, 'schemes': len(rows[0])}
        if notes:
            seen[key(n)]['notes'] = notes
        if n:
            rows = [[name, *own, *shared] for name, own, shared in zip(SAVED, rows, tables[0][1])]
            if xlsx.read(names[n])[0] != rows:
                xlsx.write(names[n], rows)
                messages.append(f'{FOLDER}/{names[n].name}: table of {found[n][1]}')
    return messages, alerts
