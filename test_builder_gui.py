import sys, json, os, shutil, tempfile, queue, types
import toolza as core
import toolza_gui as gui
import toolza_builder as b

d = tempfile.mkdtemp()
for f in ("builder_config.json", "builder_phrases.json"):
    shutil.copy(f, d)
b.BASE = d; b.CFG_PATH = os.path.join(d, "builder_config.json"); core.BASE_DIR = d


class FakeWin:
    def __init__(self): self.q = queue.Queue(); self.reg = []
    def register(self, hid, mask, vk):
        if vk == 0x7B: raise OSError("занят")
        self.reg.append(hid)
    def thread_id(self): return 1
    def post_quit(self, tid): self.q.put("quit")
    def message_loop(self, cb):
        while self.q.get() != "quit": pass
    def unregister_all(self, ids): self.reg.clear()


core.Win32 = FakeWin
out = lambda *a: print(*a, file=sys.__stdout__)
import tkinter as tk
import tkinter.messagebox as mb
mb.showerror = lambda *a: (_ for _ in ()).throw(AssertionError(a))
mb.showwarning = mb.showerror
root = tk.Tk()
app = b.App(root)
root.update()
assert app.svc and app.svc.thread.is_alive()
assert len(app.binds) == 1 and len(app.step_widgets) == 9

key = lambda k: types.SimpleNamespace(keycode=0, keysym=k, state=0)

# новый бинд из нуля: 4 клавиши и две паузы, в произвольном количестве
app.add_bind()
assert app.cur == 1 and app.binds[1]["steps"] == []
app.name_var.set("Командный")
cap = app.k_hot; cap.begin(); cap._key(key("F6"))
assert cap.get() == "f6" and app.depth == 0
app.mode_var.set("Спам (вкл/выкл)"); app.on_mode()
assert str(app.e_imin.cget("state")) == "normal"
app.imin.set("500"); app.imax.set("900")
for kind in ("key", "key", "wait", "key", "text", "key"):
    app.add_step(kind)
root.update()
w = app.step_widgets
w[0].begin(); w[0]._key(key("Return"))
w[1].begin(); w[1]._key(key("o"))
w[2].set("250")
w[3].begin(); w[3]._key(key("u"))
w[5].begin(); w[5]._key(key("j"))
app.text.insert("1.0", "раз\nдва\nтри")
app.order_var.set("По порядку (по кругу)")

# перестановка и удаление шагов
app.move_step(3, -1)                       # u поднялся выше паузы: enter o u 250 text j
app.add_step("wait"); app.del_step(len(app.binds[1]["steps"]) - 1)
assert [s["type"] for s in app.binds[1]["steps"]] == ["key", "key", "key", "wait", "text", "key"], app.binds[1]["steps"]
assert [s.get("key") for s in app.binds[1]["steps"] if s["type"] == "key"] == ["enter", "o", "u", "j"]

# дубль
app.dup_bind()
assert app.binds[2]["name"] == "Командный (копия)" and app.binds[2]["hotkey"] == "" and len(app.binds[2]["steps"]) == 6
assert app.binds[2]["phrases_file"] != app.binds[1]["phrases_file"]
app.select(1)

app.apply()
saved = json.load(open(b.CFG_PATH, encoding="utf-8"))
sb = saved["binds"][1]
assert sb["mode"] == "spam" and sb["interval_ms"] == [500, 900] and sb["order"] == "sequential" and sb["hotkey"] == "f6"
assert [s.get("key") for s in sb["steps"] if s["type"] == "key"] == ["enter", "o", "u", "j"]
assert {"type": "wait", "ms": 250} in sb["steps"]
assert json.load(open(os.path.join(d, sb["phrases_file"]), encoding="utf-8")) == ["раз", "два", "три"]
b.load_config(b.CFG_PATH)
assert app.svc and app.svc.thread.is_alive()

# ошибки
errs = []
mb.showerror = lambda *a: errs.append(a[1])
app.select(2); app.k_hot.set("f6"); app.apply()
assert "дважды" in errs[-1], errs
app.k_hot.set("f5"); app.apply()
app.select(1); app.step_widgets[3].set("abc"); app.apply()
assert "целые числа" in errs[-1], errs[-1]
app.step_widgets[3].set("250")
app.add_step("key"); app.apply()
assert "не выбрана клавиша" in errs[-1], errs[-1]
app.del_step(len(app.binds[1]["steps"]) - 1)
app.text.delete("1.0", "end"); app.apply()
assert "нет ни одной фразы" in errs[-1], errs[-1]
app.text.insert("1.0", "x")

# удаление
b.messagebox.askyesno = lambda *a: True
app.select(2); app.del_bind()
assert len(app.binds) == 2
app.select(1); app.del_bind(); app.select(0); app.del_bind()
assert app.binds == [] and app.cur is None
app.close()
out("BUILDER GUI OK")
