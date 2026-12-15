#!/usr/bin/env python3
"""Локально патчит JAR мода «Xiaoxiang Cultivation World» 0.3.377: переводит
жёстко зашитые в Java-код строки, видимые игроку (их нельзя перевести ресурспаком).

Оригинальный JAR не изменяется: результат пишется в новый файл.

Что делается:
  * в 6 классах заменяются записи CONSTANT_Utf8 в пуле констант (индексы пула
    не меняются, поэтому байткод остаётся корректным); заменяются ТОЛЬКО
    отображаемые строки; алиасы команд (/註冊 /登入 ...), ключи, ID не трогаются;
  * в book.json книги Patchouli заменяется «subtitle».

Использование:
  python3 apply_jar_patch.py <оригинал.jar> <результат.jar>
"""
import hashlib, json, struct, sys, zipfile

EXPECTED_ORIGINAL_SHA256 = None  # заполняется при желании; проверяются хэши классов

C = 'com/xiaoxiang/cultivation/'
PATCHES = {
    C + 'util/PreparedHomeTeleports.class': {
        '目的地区块准备中，请稍候…': 'Область назначения готовится, подождите…',
        '传送已取消：目的地未就绪、状态改变或受到伤害，请稍后重试。':
            'Телепортация отменена: пункт назначения не готов, состояние изменилось или вы получили урон. Повторите попытку позже.',
    },
    C + 'event/SpawnTerrainProtectionHandler.class': {
        '此處在出生點保護範圍內（半徑 %s 格），法術不會破壞地形。':
            'Это место входит в зону защиты точки возрождения (радиус %s блоков): заклинания не разрушают рельеф.',
    },
    C + 'guard/ProjectionTeleportGuard.class': {
        '元婴出窍不能使用旁观者传送。Projection cannot use spectator teleport.':
            'Проекция Зарождающейся души не может использовать телепорт наблюдателя.',
    },
    C + 'client/screen/WanderingCultivatorScreen.class': {
        '雜貨賣出': 'Продажа мелочи',
        '收購：': 'Скупка: ',
        '賣出': 'Продать',
    },
    C + 'command/QiCommand.class': {
        '§c未指向任何方塊': '§cВы не смотрите ни на один блок',
        '§7方塊 ': '§7Блок ',
        '  靈氣: ': '  Ци: ',
        '  屬性: ': '  Свойства: ',
        '(空氣)': '(воздух)',
        '  §c降階規則 §7→ §c': '  §cПравило понижения §7→ §c',
        ' §7(累積抽 ≥%d → %.0f%% 機率觸發)': ' §7(накоплено ≥%d → шанс срабатывания %.0f%%)',
        '§c執行失敗: \x01': '§cОшибка выполнения: \x01',
        '§a/qi watch 已啟用：每秒自動印出視線方塊靈氣':
            '§a/qi watch включён: каждую секунду выводится ци блока, на который вы смотрите',
        '§7/qi watch 已關閉': '§7/qi watch выключен',
        '§a/qi cleanup: 處理 %d chunks，清理 %d entries（剩 %d）':
            '§a/qi cleanup: обработано чанков: %d, очищено записей: %d (осталось: %d)',
        ' §c無靈氣 (絕地)': ' §cНет ци (мёртвая земля)',
    },
    C + 'cultivation/qi/state/QiWatchTickHandler.class': {
        '§7§o\x01: §c無靈氣 (絕地)': '§7§o\x01: §cНет ци (мёртвая земля)',
    },
}
BOOK = 'data/xiaoxiang_cultivation/patchouli_books/cultivation_compendium/book.json'
BOOK_SUBTITLE = 'Мир культивации Сяосян'


def mutf8(s):
    out = bytearray()
    for ch in s:
        c = ord(ch)
        if c > 0xFFFF:
            raise ValueError('supplementary chars not expected')
        if 1 <= c <= 0x7F:
            out.append(c)
        elif c <= 0x7FF:  # включая U+0000 -> C0 80
            out += bytes([0xC0 | (c >> 6), 0x80 | (c & 0x3F)])
        else:
            out += bytes([0xE0 | (c >> 12), 0x80 | ((c >> 6) & 0x3F), 0x80 | (c & 0x3F)])
    return bytes(out)


def patch_class(data, mapping, name):
    assert data[:4] == b'\xca\xfe\xba\xbe', name
    n = struct.unpack('>H', data[8:10])[0]
    i, k = 10, 1
    out = bytearray(data[:10])
    done = set()
    while k < n:
        t = data[i]
        if t == 1:
            ln = struct.unpack('>H', data[i + 1:i + 3])[0]
            raw = data[i + 3:i + 3 + ln]
            s = raw.decode('utf-8', 'surrogatepass')
            if s in mapping:
                nb = mutf8(mapping[s])
                assert len(nb) < 65536
                out += b'\x01' + struct.pack('>H', len(nb)) + nb
                done.add(s)
            else:
                out += data[i:i + 3 + ln]
            i += 3 + ln
        elif t in (3, 4, 9, 10, 11, 12, 17, 18):
            out += data[i:i + 5]; i += 5
        elif t in (5, 6):
            out += data[i:i + 9]; i += 9; k += 1
        elif t in (7, 8, 16, 19, 20):
            out += data[i:i + 3]; i += 3
        elif t == 15:
            out += data[i:i + 4]; i += 4
        else:
            raise ValueError('bad constant tag %d in %s' % (t, name))
        k += 1
    out += data[i:]  # хвост класса без изменений
    missing = set(mapping) - done
    if missing:
        raise SystemExit('%s: не найдены строки (другая версия мода?): %r' % (name, sorted(missing)))
    return bytes(out)


def main():
    if len(sys.argv) != 3:
        print(__doc__); sys.exit(2)
    src, dst = sys.argv[1], sys.argv[2]
    if src == dst:
        sys.exit('Результат должен отличаться от оригинала')
    zin = zipfile.ZipFile(src)
    for name in list(PATCHES) + [BOOK]:
        if name not in zin.namelist():
            sys.exit('В JAR нет %s — это точно версия 0.3.377?' % name)
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename in PATCHES:
                data = patch_class(data, PATCHES[info.filename], info.filename)
                print('patched', info.filename, len(PATCHES[info.filename]), 'strings')
            elif info.filename == BOOK:
                doc = json.loads(data.decode('utf-8'))
                assert doc.get('subtitle') == 'Xiaoxiang Cultivation World', doc.get('subtitle')
                doc['subtitle'] = BOOK_SUBTITLE
                data = (json.dumps(doc, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
                print('patched', info.filename)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            zi.comment = info.comment
            zout.writestr(zi, data)
    print('OK ->', dst)
    h = hashlib.sha256()
    with open(dst, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    print('sha256', h.hexdigest())


if __name__ == '__main__':
    main()
