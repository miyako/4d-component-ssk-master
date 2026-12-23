"""Assemble the nine release assets."""
import zipfile
from pathlib import Path

from . import kisai, masters, rvlb

# Asset number -> master, as published in the GitHub releases.
ASSETS = {1: 'コメント', 2: '医薬品', 3: '記載事項等', 4: '修飾語', 5: '傷病名',
          6: '診療行為', 7: '単位', 8: '地方公費', 9: '特定器材'}


def code_of(name, record):
    if name == '地方公費':
        return record['法別番号'] + record['都道府県コード']
    if name == 'コメント':
        c = record['コメントコード']
        return f"{c['区分']}{int(c['パターン']):02d}{int(c['番号']):06d}"
    return record[name + 'コード']


def container(name, records, extra=None):
    """The object that the component's cs._Export class loads."""
    code = {}
    if name != '記載事項等':
        for i, record in enumerate(records):
            code[code_of(name, record)] = rvlb.Ref(f'#/{name}/{i}')
    return {'dataClassName': name, name: records, 'code': code, 'file': None,
            '_dataFolder': rvlb.RESOURCES_FOLDER, **(extra or {}), rvlb.NATIVE: rvlb.EXPORT_CLASS}


def build(data, continuations=False, **options):
    """Return ({master name: container}, problems)."""
    data = Path(data)
    records = masters.load(data, **options)
    items, index, problems = kisai.build(
        data / '記載事項等', records['診療行為'], records['特定器材'], records['コメント'], continuations)
    if not items or not index:
        raise ValueError('記載事項等: no records')
    result = {name: container(name, rows) for name, rows in records.items()}
    result['記載事項等'] = container('記載事項等', items, {'診療行為コード': {
        code: [rvlb.Ref(f'#/記載事項等/{i}') for i in rows] for code, rows in index.items()}})
    return result, problems


def write_zip(path, name, blob):
    info = zipfile.ZipInfo(name + '.data')  # fixed date, so equal data gives an equal zip
    info.compress_type = zipfile.ZIP_LZMA
    info.external_attr = 0o644 << 16
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr(info, blob)


def write(result, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for number, name in ASSETS.items():
        path = out / f'data.{number}.zip'
        write_zip(path, name, rvlb.dumps(result[name]))
        yield path, name, len(result[name][name])
