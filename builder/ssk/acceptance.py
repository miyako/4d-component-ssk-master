"""python3 -m ssk.acceptance --tool4d PATH [--zips dist]

Install the zips in the component, open it from a host project with tool4d and
compare what Rezept.get() and query() return with the zips' contents.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from . import rvlb
from .build import ASSETS
from .build import install as install_data

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 120


def read_zips(folder):
    boxes = {}
    for number, name in ASSETS.items():
        with zipfile.ZipFile(folder / f'data.{number}.zip') as z:
            boxes[name] = rvlb.loads(z.read(name + '.data'))
        if not boxes[name][name]:
            sys.exit(f'data.{number}.zip: {name} is empty')
    return boxes


def questions(boxes):
    """Requests for the 4D method, with the expected answers."""
    request = {'count': list(ASSETS.values()), 'get': [], 'query': [], 'payer': '12'}
    expected = {'count': {n: len(boxes[n][n]) for n in ASSETS.values()}, 'get': [], 'query': []}
    for name, box in boxes.items():
        codes = list(box['code'])
        for code in dict.fromkeys(codes[i * (len(codes) - 1) // 4] for i in range(5) if codes):
            request['get'].append({'master': name, 'code': code})
            expected['get'].append(box[name][int(box['code'][code].path.rsplit('/', 1)[1])])
        if name in ('単位', '地方公費', '記載事項等'):
            continue
        kinds = [r['項目']['変更区分'] for r in box[name]]
        for kind in sorted(set(kinds)):
            request['query'].append({'master': name, 'where': '項目.変更区分 === :1', 'value': kind})
            expected['query'].append(kinds.count(kind))
    index = boxes['記載事項等']['診療行為コード']
    for code in list(index)[::len(index) // 8]:
        request['query'].append({'master': '記載事項等', 'where': '診療行為コード = :1', 'value': f'@{code}@'})
        expected['query'].append(len(index[code]))
    request['get'].append({'master': '診療行為', 'code': '000000000'})
    expected['get'].append(None)
    expected['kisai'] = boxes['記載事項等']['記載事項等'][0]
    return request, expected


def install(work, folder):
    """Lay out host/Components/rezept.4dbase with the new data."""
    host = work / 'host'
    shutil.copytree(ROOT / 'builder' / 'acceptance', host)
    component = host / 'Components' / 'rezept.4dbase'
    for part in ('Project', 'Plugins', 'Resources'):
        shutil.copytree(ROOT / 'rezept' / part, component / part,
                        ignore=shutil.ignore_patterns('*.data', 'DerivedData'))
    install_data(folder, component / 'Resources')
    return host / 'Project' / 'acceptance.4DProject'


def run(tool4d, folder):
    """Return a list of differences."""
    request, expected = questions(read_zips(folder))
    with tempfile.TemporaryDirectory(prefix='ssk-') as tmp:
        work = Path(tmp).resolve()
        project, home = install(work, folder), work / 'home'
        home.mkdir()
        (work / 'request.json').write_text(json.dumps(request, ensure_ascii=False), 'utf-8')
        # A home of its own: the component prefers data that was downloaded to
        # the user's preferences folder.
        env = {**os.environ, 'HOME': str(home), 'CFFIXED_USER_HOME': str(home)}
        done = subprocess.run(
            [tool4d, str(project), '--skip-onstartup', '--startup-method=acceptance',
             f'--user-param={work}', '--dataless'],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=TIMEOUT, env=env)
        answer = work / 'answer.json'
        if not answer.exists():
            return [f'4D gave no answer (exit {done.returncode}): {(done.stdout + done.stderr).strip()[-1500:]}']
        got = json.loads(answer.read_text('utf-8-sig'))
    print(f"4D {got['version']}: {len(request['get'])} get(), {len(request['query'])} query()")
    found = [f'count {n}: {got["count"].get(n)}, expected {c}'
             for n, c in expected['count'].items() if got['count'].get(n) != c]
    for kind in ('get', 'query'):
        if len(got[kind]) != len(expected[kind]):
            found.append(f'{kind}: {len(got[kind])} answers, expected {len(expected[kind])}')
        found += [f'{kind} {q}: {str(a)[:200]}, expected {str(e)[:200]}'
                  for q, a, e in zip(request[kind], got[kind], expected[kind]) if a != e]
    if got.get('kisai') != expected['kisai']:
        found.append('記載事項等: the first item differs')
    if (got.get('kouhi') or {}).get('制度の略称') != '生保':
        found.append(f"公費().parse('12'): {got.get('kouhi')}")
    return found


def main():
    p = argparse.ArgumentParser(prog='ssk.acceptance', description=__doc__.split('\n\n')[1])
    p.add_argument('--tool4d', required=True, help='path of the tool4d executable')
    p.add_argument('--zips', type=Path, default=ROOT / 'dist')
    args = p.parse_args()
    found = run(args.tool4d, args.zips)
    if found:
        sys.exit('\n'.join(found[:20]))
    print('The component returns the data in the zips.')


if __name__ == '__main__':
    main()
