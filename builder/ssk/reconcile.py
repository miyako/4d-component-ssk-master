"""Compare the merged masters with the newest official 全件 files."""
from . import columns, masters


def _key(name, record):
    if name == 'コメント':
        return tuple(record['コメントコード'][k] for k in ('区分', 'パターン', '番号'))
    return record[name + 'コード']


def _get(record, field):
    for k in field:
        record = record.get(k) if record else None
    return record


def _sources(data, name):
    """The newest complete list(s) that define a master."""
    if name in masters.SOURCES:
        return [path for path, _ in masters.official(data, name)]
    return masters.csv_files(data, {'傷病名': 'b_*', '修飾語': 'z_*'}[name])[-1:]


NAMES = (*masters.SOURCES, '傷病名', '修飾語')


def compare(data, name, records):
    """Return a list of differences between records and the official files."""
    cols = getattr(columns, name + '_COLUMNS') + getattr(columns, name + '_COLUMNS_R08', [])
    paths = _sources(data, name)
    if not paths:
        return [f'{name}: no 全件 file to compare with']
    by_key = {_key(name, r): r for r in records}
    active = {k for k, r in by_key.items() if r['項目']['変更区分'] in masters.ACTIVE}
    found, listed = [], set()
    if len(by_key) != len(records):
        found.append(f'{name}: {len(records) - len(by_key)} duplicate codes')
    for path in paths:
        for row in masters.read_csv(path):
            if row[0] in masters.ENDED:
                continue
            key = tuple(row[2:5]) if name == 'コメント' else row[2]
            listed.add(key)
            if key not in active:
                found.append(f'{name} {key}: in {path.name} but not active here')
                continue
            for field, i in [(('項目', '変更区分'), 0), *cols]:
                if _get(by_key[key], field) != row[i]:
                    found.append(f'{name} {key} {"/".join(field)}: {_get(by_key[key], field)!r}, '
                                 f'{path.name} has {row[i]!r}')
    found += [f'{name} {key}: active here but not in {", ".join(p.name for p in paths)}'
              for key in sorted(active - listed)]
    return found


def mismatches(data, result):
    """Every difference between the result and the official files."""
    newer = []
    for name, (pattern, _) in masters.SOURCES.items():
        files = masters.csv_files(data, pattern)
        after = [p.name for p in files[max(i for i, p in enumerate(files) if masters.is_full(p)) + 1:]]
        if after:
            newer.append(f'{name}: {", ".join(after)} came after the newest 全件 file; add the 全件 file '
                         'published with it')
    return newer + [line for name in NAMES for line in compare(data, name, result[name][name])]
