"""python3 -m ssk.report BEFORE AFTER --out report.md

Describe, as Markdown for a pull request, how the masters differ between two
DATA folders. Exits with 1 if the new data does not pass the release checks.
"""
import argparse
import re
import sys
from pathlib import Path

from . import checks
from .build import build, code_of
from .masters import ACTIVE
from .watch import load_manifest

ROOT = Path(__file__).resolve().parents[2]
LIMIT = 60_000  # GitHub accepts 65,536 characters
NAMES = {'コメント': 'コメント文/漢字名称', '医薬品': '医薬品名・規格名/漢字名称', '修飾語': '修飾語名称',
         '傷病名': '傷病名称', '診療行為': '診療行為省略名称/省略漢字名称', '単位': '内容',
         '地方公費': '短縮制度名', '特定器材': '特定器材名・規格名/漢字名称'}
# Fields that change with every edition and say nothing on their own.
NOISE = re.compile(r'(^|/)(ID|変更年月日|公表順序番号|旧金額.*|旧点数.*|[^/]*桁数|[^/]*変更区分|[^/]*_変更情報)(/|$)')


def flat(value, path=''):
    if isinstance(value, dict):
        for key, v in value.items():
            yield from flat(v, f'{path}/{key}' if path else key)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from flat(v, f'{path}/{i}')
    elif not NOISE.search(path):
        yield path, value


def active(record):
    return record.get('項目', {}).get('変更区分', '0') in ACTIVE


def compare(name, before, after):
    """Return {'追加': [...], '変更': [...], '廃止': [...]} with (code, name, detail) rows."""
    old, new = ({code_of(name, r): r for r in box[name][name]} for box in (before, after))
    out = {'追加': [], '変更': [], '廃止': []}
    for code, record in new.items():
        was = old.get(code)
        title = dict(flat(record)).get(NAMES[name], '')
        if active(record) and not (was and active(was)):
            out['追加'].append((code, title, '復活' if was else ''))
        elif was and active(was) and not active(record):
            end = record['項目'].get('廃止年月日', '')
            out['廃止'].append((code, title, '' if end == '99999999' else end))
        elif active(record):
            a, b = dict(flat(was)), dict(flat(record))
            fields = [k for k in {**a, **b} if _plain(a.get(k)) != _plain(b.get(k))]
            if fields:
                shown = [f'{k}: {_short(a.get(k))} → {_short(b.get(k))}' for k in fields[:3]]
                if len(fields) > 3:
                    shown.append(f'ほか{len(fields) - 3}項目')
                out['変更'].append((code, title, '、'.join(shown)))
    out['廃止'] += [(code, dict(flat(r)).get(NAMES[name], ''), '削除') for code, r in old.items() if code not in new]
    return out


def _plain(value):
    """Blank and zero mean the same; editions switch between them."""
    return value.strip('0. ') and value if isinstance(value, str) else value or ''


def _short(value):
    text = '空' if value in (None, '') else str(value)
    return text if len(text) <= 40 else text[:39] + '…'


def _cell(text):
    """Text from the official files, shown literally (no links, mentions or markup)."""
    text = str(text).replace('`', "'").replace('|', '｜').replace('\n', ' ')
    return f'`{text}`' if text.strip() else ''


def files(before, after):
    """What the manifests say about new and replaced files."""
    old, new = load_manifest(before), load_manifest(after)
    lines = []
    for name, entry in new.items():
        if entry.get('skipped') or old.get(name, {}).get('sha256') == entry['sha256']:
            continue
        line = f"- [{name}]({entry['url']}): {'replaced' if name in old else 'new'}"
        if 'rows' in entry:
            line += f", {entry['rows']:,} rows"
        if 'page_rows' in entry:
            line += f" (**the page says {entry['page_rows']:,}**)"
        lines.append(line)
    return lines


def render(file_lines, found, changes, kisai, limit):
    lines = ['## Release checks', '']
    if found:
        lines += ['**Failed: merging this will not publish a release.**', '', *(f'- {_cell(f)}' for f in found[:20])]
        if len(found) > 20:
            lines.append(f'- and {len(found) - 20:,} more')
    else:
        lines.append('All passed. Merging this publishes a release.')
    lines += ['', '## Official files', '', *(file_lines or ['- none'])]
    if changes:
        lines += ['', '## Records', '', '| Master | 追加 | 変更 | 廃止 |', '|---|--:|--:|--:|']
        lines += [f'| {n} | ' + ' | '.join(f'{len(rows):,}' for rows in groups.values()) + ' |'
                  for n, groups in changes.items()]
        lines.append(f'\n記載事項等: {kisai:,} items changed.')
        for name, groups in changes.items():
            for kind, rows in groups.items():
                if not rows or not limit:
                    continue
                lines += ['', f'<details><summary>{name} {kind} ({len(rows):,})</summary>', '',
                          '| コード | 名称 | |', '|---|---|---|',
                          *(f'| {code} | {_cell(title)} | {_cell(detail)} |' for code, title, detail in rows[:limit])]
                if len(rows) > limit:
                    lines.append(f'\n… and {len(rows) - limit:,} more')
                lines += ['', '</details>']
    return '\n'.join(lines) + '\n'


def report(before, after, baseline):
    """Return (render function by limit, failures, new result)."""
    file_lines = files(before, after)
    old, _ = build(before)
    try:
        new, _ = build(after)
        found = checks.run(after, new, baseline)
    except Exception as e:  # any damaged or unexpected file; the reader needs to know which
        return (lambda limit: render(file_lines, [f'{type(e).__name__}: {e}'], {}, 0, limit)), True, None
    changes = {n: compare(n, old, new) for n in new if n != '記載事項等'}
    items = [{}, {}]
    for seen, box in zip(items, (old, new)):
        for r in box['記載事項等']['記載事項等']:
            seen.setdefault((r['別表'], r['項番']), []).append(dict(flat(r)))
    kisai = sum(items[0].get(k) != items[1].get(k) for k in {**items[0], **items[1]})
    return (lambda limit: render(file_lines, found, changes, kisai, limit)), bool(found), new


def main():
    p = argparse.ArgumentParser(prog='ssk.report', description=__doc__.split('\n\n')[1])
    p.add_argument('before', type=Path)
    p.add_argument('after', type=Path)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--full', type=Path, help='also write a report without limits')
    p.add_argument('--baseline', type=Path, default=ROOT / 'builder' / 'counts.json')
    args = p.parse_args()
    text, failed, new = report(args.before, args.after, args.baseline)
    args.out.write_text(next(t for limit in (50, 20, 5, 0) if len(t := text(limit)) < LIMIT or not limit), 'utf-8')
    if args.full:
        args.full.write_text(text(10 ** 9), 'utf-8')
    if failed:
        sys.exit(1)
    checks.accept(new, args.baseline)  # reviewed together with the data


if __name__ == '__main__':
    main()
