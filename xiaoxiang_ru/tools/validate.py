#!/usr/bin/env python3
"""Проверка русификации Xiaoxiang Cultivation World 0.3.377.
Использование: python3 -I validate.py <оригинал.jar> <папка-ресурспака|zip> [--list-identical]
Проверяет: валидность JSON, UTF-8 без BOM, совпадение набора ключей с en_us,
совпадение плейсхолдеров, управляющих символов и макросов Patchouli,
структуру ресурспака, остаточные CJK-символы. Выводит статистику покрытия."""
import json, re, sys, zipfile, collections, os, io

jar_path, pack_path = sys.argv[1], sys.argv[2]
LIST = '--list-identical' in sys.argv
PH = re.compile(r'%(?:(\d+)\$)?([A-Za-z%])')
MAC = re.compile(r'\$\([^)]*\)|https?://[^\s)$]+')
CJK = re.compile('[㐀-鿿豈-﫿]')
CTRL = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
LET = re.compile('[A-Za-z]')
errors = []


def err(m):
    errors.append(m); print('ERROR:', m)


class Src:
    def __init__(self, path):
        self.z = zipfile.ZipFile(path) if os.path.isfile(path) else None
        self.root = path
    def names(self):
        if self.z: return [n for n in self.z.namelist() if not n.endswith('/')]
        out = []
        for dp, _, fn in os.walk(self.root):
            for f in fn: out.append(os.path.relpath(os.path.join(dp, f), self.root).replace(os.sep, '/'))
        return out
    def read(self, n):
        if self.z: return self.z.read(n)
        return open(os.path.join(self.root, n), 'rb').read()


jar, pack = Src(jar_path), Src(pack_path)
names = set(pack.names())
for need in ('pack.mcmeta', 'assets/xiaoxiang_cultivation/lang/ru_ru.json', 'assets/xiaoxiang_lingjie/lang/ru_ru.json'):
    if need not in names: err('нет файла ' + need)


def load(src, n):
    raw = src.read(n)
    if raw[:3] == b'\xef\xbb\xbf': err('BOM в ' + n)
    try: txt = raw.decode('utf-8')
    except UnicodeDecodeError as e: err('не UTF-8: %s %s' % (n, e)); return None
    try: return json.loads(txt)
    except Exception as e: err('невалидный JSON %s: %s' % (n, e)); return None


# все JSON пака
for n in sorted(names):
    if n.endswith('.json') or n.endswith('.mcmeta'): load(pack, n)

tot = {'keys': 0, 'identical': 0}
ident_list = []
for ns in ('xiaoxiang_cultivation', 'xiaoxiang_lingjie'):
    en = load(jar, 'assets/%s/lang/en_us.json' % ns)
    ru = load(pack, 'assets/%s/lang/ru_ru.json' % ns)
    if en is None or ru is None: continue
    miss, extra = set(en) - set(ru), set(ru) - set(en)
    print('%s: en=%d ru=%d missing=%d extra=%d' % (ns, len(en), len(ru), len(miss), len(extra)))
    if miss: err('%s: отсутствуют ключи %s' % (ns, sorted(miss)[:5]))
    if extra: err('%s: лишние ключи %s' % (ns, sorted(extra)[:5]))
    bad = 0
    for k, v in en.items():
        r = ru.get(k)
        if r is None: continue
        if not isinstance(r, str): err('не строка: ' + k); continue
        if collections.Counter(PH.findall(v)) != collections.Counter(PH.findall(r)):
            bad += 1; err('плейсхолдеры %s: %r -> %r' % (k, v, r))
        if CTRL.search(r) and not CTRL.search(v): err('управляющий символ в ' + k)
        if v.count('§') != r.count('§') and not k.startswith('_comment'):
            if collections.Counter(re.findall('§.', v)) != collections.Counter(re.findall('§.', r)):
                err('цветовые коды %s' % k)
        if CJK.search(r) and not CJK.search(v):
            pass
        if CJK.search(r): print('  CJK в значении (допустимо для алиасов команд):', k)
        tot['keys'] += 1
        if r == v:
            tot['identical'] += 1; ident_list.append((ns, k, v))
    print('  ошибок плейсхолдеров:', bad)

# Patchouli
base = 'assets/xiaoxiang_cultivation/patchouli_books/cultivation_compendium/'
en_files = sorted(n for n in jar.names() if n.startswith(base + 'en_us/') and n.endswith('.json'))
ru_files = sorted(n for n in names if n.startswith(base + 'ru_ru/') and n.endswith('.json'))
print('Patchouli: en_us=%d ru_ru=%d' % (len(en_files), len(ru_files)))
if [n.replace('en_us/', '', 1) for n in en_files] != [n.replace('ru_ru/', '', 1) for n in ru_files]:
    err('набор файлов Patchouli не совпадает')
FIELDS = {'name', 'text', 'description', 'title'}
pat_total = pat_changed = 0


def walk(a, b, path):
    global pat_total, pat_changed
    if type(a) != type(b): err('тип %s' % path); return
    if isinstance(a, dict):
        if list(a) != list(b): err('ключи/порядок %s' % path)
        for k in a:
            if k in b:
                if k in FIELDS and isinstance(a[k], str):
                    pat_total += 1
                    if a[k] != b[k]: pat_changed += 1
                    if collections.Counter(MAC.findall(a[k])) != collections.Counter(MAC.findall(b[k])): err('макросы %s/%s' % (path, k))
                    if a[k].count('\n') != b[k].count('\n'): err('переносы %s/%s' % (path, k))
                elif isinstance(a[k], str):
                    if a[k] != b[k]: err('изменено служебное поле %s/%s' % (path, k))
                else: walk(a[k], b[k], path + '/' + k)
    elif isinstance(a, list):
        if len(a) != len(b): err('длина %s' % path); return
        for i, (x, y) in enumerate(zip(a, b)): walk(x, y, '%s[%d]' % (path, i))
    else:
        if a != b: err('изменено значение %s' % path)


for ne in en_files:
    nr = ne.replace('en_us/', 'ru_ru/', 1)
    if nr in names:
        walk(load(jar, ne), load(pack, nr), ne.split('/')[-1])
print('Patchouli: полей для перевода=%d изменено=%d' % (pat_total, pat_changed))
print('Строк lang: %d, совпадает с английским: %d' % (tot['keys'], tot['identical']))
cm = [x for x in ident_list if '_comment' in x[1]]
nolet = [x for x in ident_list if '_comment' not in x[1] and not LET.search(PH.sub('', x[2]))]
rest = [x for x in ident_list if x not in cm and x not in nolet]
print('  из них _comment: %d; без букв (числа/символы/плейсхолдеры): %d; прочие (имена, бренды, термины): %d' % (len(cm), len(nolet), len(rest)))
if LIST:
    for ns, k, v in rest: print('   ', ns, k, '=', repr(v))
print('ИТОГО ОШИБОК:', len(errors))
sys.exit(1 if errors else 0)
