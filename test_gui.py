import sys, json, os, shutil, tempfile, queue, types
import toolza as core
import toolza_gui as g

d = tempfile.mkdtemp()
for f in ("config.json", "phrases.json", "phrases_2.json"):
    shutil.copy(f, d)
g.BASE = d; g.CFG_PATH = os.path.join(d, "config.json"); core.BASE_DIR = d


class FakeWin:
    def __init__(self, hook_mode=False): self.q = queue.Queue(); self.reg = []; self.hook_mode = hook_mode
    def register(self, hid, mask, vk):
        if vk == 0x7B: raise OSError("занят")  # F12 «занят»
        self.reg.append(hid)
    def thread_id(self): return 1
    def post_quit(self, tid): self.q.put("quit")
    def message_loop(self, cb):
        while self.q.get() != "quit": pass
    def unregister_all(self, ids): self.reg.clear()


core.Win32 = FakeWin
out = lambda *a: print(*a, file=sys.__stdout__)

# --- распознавание клавиш (нажатием, не вводом имени)
assert g.capture_name(0, "Return", 0, "key", "linux") == "enter"
assert g.capture_name(0, "F8", 0, "hotkey", "linux") == "f8"
assert g.capture_name(0, "x", 0x4 | 0x1, "hotkey", "linux") == "ctrl+shift+x"
assert g.capture_name(0, "Shift_L", 0, "hotkey", "linux") is None       # модификатор сам по себе в хоткее — ждём дальше
assert g.capture_name(0, "Shift_L", 0, "key", "linux") == "shift"
assert g.capture_name(0, "KP_5", 0, "key", "linux") == "num5"
assert g.capture_name(13, "", 0, "key", "win32") == "enter"             # Windows: VK-код, раскладка не важна
assert g.capture_name(0x55, "г", 0, "key", "win32") == "u"
assert g.capture_name(0x77, "F8", 0x20000, "hotkey", "win32") == "alt+f8"
assert g.capture_name(0, "weirdkey", 0, "key", "linux") is None
assert g.capture_name(0xE7, "??", 0, "key", "win32", char="=") == "="      # мышь «печатает» символ юникодом
assert g.capture_name(0xE7, "??", 0, "hotkey", "win32", char="=") == "="
assert g.capture_name(0xE7, "??", 0, "key", "win32", char="") is None

import tkinter as tk
root = tk.Tk()
app = g.App(root)
root.update()
assert app.svc and app.svc.thread.is_alive()
assert [p["name"] for p in app.profiles] == ["Набор 1", "Набор 2"]
assert app.k_once.get() == "f8" or app.k_once.get().lower() == "f8"

# захват клавиши кнопкой: клик -> хоткеи на паузе -> нажатие -> записано, хоткеи вернулись
cap = app.keys["chat_2"]
cap.begin(); root.update()
assert cap.capturing and app.svc is None and app.depth == 1
ev = types.SimpleNamespace(keycode=0, keysym="i", state=0)
assert cap._key(ev) == "break"
assert cap.get() == "i" and not cap.capturing and app.depth == 0 and app.svc is not None

# режим перехвата сохраняется в конфиг и передаётся бэкенду
app.hook_var.set(True); app.apply()
assert json.load(open(g.CFG_PATH, encoding="utf-8"))["hotkey_mode"] == "hook" and app.svc.backend.hook_mode is True
app.hook_var.set(False); app.apply()
assert app.svc.backend.hook_mode is False

# две подряд идущие привязки: переход фокуса не должен вернуть хоткеи посреди захвата
a, b = app.keys["chat_1"], app.keys["send"]
a.begin(); b.begin(); a._lost_focus(None)
assert app.svc is None and app.depth == 1
b._key(types.SimpleNamespace(keycode=0, keysym="Return", state=0))
assert b.get() == "enter" and app.depth == 0 and app.svc is not None

# наборы: переключение сохраняет правки, у каждого свои фразы
app.select(1)
assert app.text.get("1.0", "end").strip().splitlines()[0] == "Спасибо всем, было круто!"
app.text.insert("end", "\nновая фраза")
app.add_profile()
assert len(app.profiles) == 3 and app.profiles[2]["phrases_file"] == "phrases_3.json"
app.name_var.set("Третий")
app.order_var.set("По порядку (по кругу)"); app.k_reset.set("f3"); app.k_extra.set("o")
app.text.insert("1.0", "третья фраза")
app.k_once.set("f5"); app.k_spam.set("f4")
app.apply()
saved = json.load(open(g.CFG_PATH, encoding="utf-8"))
assert [p["name"] for p in saved["profiles"]] == ["Набор 1", "Набор 2", "Третий"], saved["profiles"]
assert saved["profiles"][2]["once"] == "f5"
assert saved["profiles"][2]["order"] == "sequential" and saved["profiles"][2]["reset"] == "f3"
assert saved["profiles"][0]["order"] == "random"
assert saved["profiles"][2]["extra_key"] == "o" and saved["profiles"][0]["extra_key"] == ""
assert saved["keys"]["chat_2"] == "i" and saved["keys"]["send"] == "enter" and saved["keys"]["exit_chat"] == "j"
assert saved["delays_ms"]["after_send"] == 100
assert "новая фраза" in json.load(open(os.path.join(d, "phrases_2.json"), encoding="utf-8"))
assert json.load(open(os.path.join(d, "phrases_3.json"), encoding="utf-8")) == ["третья фраза"]
assert app.svc and app.svc.thread.is_alive()
core.load_config(g.CFG_PATH)  # сохранённое читается обратно

# ошибки: дубль хоткея, пустой набор, мусор в паузе — сервис не ломается, сообщение показано
errs = []
g.messagebox.showerror = lambda *a: errs.append(a[1])
app.k_spam.set("f8"); app.apply()
assert errs and "дважды" in errs[-1], errs
app.k_spam.set("f4"); app.text.delete("1.0", "end"); app.apply()
assert "нет ни одной фразы" in errs[-1], errs
app.text.insert("1.0", "x"); app.delays["after_open"].set("abc"); app.apply()
assert "целые числа" in errs[-1], errs
app.delays["after_open"].set("100")

# удаление набора
g.messagebox.askyesno = lambda *a: True
app.select(2); app.del_profile()
assert len(app.profiles) == 2

# занятый хоткей при старте — понятная ошибка, окно живо
g.messagebox.showerror = lambda *a: errs.append(a[1])
app.k_quit.set("f12"); app.apply()
assert "f12" in errs[-1].lower() and app.svc is None, errs[-1]
app.close()
out("GUI OK")
