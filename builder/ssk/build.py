"""Assemble the nine release assets."""
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import comment_links, kisai, masters, rvlb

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


def build(data, legacy=False, **options):
    """Return ({master name: container}, problems)."""
    data = Path(data)
    problems = []
    records = masters.load(data, legacy, problems=problems, **options)
    if legacy:
        items, index, missing = kisai.build(
            data / '記載事項等', records['診療行為'], records['特定器材'], records['コメント'])
    else:
        workbooks = {kind: masters.newest(data, sheet.pattern)[-1] for kind, sheet in comment_links.SHEETS.items()}
        items, index, missing = comment_links.build(
            masters.read_csv(masters.newest(data, comment_links.TABLE)[-1]), workbooks, records['コメント'])
        # 医薬品 come last, so that the others keep their places.
        more, medicines, unknown = comment_links.build_medicines(
            masters.newest(data, comment_links.MEDICINES)[-1], records['医薬品'], records['コメント'], masters.ACTIVE)
        if both := index.keys() & medicines.keys():
            raise ValueError(f'記載事項等: {min(both)} is not only a 医薬品')
        index.update((code, [i + len(items) for i in rows]) for code, rows in medicines.items())
        items, missing = items + more, missing + unknown
    problems += ['記載事項等 ' + m for m in missing]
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


def verify_zip(path, name, blob, count):
    """Read a finished zip back and make sure that it holds the data."""
    with zipfile.ZipFile(path) as z:
        if z.namelist() != [name + '.data'] or z.read(name + '.data') != blob:
            raise ValueError(f'{path.name}: the zip does not contain the data that was written')
    box = rvlb.loads(blob)
    if box['dataClassName'] != name or len(box[name]) != count or not count:
        raise ValueError(f'{path.name}: expected {count} {name} records, found {len(box[name])}')


def write(result, out):
    """Write and verify all nine zips, then move them to out together."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix='.building-') as tmp:
        def one(item):
            number, name = item
            path, count = Path(tmp) / f'data.{number}.zip', len(result[name][name])
            blob = rvlb.dumps(result[name])
            write_zip(path, name, blob)
            verify_zip(path, name, blob, count)
            return path, name, count
        with ThreadPoolExecutor(4) as pool:  # LZMA is slow and releases the GIL
            done = list(pool.map(one, ASSETS.items()))
        return [(path.replace(out / path.name), name, count) for path, name, count in done]


def install(zips, resources):
    """Unpack the nine zips into a component's Resources folder."""
    for number, name in ASSETS.items():
        with zipfile.ZipFile(Path(zips) / f'data.{number}.zip') as z:
            (Path(resources) / f'{name}.data').write_bytes(z.read(name + '.data'))
