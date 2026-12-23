"""python3 -m ssk.watch [--check]

Look for new or replaced master files on the official pages and save them in
DATA/r08 and DATA/地方公費. DATA/manifest.json remembers what was already seen; an entry with
"skipped" (any text) is never downloaded.
"""
import argparse
import csv
import hashlib
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from . import orca

ROOT = Path(__file__).resolve().parents[2]
SERIES = 'r08'
AGENT = 'Mozilla/5.0 (compatible; master-file-watcher)'

KIHON = 'https://www.hpdx.or.jp/seikyushiharai/tensuhyo/kihonmasta/'
KIHON_PAGES = {'01': 's', '04': 'y', '05': 't', '06': 'c', '07': 'b', '08': 'z'}
PRICES = 'https://www.mhlw.go.jp/topics/{0}/04/tp{0}0401-01.html'
GENERIC = 'https://www.mhlw.go.jp/seisakunitsuite/bunya/kenkou_iryou/iryouhoken/shohosen_{0:02d}0401.html'
FISCAL_YEAR = 2026
ROUSAI = 'https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/koyou_roudou/roudoukijun/rousai/rezeptsystem/index.html'
INSTRUCTIONS = 'https://www.mhlw.go.jp/stf/newpage_67729.html'  # 令和8年度診療報酬改定について
ROUSAI_SECTION = '令和8年6月改定版'
ROUSAI_FILES = {'労災医科診療行為マスタ': '01', '労災特定器材マスタ': '03', '労災コメントマスタ': '06'}


class PageChanged(Exception):
    """A page no longer looks the way this module expects."""


@dataclass(frozen=True)
class Item:
    name: str
    url: str
    count: int | None = None  # rows, if the page says so


class Web:
    """HTTP access, replaced by a stub in the tests."""

    def _open(self, url, method):
        request = urllib.request.Request(url, method=method, headers={'User-Agent': AGENT})
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=30) as r:
                    return r.headers, r.read()
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 2:
                    raise
            except OSError:
                if attempt == 2:
                    raise
            time.sleep(2 * (attempt + 1))

    def get(self, url):
        return self._open(url, 'GET')[1]

    def stamp(self, url):
        headers, _ = self._open(url, 'HEAD')
        return {'modified': headers.get('Last-Modified', ''), 'size': int(headers.get('Content-Length') or 0)}

    def exists(self, url):
        try:
            self._open(url, 'HEAD')
            return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            raise


def _page(web, url):
    raw = web.get(url)
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:2000])
    code = m[1].decode().lower() if m else 'utf-8'
    return raw.decode('cp932' if code in ('shift_jis', 'x-sjis') else code, 'replace')


def _text(fragment):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<script.*?</script>|<[^>]+>', ' ', fragment, flags=re.S))).strip()


def _links(page, base):
    """(url, text of the link, the rest of its table row)"""
    for m in re.finditer(r'<a\s[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        row = page[m.end():].split('</tr', 1)[0]
        yield urljoin(base, html.unescape(m[1])), _text(m[2]), _text(row)


def kihon(web):
    """基本マスター, one page per master, and the コメント関連テーブル."""
    items = []
    for number, letter in KIHON_PAGES.items():
        url = f'{KIHON}kihonmasta_{number}.html'
        found = []
        for link, _, row in _links(_page(web, url), url):
            name = link.rsplit('/', 1)[1]
            if re.fullmatch(letter + r'_(ALL)?\d{8}\.(csv|zip)', name):
                m = re.search(r'([\d,]+)件', row)
                found.append(Item(name, link, int(m[1].replace(',', '')) if m else None))
        if not any(i.name.endswith('.zip') for i in found):
            raise PageChanged(f'{url}: no 全件 file for {letter}_')
        items += found
        if letter == 'c':
            tables = {link.rsplit('/', 1)[1]: link for link, _, _ in _links(_page(web, url), url)
                      if re.fullmatch(r'ck_ALL_\d{8}\.zip', link.rsplit('/', 1)[1])}
            if not tables:
                raise PageChanged(f'{url}: no コメント関連テーブル')
            items.append(Item(max(tables), tables[max(tables)]))
    return items


def prices(web):
    """薬価基準収載品目リスト: 内用薬 01, 注射薬 02, 外用薬 03."""
    url = PRICES.format(FISCAL_YEAR)
    latest = {}
    for link, _, _ in _links(_page(web, url), url):
        if m := re.fullmatch(r'tp(\d{8})-01_(0[123])\.xlsx', link.rsplit('/', 1)[1]):
            latest[m[2]] = max(latest.get(m[2], ('',)), (m[1], link))
    if set(latest) != {'01', '02', '03'}:
        raise PageChanged(f'{url}: found lists {sorted(latest)}, expected 01, 02 and 03')
    return [Item(link.rsplit('/', 1)[1], link) for _, link in latest.values()]


def generic(web):
    """一般名処方マスタ; the page also lists earlier editions."""
    url = GENERIC.format(FISCAL_YEAR % 100)
    found = [(m[1], link) for link, _, _ in _links(_page(web, url), url)
             if (m := re.fullmatch(r'ippanmeishohoumaster_(\d{6})\.xlsx', link.rsplit('/', 1)[1]))]
    if not found:
        raise PageChanged(f'{url}: no 一般名処方マスタ')
    link = max(found)[1]
    return [Item(link.rsplit('/', 1)[1], link)]


def instructions(web):
    """別表Ⅰ, Ⅱ and Ⅳ of the 記載要領. The file names are numbers, which grow with each correction."""
    found = {}
    for link, label, _ in _links(_page(web, INSTRUCTIONS), INSTRUCTIONS):
        m = re.fullmatch(r'別表([ⅠⅡⅣ])', label.split('［')[0].strip())
        if m and link.endswith('.xlsx'):
            found.setdefault(m[1], set()).add(link)
    if set(found) != {'Ⅰ', 'Ⅱ', 'Ⅳ'} or any(len(links) != 1 for links in found.values()):
        raise PageChanged(f'{INSTRUCTIONS}: expected one 別表Ⅰ, Ⅱ and Ⅳ, found '
                          f'{ {k: len(v) for k, v in found.items()} }')
    return [Item(f'beppyo{digit}-{link.rsplit("/", 1)[1]}', link)
            for mark, digit in (('Ⅰ', 1), ('Ⅱ', 2), ('Ⅳ', 4)) for link in found[mark]]


def rousai(web):
    """労災 masters. File names say nothing, and each revision has a section with the same labels."""
    page = _page(web, ROUSAI)
    heads = list(re.finditer(r'<p[^>]*>\s*・(令和\d+年\d+月改定版)\s*</p>', page))
    names = [m[1] for m in heads]
    if ROUSAI_SECTION not in names:
        raise PageChanged(f'{ROUSAI}: no section {ROUSAI_SECTION}, only {names}')
    start = heads[names.index(ROUSAI_SECTION)].end()
    section = page[start:].split('</table>', 1)[0]
    items = []
    for link, label, row in _links(section, ROUSAI):
        number = ROUSAI_FILES.get(label.split('［')[0])
        if number and link.endswith('.csv'):
            m = re.search(r'令和(\d+)年(\d+)月(\d+)日', row)
            if not m:
                raise PageChanged(f'{ROUSAI}: no 更新日 for {label}')
            date = f'{2018 + int(m[1])}{int(m[2]):02d}{int(m[3]):02d}'
            items.append(Item(f'rezept-master-{number}-{date}.csv', link))
    if len(items) != len(ROUSAI_FILES):
        raise PageChanged(f'{ROUSAI}: found {[i.name for i in items]} in {ROUSAI_SECTION}')
    return items


def discover(web):
    """Return (items, alerts)."""
    items, alerts = [], []
    for source in (kihon, prices, generic, instructions, rousai):
        try:
            items += source(web)
        except PageChanged as e:
            alerts.append(str(e))
    # Things that need a person: a new page or series replaces the one watched here.
    moved = {PRICES.format(FISCAL_YEAR + 1): '薬価 has a page for the next fiscal year',
             GENERIC.format((FISCAL_YEAR + 1) % 100): '一般名 has a page for the next fiscal year',
             f'{KIHON}{SERIES}/kihonmasta_01.html': f'基本マスター has moved {SERIES} aside for a new series'}
    alerts += [f'{text}: {url}' for url, text in moved.items() if web.exists(url)]
    years = [int(y) for y in re.findall(r'・令和(\d+)年\d+月改定版', _page(web, ROUSAI))]
    if years and max(years) > int(re.search(r'\d+', ROUSAI_SECTION)[0]):
        alerts.append(f'労災 has a section for 令和{max(years)}年: {ROUSAI}')
    return items, alerts


def rows_in(name, raw):
    """Check that a download is what its name says; return its rows, if CSV."""
    if name.endswith('.xlsx'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            z.getinfo('xl/workbook.xml')
        return None
    if name.endswith('.zip'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(z.infolist()[0])
    rows = [r for r in csv.reader(io.StringIO(raw.decode('cp932'), newline='')) if r and r != ['\x1a']]
    if not rows or len(rows[0]) < 15:
        raise ValueError(f'{name}: this is not a master file')
    return len(rows)


def _superseded(folder, name):
    """These files are complete and read alone, so a new edition replaces the old one."""
    pattern = None
    for shape, others in ((r'tp\d{8}(-01_0\d\.xlsx)', r'tp*\1'), (r'(ippanmeishohoumaster_)\d+\.xlsx', r'\1*.xlsx'),
                          (r'(beppyo\d-)\d+\.xlsx', r'\1*.xlsx'), (r'(ck_ALL_)\d{8}\.zip', r'\1*.zip')):
        if m := re.fullmatch(shape, name):
            pattern = m.expand(others)
    return [p for p in folder.glob(pattern) if p.name != name] if pattern else []


def load_manifest(data):
    path = data / 'manifest.json'
    return json.loads(path.read_text('utf-8')) if path.exists() else {}


def update(data, web, dry_run=False):
    """Download what is new; return (messages, alerts)."""
    folder, seen = data / SERIES, load_manifest(data)
    items, alerts = discover(web)
    if len({i.name for i in items}) != len(items):
        raise PageChanged('two links have the same file name')
    with ThreadPoolExecutor(4) as pool:
        stamps = dict(zip(items, pool.map(lambda i: web.stamp(i.url), items)))
    messages, added = [], False
    for item in items:
        old, stamp = seen.get(item.name), stamps[item]
        if old and old.get('skipped'):
            continue
        if old and stamp['modified'] and {k: old[k] for k in ('url', 'modified', 'size')} == {'url': item.url, **stamp}:
            continue
        if dry_run:
            messages.append(f'{item.name}: {"replaced" if old else "new"}')
            continue
        raw = web.get(item.url)
        entry = {'url': item.url, **stamp, 'sha256': hashlib.sha256(raw).hexdigest()}
        path = folder / item.name
        same = path.exists() and path.read_bytes() == raw  # only the time stamp or address changed
        note = f'{item.name}: {"replaced" if path.exists() else "new"}'
        count = rows_in(item.name, raw)
        if count is not None:
            entry['rows'] = count
            note += f', {count:,} rows'
            if item.count not in (None, count):
                entry['page_rows'] = item.count
                note += f' (the page says {item.count:,})'
        seen[item.name] = entry
        if same:
            added |= not old
            continue
        for other in _superseded(folder, item.name):
            other.unlink()
            seen.pop(other.name, None)
        folder.mkdir(exist_ok=True)
        path.write_bytes(raw)
        messages.append(note)
    known = json.dumps(seen)
    if any((data / orca.FOLDER).glob('*.xlsx')):
        more, problems = orca.update(data, web, seen, dry_run)
        messages, alerts = messages + more, alerts + problems
        added |= json.dumps(seen) != known
    # New time stamps alone are not worth a pull request; they are saved with the next file.
    if messages and not dry_run or added:
        (data / 'manifest.json').write_text(
            json.dumps(dict(sorted(seen.items())), ensure_ascii=False, indent=1) + '\n', 'utf-8')
    return messages, alerts


def set_release_name(package, today=None):
    """The release is named after the day of the update, e.g. 2026年12月23日."""
    today = today or datetime.now(timezone(timedelta(hours=9)))
    text = package.read_text('utf-8')
    new, n = re.subn(r'("release_name":\s*")[^"]*"', rf'\g<1>{today.year}年{today.month}月{today.day}日"', text)
    if n != 1:
        raise ValueError('package.json: no release_name')
    package.write_text(new, 'utf-8')


def main():
    p = argparse.ArgumentParser(prog='ssk.watch', description=__doc__.split('\n\n')[1])
    p.add_argument('--data', type=Path, default=ROOT / 'DATA')
    p.add_argument('--check', action='store_true', help='only list what is new')
    p.add_argument('--alerts', type=Path, help='write alerts to this file')
    args = p.parse_args()
    messages, alerts = update(args.data, Web(), args.check)
    print(*(messages or ['Nothing new.']), sep='\n')
    if messages and not args.check:
        set_release_name(ROOT / 'package.json')
    if args.alerts:
        args.alerts.write_text(''.join(f'- {a}\n' for a in alerts), 'utf-8')
    if alerts:
        print('\nNeeds attention:', *alerts, sep='\n', file=sys.stderr)


if __name__ == '__main__':
    main()
