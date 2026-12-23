"""記載事項等: link 別表Ⅰ to 診療行為 and コメント (port of _Export.setup_k)."""
import json
import re
import unicodedata

from . import xlsx
from .kisai_rules import RENAME, SEARCH, 複数月検査

# These names map to a fixed code list, DATA/記載事項等/<name>.json
CODE_LISTS = ('悪性腫瘍組織検査１', '悪性腫瘍遺伝子検査', '障害者施設等入院基本料',
              '一般病棟入院基本料', '精神病棟入院基本料', '特定機能病院入院基本料')
FREE_TEXT = '810000001'


def fold(text):
    """Approximate 4D's "=": ignore case, width and hiragana/katakana."""
    text = unicodedata.normalize('NFKC', text).casefold()
    return ''.join(chr(ord(c) - 0x60) if 'ァ' <= c <= 'ヶ' else c for c in text)


def matcher(*patterns):
    """Test for 4D-style equality, where "@" matches anything."""
    tests = [re.compile('.*'.join(re.escape(fold(p)) for p in pattern.split('@')), re.S)
             for pattern in patterns]
    return lambda folded: any(t.fullmatch(folded) for t in tests)


_RENAME = [(matcher(a), b) for a, b in RENAME]
_SEARCH = [(matcher(a), b) for a, b in SEARCH]
_KEEP_KASAN = {fold(f'1,500グラム未満の{x}加算') for x in ('乳幼児', '新生児', '小児')}


def _strip(pattern, text):
    while m := re.search(pattern, text):
        text = text[:m.start(1)] + text[m.end(1):]
    return text


def clean_name(text):
    for test, name in _RENAME:
        if test(fold(text)):
            text = name
            break
    text = _strip(r'(の注\d+.*)', text)
    if fold(text) not in _KEEP_KASAN:
        text = _strip(r'(の.*加算(の[イロハニホヘト])?)', text)
    for pattern in (r'(「\d+」.*)', r'(「通則\d+」.*)', r'(（(.*)場合）)', r'(「注\d+」の場合)',
                    r'(を算定している患者について.+場合)', r'(（(.*)使用）)', r'(の[イロハニホヘト])',
                    r'(（入院外?）)'):
        text = _strip(pattern, text)
    if m := re.search(r'^\s*(.*?)\s*$', text):
        text = m[1]
    return text.replace(',', '').replace('\r', '')


class Linker:
    def __init__(self, folder, 診療行為, 特定器材, コメント):
        self.names = [(fold(r['基本漢字名称']), r['診療行為コード']) for r in 診療行為]
        self.medical = {r['診療行為コード']: r for r in 診療行為}
        self.materials = [r['特定器材コード'] for r in 特定器材
                          if '1' <= r['項目']['告示番号']['区分番号'] <= '209']
        self.comments = {}
        for r in コメント:
            c = r['コメントコード']
            self.comments.setdefault((c['区分'], c['パターン'], c['番号']), []).append(r)
        self.lists = {n: set(json.loads((folder / f'{n}.json').read_text('utf-8-sig'))) for n in CODE_LISTS}

    def by_name(self, *patterns):
        test = matcher(*patterns)
        return [code for name, code in self.names if test(name)]

    def codes(self, name):
        key = fold(name)
        for list_name, wanted in self.lists.items():
            if key == fold(list_name):
                return [c for c in self.medical if c in wanted]
        if key == fold('病理診断料'):
            return self.by_name('組織診断料@', '細胞診断料@')
        if key == fold('特定保険医療材料'):
            return self.materials
        if key == fold('算定回数が複数月に１回のみとされている検査'):
            return self.by_name(*複数月検査)
        if key == fold('ＭＥＴｅｘ14遺伝子検査'):
            return self.by_name(
                '悪性腫瘍組織検査（処理が容易）（医薬品適応判定の補助等）（肺癌におけるＭＥＴｅｘ１４遺伝子検査（次世代シーケンシングを除く。））',
                '悪性腫瘍組織検査（処理が複雑なもの）（肺癌におけるＭＥＴｅｘ１４遺伝子検査（次世代シーケンシング））')
        if key == fold('在宅患者診療・指導料'):
            return self.by_name('在宅患者訪問診療料@', '在宅患者訪問看護・指導料@')
        for test, query in _SEARCH:
            if test(key):
                return self.by_name(query)
        return self.by_name(name + '@')

    def choice(self, code):
        """The コメント or 診療行為 record that a code in column E stands for."""
        found = self.comments.get((code[:1], code[1:3], str(int(code[3:] or 0))), [])
        if len(found) == 1:
            return found[0]
        return self.medical.get(code)


def build(folder, 診療行為, 特定器材, コメント, continuations=False):
    """Return (記載事項等, {診療行為コード: [index into 記載事項等]}, problems).

    Rows marked "*" in column F or G continue the item above. The 4D version
    reads the marks but never imports those rows, so published files hold only
    the first condition of each item. continuations=True includes them.
    """
    files = sorted([*folder.glob('記載事項等*.xlsx'), *folder.glob('摘要欄への記載事項等一覧*.xlsx')])
    if len(files) != 1:
        raise ValueError(f'記載事項等: expected one file, found {[f.name for f in files]}')
    linker = Linker(folder, 診療行為, 特定器材, コメント)
    items, problems, codes, steps, item = [], [], [], None, None

    for n, r in enumerate(xlsx.read(files[0])[0][1:], 2):
        if not any(r):
            continue
        same_comment = '*' in fold(r[6])             # G: 前のコメントのつづき
        same_item = same_comment or '*' in fold(r[5])  # F: 前の事項の条件のつづき
        if same_item and not continuations:
            continue
        if not same_item:
            name = clean_name(r[2])
            codes = linker.codes(name)
            item = {'項番': r[0], '区分': r[1], '診療行為名称等': r[2], '診療行為名称': name, '記載事項': []}
            if codes:
                items.append(item)
            else:
                problems.append(f'row {n}: no 診療行為 matches {name!r}')
        if not codes:
            continue
        if not same_comment:
            m = re.search(r'^（(.*)場合等?）$\s*([\s\S]*)', r[3], re.M)
            entry = {'qualifier': m[1], 'message': m[2]} if m else {'message': r[3]}
            steps = entry['steps'] = []
            item['記載事項'].append(entry)
            item['診療行為コード'] = ','.join(codes)
        choices = []
        steps.append(choices)
        kind = fold(r[4])
        if kind == fold('算定日'):
            if item['記載事項']:
                item['記載事項'].pop()
            continue
        if kind == fold('メッセージ'):
            continue
        for code in re.findall(r'\d+', r[4] or FREE_TEXT):
            record = linker.choice(code)
            if record is None:
                problems.append(f'row {n}: unknown code {code}')
            else:
                choices.append(record)

    index = {}
    for i, item in enumerate(items):
        if any(e['steps'] for e in item['記載事項']):
            for code in dict.fromkeys(item['診療行為コード'].split(',')):
                index.setdefault(code, []).append(i)
    # A code is listed only when it has steps, but then with all its items.
    everywhere = {}
    for i, item in enumerate(items):
        for code in dict.fromkeys(item.get('診療行為コード', '').split(',')):
            everywhere.setdefault(code, []).append(i)
    return items, {c: everywhere[c] for c in sorted(index)}, problems
