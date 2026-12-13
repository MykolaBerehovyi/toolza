import sys, json, os, shutil, tempfile, threading, queue
import toolza as core
import toolza_gui as g

d = tempfile.mkdtemp()
for f in ("config.json", "phrases.json"):
    shutil.copy(f, d)
g.BASE = d; g.CFG_PATH = os.path.join(d, "config.json")


class FakeWin:
    def __init__(self): self.q = queue.Queue(); self.reg = []
    def register(self, hid, mask, vk): self.reg.append(hid)
    def thread_id(self): return 1
    def post_quit(self, tid): self.q.put("quit")
    def message_loop(self, cb):
        while self.q.get() != "quit": pass
    def unregister_all(self, ids): self.reg.clear()


core.Win32 = FakeWin
core.BASE_DIR = d

# чистые функции
cfg = core.load_config(g.CFG_PATH)
f = g.cfg_to_form(cfg)
assert f["delay_open"] == 200 and f["send_enter"] and f["spam_min"] == 800, f
f["delay_open"] = "350"; f["send_enter"] = False
c2 = g.form_to_cfg(f, cfg)
assert c2["sequence"] == [{"key": "enter"}, {"key": "u"}, {"wait": 350}, {"text": True}], c2["sequence"]
json.dump(c2, open(os.path.join(d, "x.json"), "w")); core.load_config(os.path.join(d, "x.json"))

# окно
import tkinter as tk
root = tk.Tk()
app = g.App(root)
root.update()
assert app.svc and app.svc.thread.is_alive(), "service not started"
app.vars["delay_open"].set("450")
app.text.delete("1.0", "end"); app.text.insert("1.0", "один\nдва\n\nтри")
app.apply()
saved = json.load(open(g.CFG_PATH))
assert saved["sequence"][2] == {"wait": 450}, saved["sequence"]
assert json.load(open(os.path.join(d, "phrases.json"), encoding="utf-8")) == ["один", "два", "три"]
assert app.svc.thread.is_alive()
app.vars["spam_min"].set("5000")  # min > max -> ошибка, сервис не перезапускается
g.messagebox.showerror = lambda *a: print("error dialog:", a[1], file=sys.__stdout__)
app.apply()
assert app.svc is None
app.close()
print("GUI OK", file=sys.__stdout__)
