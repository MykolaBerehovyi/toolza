#!/usr/bin/env python3
"""Toolza — горячие клавиши для BlueStacks: быстрый ввод случайной фразы и режим спама.

Только стандартная библиотека Python (ctypes), только Windows.
Хоткеи через RegisterHotKey: пока ничего не нажато, процесс спит в GetMessage (0% CPU).
"""
import json
import os
import random
import sys
import threading
import time

# print() не должен ронять сценарий из-за символов, которых нет в кодировке консоли
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

BASE_DIR = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False) else __file__))

# ---------------------------------------------------------------- клавиши

MODS = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
MOD_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}

KEYS = {
    "enter": 0x0D, "return": 0x0D, "space": 0x20, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "pause": 0x13, "capslock": 0x14, "scrolllock": 0x91,
}
KEYS.update({chr(c + 32): c for c in range(ord("A"), ord("Z") + 1)})  # VK букв = коды заглавных
KEYS.update({str(d): 0x30 + d for d in range(10)})
KEYS.update({f"f{n}": 0x6F + n for n in range(1, 25)})
KEYS.update({f"num{d}": 0x60 + d for d in range(10)})
KEYS.update({"shift": 0x10, "ctrl": 0x11, "alt": 0x12})
KEYS.update({";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
             "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE})
# vk -> каноничное имя (первое имя из таблицы: enter, а не return)
VK_NAMES = {}
for _n, _vk in KEYS.items():
    VK_NAMES.setdefault(_vk, _n)
# Кнопки мыши (только как хоткеи): средняя, «назад» (XButton1), «вперёд» (XButton2)
MOUSE_VKS = {0x04: "mouse3", 0x05: "mouse4", 0x06: "mouse5"}
KEYS.update({name: vk for vk, name in MOUSE_VKS.items()})
VK_NAMES.update(MOUSE_VKS)
OWN_MARK = 0x544F4F4C  # dwExtraInfo наших собственных нажатий: перехватчик их не трогает
EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28}


def mouse_buttons_down():
    """Какие из кнопок мыши (mouse3/4/5) зажаты прямо сейчас (только Windows)."""
    if sys.platform != "win32":
        return set()
    import ctypes
    u = ctypes.windll.user32
    return {vk for vk in MOUSE_VKS if u.GetAsyncKeyState(vk) & 0x8000}


class MouseWatcher:
    """Кнопки мыши как хоткеи: срабатывание по фронту «отпущена -> нажата»."""

    def __init__(self):
        self.binds, self.prev = {}, set()

    def poll(self, down, mods):
        fired = [hid for (mask, vk), hid in self.binds.items() if vk in down and vk not in self.prev and mods == mask]
        self.prev = set(down)
        return fired


class KeyMatcher:
    """Режим перехвата: сопоставление нажатий с хоткеями; нажатая клавиша хоткея «съедается», автоповтор игнорируется."""

    def __init__(self):
        self.binds, self.swallowed = {}, set()

    def feed(self, vk, down, mods):
        """-> (съесть_нажатие, id_хоткея_или_None)"""
        if down:
            hid = self.binds.get((mods, vk))
            if hid is None:
                return False, None
            fire = vk not in self.swallowed
            self.swallowed.add(vk)
            return True, (hid if fire else None)
        if vk in self.swallowed:
            self.swallowed.discard(vk)
            return True, None
        return False, None


def check_step_key(name):
    """Клавиша для шага сценария: обычная клавиатурная (кнопки мыши — только как хоткей)."""
    if key_vk(name) in MOUSE_VKS:
        raise ValueError(f"{name}: кнопка мыши годится только как хоткей, не как шаг")


def key_vk(name):
    try:
        return KEYS[name.strip().lower()]
    except KeyError:
        raise ValueError(f"неизвестная клавиша: {name!r}")


def vk_to_name(vk):
    return VK_NAMES.get(vk)


def parse_hotkey(text):
    """'ctrl+alt+F8' -> (modifiers_mask, vk, [mod_names])"""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError("пустой хоткей")
    mask, names = 0, []
    for p in parts[:-1]:
        if p not in MODS:
            raise ValueError(f"неизвестный модификатор {p!r} в {text!r}")
        mask |= MODS[p]
        names.append(p)
    return mask, key_vk(parts[-1]), names


# ---------------------------------------------------------------- фразы

class PhraseBank:
    """order='random': перемешанная «колода» без повторов подряд; order='sequential': по кругу в порядке файла.
    Файл перечитывается при изменении. Какие фразы уже показаны, запоминается в <файл>.state — проход
    продолжается после перезапуска программы, «Сохранить и применить» и смены клавиш. Наборы, которые
    используют один и тот же файл, делят одну колоду (PhraseBank.shared)."""

    _shared = {}

    @classmethod
    def shared(cls, path, order="random"):
        key = (os.path.abspath(path), order)
        if key not in cls._shared:
            cls._shared[key] = cls(path, order)
        else:
            cls._shared[key].reload(force=True)  # подхватить правки файла, не теряя прогресс
        return cls._shared[key]

    def __init__(self, path, order="random"):
        self.path, self.order = path, order
        self._mtime = None
        self._phrases = []
        self._deck = []
        self._last = None
        self._pos = 0
        self._used = set()  # фразы, уже показанные в текущем проходе (режим random)
        self._lock = threading.Lock()
        self._state_path = f"{path}.state"
        self._load_state()
        self.reload(force=True)

    def _load_state(self):
        try:
            with open(self._state_path, encoding="utf-8") as f:
                st = json.load(f)
            if st.get("order") == self.order:
                self._used = {x for x in st.get("used", []) if isinstance(x, str)}
                self._pos = int(st.get("pos", 0))
                self._last = st.get("last")
        except (OSError, ValueError, TypeError):
            pass

    def _save_state(self):
        try:
            with open(self._state_path, "w", encoding="utf-8") as f:
                json.dump({"order": self.order, "used": sorted(self._used), "pos": self._pos, "last": self._last},
                          f, ensure_ascii=False)
        except OSError:
            pass  # нет прав на запись — работаем без запоминания

    def reload(self, force=False):
        mtime = os.path.getmtime(self.path)
        if not force and mtime == self._mtime:
            return
        with open(self.path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get("phrases", [])
        phrases = list(dict.fromkeys(p.strip() for p in data if isinstance(p, str) and p.strip()))  # без дублей
        if not phrases:
            raise ValueError(f"в {self.path} нет ни одной фразы")
        self._phrases, self._mtime = phrases, mtime
        # файл изменили посреди прохода: уже показанные фразы не возвращаем, остальные (и новые) перемешиваем
        self._deck = [p for p in phrases if p not in self._used]
        random.shuffle(self._deck)
        self._pos %= len(phrases)

    def reset(self):
        """Начать сначала: следующая фраза будет первой (в случайном режиме — новая колода)."""
        with self._lock:
            self._pos, self._deck, self._used = 0, [], set()
            self._save_state()

    def position(self):
        return self._pos, len(self._phrases)

    def next(self):
        with self._lock:
            try:
                self.reload()
            except (OSError, ValueError) as e:  # сломали файл на лету — продолжаем со старыми фразами
                print(f"[!] не удалось перечитать фразы: {e}")
            if self.order == "sequential":
                self._last = self._phrases[self._pos]
                self._pos = (self._pos + 1) % len(self._phrases)  # закончились — снова с первой
                self._save_state()
                return self._last
            if not self._deck:  # проход закончился (или первый запуск) — новая перемешанная колода
                self._used = set()
                self._deck = self._phrases[:]
                random.shuffle(self._deck)
                if len(self._deck) > 1 and self._deck[-1] == self._last:  # на стыке проходов не повторяем подряд
                    self._deck[0], self._deck[-1] = self._deck[-1], self._deck[0]
            self._last = self._deck.pop()
            self._used.add(self._last)
            self._save_state()
            return self._last


# ---------------------------------------------------------------- Win32

class Win32:
    def __init__(self, hook_mode=False):
        self.hook_mode = hook_mode
        self.mouse, self.keys = MouseWatcher(), KeyMatcher()
        import ctypes
        from ctypes import wintypes as wt
        self.ct, self.wt = ctypes, wt
        u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32, self.kernel32 = u, k

        PTR = ctypes.c_size_t

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                        ("time", wt.DWORD), ("dwExtraInfo", PTR)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                        ("dwExtraInfo", PTR)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]

        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wt.DWORD), ("u", _U)]

        self.INPUT, self.KEYBDINPUT = INPUT, KEYBDINPUT
        u.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SendInput.restype = wt.UINT
        u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
        u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = wt.SHORT
        u.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.OpenClipboard.argtypes = [wt.HWND]
        u.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
        u.SetClipboardData.restype = wt.HANDLE
        k.GlobalAlloc.argtypes = [wt.UINT, PTR]
        k.GlobalAlloc.restype = wt.HGLOBAL
        k.GlobalLock.argtypes = [wt.HGLOBAL]
        k.GlobalLock.restype = wt.LPVOID
        k.GlobalUnlock.argtypes = [wt.HGLOBAL]
        k.GlobalFree.argtypes = [wt.HGLOBAL]

    # --- ввод
    def _send(self, *events):
        arr = (self.INPUT * len(events))(*events)
        self.user32.SendInput(len(events), arr, self.ct.sizeof(self.INPUT))

    def _key_event(self, vk, up):
        scan = self.user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
        flags = 0x0008 | (0x0002 if up else 0) | (0x0001 if vk in EXTENDED else 0)  # SCANCODE|KEYUP|EXTENDED
        ev = self.INPUT(type=1)
        ev.ki = self.KEYBDINPUT(0, scan, flags, 0, OWN_MARK)
        return ev

    def key_down(self, vk):
        self._send(self._key_event(vk, False))

    def key_up(self, vk):
        self._send(self._key_event(vk, True))

    def type_text(self, text):
        """Юникод-ввод символ за символом (на случай, если вставка через буфер не работает)."""
        units = text.encode("utf-16-le")
        events = []
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            for up in (False, True):
                ev = self.INPUT(type=1)
                ev.ki = self.KEYBDINPUT(0, code, 0x0004 | (0x0002 if up else 0), 0, OWN_MARK)  # UNICODE|KEYUP
                events.append(ev)
        self._send(*events)

    def set_clipboard(self, text):
        data = (text + "\0").encode("utf-16-le")
        for _ in range(20):  # буфер может быть занят другой программой
            if self.user32.OpenClipboard(None):
                break
            time.sleep(0.01)
        else:
            raise OSError("не удалось открыть буфер обмена")
        try:
            self.user32.EmptyClipboard()
            h = self.kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
            p = self.kernel32.GlobalLock(h)
            self.ct.memmove(p, data, len(data))
            self.kernel32.GlobalUnlock(h)
            if not self.user32.SetClipboardData(13, h):  # CF_UNICODETEXT
                self.kernel32.GlobalFree(h)
                raise OSError("SetClipboardData не удался")
        finally:
            self.user32.CloseClipboard()

    # --- окна / состояние
    def foreground_title(self):
        buf = self.ct.create_unicode_buffer(256)
        self.user32.GetWindowTextW(self.user32.GetForegroundWindow(), buf, 256)
        return buf.value

    def is_down(self, vk):
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)

    # --- хоткеи
    def register(self, hid, mask, vk):
        if vk in MOUSE_VKS:            # кнопки мыши: опрос по таймеру (только если такие хоткеи есть)
            self.mouse.binds[(mask, vk)] = hid
        elif self.hook_mode:           # режим перехвата: низкоуровневый хук клавиатуры
            self.keys.binds[(mask, vk)] = hid
        elif not self.user32.RegisterHotKey(None, hid, mask | 0x4000, vk):  # MOD_NOREPEAT
            raise OSError(f"хоткей занят другой программой (код {self.ct.get_last_error()})")

    def _mods(self):
        d = self.is_down
        return (2 if d(0x11) else 0) | (1 if d(0x12) else 0) | (4 if d(0x10) else 0) | (8 if d(0x5B) or d(0x5C) else 0)

    def _install_hook(self, tid):
        ct, wt, u, k = self.ct, self.wt, self.user32, self.kernel32

        class KBD(ct.Structure):
            _fields_ = [("vk", wt.DWORD), ("scan", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                        ("extra", ct.c_size_t)]

        proto = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
        u.CallNextHookEx.argtypes = [ct.c_void_p, ct.c_int, wt.WPARAM, wt.LPARAM]
        u.CallNextHookEx.restype = ct.c_ssize_t
        u.SetWindowsHookExW.argtypes = [ct.c_int, proto, ct.c_void_p, wt.DWORD]
        u.SetWindowsHookExW.restype = ct.c_void_p
        u.UnhookWindowsHookEx.argtypes = [ct.c_void_p]
        u.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
        k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        k.GetModuleHandleW.restype = ct.c_void_p

        def proc(n, w, l):
            try:
                if n == 0 and w in (0x100, 0x101, 0x104, 0x105):
                    ev = ct.cast(l, ct.POINTER(KBD)).contents
                    if ev.extra != OWN_MARK:
                        vk = ev.vk
                        if vk == 0xE7:  # VK_PACKET: программа мыши «печатает» символ как юникод
                            vk = KEYS.get(chr(ev.scan & 0xFFFF).lower(), 0)
                        eat, hid = self.keys.feed(vk, w in (0x100, 0x104), self._mods())
                        if hid is not None:
                            u.PostThreadMessageW(tid, 0x8001, hid, 0)  # обработаем в цикле, а не внутри хука
                        if eat:
                            return 1
            except Exception:
                pass
            return u.CallNextHookEx(None, n, w, l)

        self._proc = proc_c = proto(proc)  # держим ссылку, иначе соберёт GC
        h = u.SetWindowsHookExW(13, proc_c, k.GetModuleHandleW(None), 0)  # WH_KEYBOARD_LL
        if not h:
            raise OSError(f"не удалось включить режим перехвата (код {ct.get_last_error()})")
        return h

    def message_loop(self, on_hotkey):
        u = self.user32
        hook = self._install_hook(self.thread_id()) if self.keys.binds else None
        timer = u.SetTimer(None, 0, 20, None) if self.mouse.binds else 0  # 50 раз/с, только при мышиных хоткеях
        msg = self.wt.MSG()
        try:
            while u.GetMessageW(self.ct.byref(msg), None, 0, 0) > 0:  # блокируется, 0% CPU
                if msg.message in (0x0312, 0x8001):  # WM_HOTKEY / из хука
                    fired = [msg.wParam]
                elif msg.message == 0x0113 and self.mouse.binds:  # WM_TIMER
                    fired = self.mouse.poll(mouse_buttons_down(), self._mods())
                else:
                    continue
                if any(on_hotkey(h) is False for h in fired):
                    break
        finally:
            if hook:
                u.UnhookWindowsHookEx(hook)
            if timer:
                u.KillTimer(None, timer)

    def thread_id(self):
        return self.kernel32.GetCurrentThreadId()

    def post_quit(self, tid):
        self.user32.PostThreadMessageW(tid, 0x0012, 0, 0)  # WM_QUIT -> выход из message_loop

    def unregister_all(self, ids):
        for hid in ids:
            self.user32.UnregisterHotKey(None, hid)  # для мышиных/перехватных id безвредно
        self.mouse.binds.clear()
        self.keys.binds.clear()


# ---------------------------------------------------------------- логика

def build_sequence(cfg, profile=None):
    """Шаги: открыть чат -> [доп. клавиша набора] -> нажать на чат (1) -> нажать на чат (2) -> Ctrl+V -> отправить. Пустая клавиша = шаг пропускается."""
    keys, delays = cfg["keys"], cfg["delays_ms"]
    seq = []

    def press(name, delay):
        if name:
            seq.extend([{"key": name, "after_ms": 0}, {"wait": delay}])

    press(keys["open_chat"], delays["after_open"])
    press((profile or {}).get("extra_key", ""), delays["after_open"])  # например, включить командный чат
    press(keys["chat_1"], delays["after_chat_1"])
    press(keys["chat_2"], delays["after_chat_2"])
    seq.append({"text": True})
    if keys["send"]:
        seq.extend([{"wait": delays["after_paste"]}, {"key": keys["send"], "after_ms": 0}])
    if keys["exit_chat"]:
        seq.extend([{"wait": delays["after_send"] if keys["send"] else delays["after_paste"]},
                    {"key": keys["exit_chat"], "after_ms": 0}])
    return seq


class Tool:
    """Выполняет сценарий. Профиль = набор фраз со своими хоткеями; одновременно работает только один прогон."""

    def __init__(self, cfg, backend, banks):
        self.cfg, self.os, self.banks = cfg, backend, banks
        self.hold = cfg.get("key_hold_ms", 20) / 1000
        self.method = cfg.get("input_method", "paste")
        self.window = cfg.get("only_when_window_contains", "").lower()
        self.sequences = [build_sequence(cfg, p) for p in cfg["profiles"]]
        self.interval = cfg["spam"]["interval_ms"]
        self.stop = threading.Event()   # прерывает любые ожидания
        self.busy = threading.Lock()    # одновременно только один прогон
        self.spam_thread = None
        self.spam_idx = None

    def _name(self, idx):
        return self.cfg["profiles"][idx]["name"]

    # --- примитивы
    def _sleep(self, ms):
        return not self.stop.wait(ms / 1000)  # False, если попросили остановиться

    def tap(self, vk):
        self.os.key_down(vk)
        self.stop.wait(self.hold)
        self.os.key_up(vk)

    def insert_text(self, bank):
        text = bank.next()
        if self.method == "type":
            self.os.type_text(text)
        else:
            self.os.set_clipboard(text)
            ctrl, v = MOD_VK["ctrl"], KEYS["v"]
            self.os.key_down(ctrl)
            self.tap(v)
            self.os.key_up(ctrl)
        print(f"  > {text}")

    def window_ok(self):
        return not self.window or self.window in self.os.foreground_title().lower()

    def wait_release(self, hotkey_vks):
        deadline = time.time() + 1.5
        while time.time() < deadline and any(self.os.is_down(v) for v in hotkey_vks):
            time.sleep(0.01)

    # --- сценарий
    def run_sequence(self, idx):
        bank = self.banks[idx]
        for step in self.sequences[idx]:
            if self.stop.is_set():
                return False
            if "key" in step:
                self.tap(key_vk(step["key"]))
                if not self._sleep(step.get("after_ms", 30)):
                    return False
            elif "wait" in step:
                if not self._sleep(step["wait"]):
                    return False
            elif step.get("text"):
                self.insert_text(bank)
        return True

    def once(self, idx, hotkey_vks=()):
        if not self.busy.acquire(blocking=False):
            return
        try:
            if not self.window_ok():
                print(f"[-] окно не «{self.cfg['only_when_window_contains']}», пропуск")
                return
            self.stop.clear()
            self.wait_release(hotkey_vks)
            self.run_sequence(idx)
        except Exception as e:
            print(f"[!] ошибка: {e}")
        finally:
            self.busy.release()

    def _spam_loop(self, idx, hotkey_vks):
        with self.busy:
            self.stop.clear()
            self.wait_release(hotkey_vks)
            lo, hi = self.interval
            warned = False
            while not self.stop.is_set():
                try:
                    if self.window_ok():
                        warned = False
                        self.run_sequence(idx)
                    elif not warned:
                        print("[-] фокус не на BlueStacks — спам на паузе")
                        warned = True
                except Exception as e:
                    print(f"[!] ошибка: {e}")
                    self.stop.wait(1)
                self._sleep(random.uniform(lo, hi))
        print("[spam] выключен")

    def spam_running(self):
        return bool(self.spam_thread and self.spam_thread.is_alive())

    def toggle_spam(self, idx, hotkey_vks=()):
        """Тот же хоткей — выключает; хоткей другого набора — переключает спам на его фразы."""
        if self.spam_running():
            self.stop.set()
            if self.spam_idx == idx:
                return
            self.spam_thread.join(2)
        print(f"[spam] включён: {self._name(idx)}")
        self.spam_idx = idx
        self.spam_thread = threading.Thread(target=self._spam_loop, args=(idx, hotkey_vks), daemon=True)
        self.spam_thread.start()

    def run_once_async(self, idx, hotkey_vks=()):
        if self.spam_running():
            return
        threading.Thread(target=self.once, args=(idx, hotkey_vks), daemon=True).start()


class Service:
    """Таблица хоткеев + их регистрация + обработка WM_HOTKEY. register() и loop() вызывать из одного потока."""

    def __init__(self, cfg, backend, tool, on_quit=None):
        self.backend, self.tool, self.on_quit = backend, tool, on_quit
        self.table = {}  # id -> (kind, profile_idx, text, mask, vk, vks)
        entries = [(1, cfg["quit_hotkey"], "quit", -1)]
        for i, p in enumerate(cfg["profiles"]):
            entries.append((100 + 3 * i, p.get("once", ""), "once", i))
            entries.append((101 + 3 * i, p.get("spam", ""), "spam", i))
            entries.append((102 + 3 * i, p.get("reset", ""), "reset", i))
        for hid, text, kind, idx in entries:
            if text:
                mask, vk, mods = parse_hotkey(text)
                self.table[hid] = (kind, idx, text, mask, vk, [vk] + [MOD_VK[m] for m in mods])
        self.registered = []

    def register(self):
        try:
            for hid, (kind, idx, text, mask, vk, _) in self.table.items():
                try:
                    self.backend.register(hid, mask, vk)
                except OSError as e:
                    raise OSError(f"{text}: {e}")
                self.registered.append(hid)
        except OSError:
            self.unregister()
            raise

    def handle(self, hid):
        kind, idx, _, _, _, vks = self.table[hid]
        if kind == "quit":
            self.tool.stop.set()
            if self.on_quit:
                self.on_quit()
            return False
        if kind == "reset":
            self.tool.banks[idx].reset()
            print(f"[reset] {self.tool._name(idx)}: начинаем с первой фразы")
        elif kind == "once":
            self.tool.run_once_async(idx, vks)
        else:
            self.tool.toggle_spam(idx, vks)

    def loop(self):
        self.backend.message_loop(self.handle)

    def unregister(self):
        self.backend.unregister_all(self.registered)
        self.registered = []

    def summary(self):
        lines = []
        for kind, idx, text, *_ in self.table.values():
            what = {"once": "один раз", "spam": "спам вкл/выкл", "reset": "сброс на первую фразу"}.get(kind)
            lines.append(f"{text} — выход" if kind == "quit" else f"{text} — {what}: {self.tool._name(idx)}")
        return lines


# ---------------------------------------------------------------- конфиг

DEFAULT_CFG = {
    "quit_hotkey": "F10",
    "only_when_window_contains": "BlueStacks",
    "input_method": "paste",
    "hotkey_mode": "register",  # "hook" — перехват клавиатуры: ловит кнопки мыши, «печатающие» символы
    "key_hold_ms": 20,
    "keys": {"open_chat": "enter", "chat_1": "u", "chat_2": "", "send": "enter", "exit_chat": "j"},
    "delays_ms": {"after_open": 100, "after_chat_1": 200, "after_chat_2": 150, "after_paste": 80, "after_send": 100},
    "spam": {"interval_ms": [800, 1500]},
    "profiles": [{"name": "Набор 1", "once": "F8", "spam": "F9", "reset": "", "order": "random",
                  "phrases_file": "phrases.json"}],
}


def validate_config(cfg):
    if cfg["input_method"] not in ("paste", "type"):
        raise ValueError('input_method должен быть "paste" или "type"')
    lo, hi = cfg["spam"]["interval_ms"]
    if not (0 <= lo <= hi):
        raise ValueError("интервал спама: нужно «от» <= «до», оба >= 0")
    for k in ("after_open", "after_chat_1", "after_chat_2", "after_paste", "after_send"):
        if cfg["delays_ms"][k] < 0:
            raise ValueError("задержки не могут быть отрицательными")
    if cfg["key_hold_ms"] < 0:
        raise ValueError("удержание клавиши не может быть отрицательным")
    if cfg.get("hotkey_mode", "register") not in ("register", "hook"):
        raise ValueError('hotkey_mode должен быть "register" или "hook"')
    for name, key in cfg["keys"].items():
        if key:
            check_step_key(key)
    if not cfg["quit_hotkey"]:
        raise ValueError("нужен хоткей выхода")
    if not cfg["profiles"]:
        raise ValueError("нужен хотя бы один набор фраз")
    seen = {}
    pairs = [("выход", cfg["quit_hotkey"])]
    for p in cfg["profiles"]:
        if not p.get("name") or not p.get("phrases_file"):
            raise ValueError("у набора должны быть имя и файл фраз")
        if p.get("extra_key"):
            check_step_key(p["extra_key"])
        if p.get("order", "random") not in ("random", "sequential"):
            raise ValueError(f"«{p['name']}»: порядок фраз — random или sequential")
        pairs += [(f"«{p['name']}» один раз", p.get("once", "")), (f"«{p['name']}» спам", p.get("spam", "")),
                  (f"«{p['name']}» сброс", p.get("reset", ""))]
    for label, text in pairs:
        if not text:
            continue
        mask, vk, _ = parse_hotkey(text)
        if (mask, vk) in seen:
            raise ValueError(f"хоткей {text} назначен дважды: {seen[(mask, vk)]} и {label}")
        seen[(mask, vk)] = label


def _migrate_v1(user):
    """Старый формат: hotkeys{once,spam_toggle,quit} + один phrases_file."""
    hk = user.get("hotkeys", {})
    out = {k: v for k, v in user.items() if k not in ("hotkeys", "sequence", "phrases_file")}
    out["quit_hotkey"] = hk.get("quit", "F10")
    out["profiles"] = [{"name": "Набор 1", "once": hk.get("once", "F8"), "spam": hk.get("spam_toggle", "F9"),
                        "phrases_file": user.get("phrases_file", "phrases.json")}]
    return out


def load_config(path):
    with open(path, encoding="utf-8-sig") as f:
        user = json.load(f)
    if "profiles" not in user and "hotkeys" in user:
        user = _migrate_v1(user)
    cfg = {**DEFAULT_CFG, **user}
    for k in ("keys", "delays_ms", "spam"):
        cfg[k] = {**DEFAULT_CFG[k], **user.get(k, {})}
    validate_config(cfg)
    return cfg


def main():
    if sys.platform != "win32":
        sys.exit("Toolza работает только в Windows.")
    cfg_path = os.path.join(BASE_DIR, sys.argv[1] if len(sys.argv) > 1 else "config.json")
    try:
        cfg = load_config(cfg_path) if os.path.exists(cfg_path) else DEFAULT_CFG
        banks = [PhraseBank.shared(os.path.join(BASE_DIR, p["phrases_file"]), p.get("order", "random"))
                 for p in cfg["profiles"]]
        backend = Win32(cfg.get("hotkey_mode") == "hook")
        tool = Tool(cfg, backend, banks)
        svc = Service(cfg, backend, tool)
        svc.register()
    except (OSError, ValueError, KeyError) as e:
        sys.exit(f"Ошибка: {e}")
    print("Toolza запущена:")
    for line in svc.summary():
        print("  " + line)
    try:
        svc.loop()
    finally:
        svc.unregister()


if __name__ == "__main__":
    main()
