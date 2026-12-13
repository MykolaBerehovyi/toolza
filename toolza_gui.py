#!/usr/bin/env python3
"""Окно настроек Toolza: хоткеи, задержки, фразы. Хоткеи работают, пока окно открыто (можно свернуть)."""
import json
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import toolza as core

BASE = core.BASE_DIR
CFG_PATH = os.path.join(BASE, "config.json")


# ---- конфиг <-> поля формы (чистые функции, тестируются без окна)

def cfg_to_form(cfg):
    waits = [s["wait"] for s in cfg["sequence"] if "wait" in s]
    keys = [s["key"] for s in cfg["sequence"] if "key" in s]
    lo, hi = cfg["spam"]["interval_ms"]
    return {
        "once": cfg["hotkeys"]["once"], "spam_toggle": cfg["hotkeys"]["spam_toggle"], "quit": cfg["hotkeys"]["quit"],
        "delay_open": waits[0] if waits else 200,
        "delay_send": waits[1] if len(waits) > 1 else 80,
        "send_enter": len(keys) > 2,
        "hold": cfg["key_hold_ms"], "spam_min": lo, "spam_max": hi,
        "method": cfg["input_method"], "window": cfg["only_when_window_contains"],
    }


def form_to_cfg(f, base):
    seq = [{"key": "enter"}, {"key": "u"}, {"wait": int(f["delay_open"])}, {"text": True}]
    if f["send_enter"]:
        seq += [{"wait": int(f["delay_send"])}, {"key": "enter"}]
    cfg = dict(base)
    cfg.update({
        "hotkeys": {"once": f["once"], "spam_toggle": f["spam_toggle"], "quit": f["quit"]},
        "sequence": seq, "key_hold_ms": int(f["hold"]),
        "spam": {"interval_ms": [int(f["spam_min"]), int(f["spam_max"])]},
        "input_method": f["method"], "only_when_window_contains": f["window"],
    })
    return cfg


# ---- поток хоткеев: RegisterHotKey и message loop обязаны жить в одном потоке

class HotkeyService:
    def __init__(self, cfg, log):
        self.cfg, self.log = cfg, log
        self.tool = self.thread = self.tid = None
        self.ready = threading.Event()
        self.error = None

    def start(self):
        phrases = core.PhraseBank(os.path.join(BASE, self.cfg["phrases_file"]))
        self.backend = core.Win32()
        self.tool = core.Tool(self.cfg, self.backend, phrases)
        self.hot = {n: core.parse_hotkey(self.cfg["hotkeys"][n]) for n in ("once", "spam_toggle", "quit")}
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.ready.wait(3)
        if self.error:
            raise OSError(self.error)

    def _vks(self, name):
        _, vk, mods = self.hot[name]
        return [vk] + [core.MOD_VK[m] for m in mods]

    def _run(self):
        ids = {1: "once", 2: "spam_toggle", 3: "quit"}
        try:
            for hid, name in ids.items():
                mask, vk, _ = self.hot[name]
                try:
                    self.backend.register(hid, mask, vk)
                except OSError as e:
                    self.error = f"{self.cfg['hotkeys'][name]}: {e}"
                    return
            self.tid = self.backend.thread_id()
        finally:
            self.ready.set()
        if self.error:
            self.backend.unregister_all(ids)
            return

        def on_hotkey(hid):
            name = ids[hid]
            if name == "once":
                self.tool.run_once_async(self._vks(name))
            elif name == "spam_toggle":
                self.tool.toggle_spam(self._vks(name))
            else:
                self.log("quit")
        self.backend.message_loop(on_hotkey)
        self.backend.unregister_all(ids)

    def stop(self):
        if self.tool:
            self.tool.stop.set()
        if self.thread and self.tid:
            self.backend.post_quit(self.tid)
            self.thread.join(2)
        self.tool = self.thread = self.tid = None


class QueueWriter:
    def __init__(self, q): self.q = q
    def write(self, s): self.q.put(s)
    def flush(self): pass


class App:
    def __init__(self, root):
        self.root, self.q, self.svc = root, queue.Queue(), None
        sys.stdout = QueueWriter(self.q)
        root.title("Toolza")
        root.resizable(False, False)
        cfg = core.load_config(CFG_PATH) if os.path.exists(CFG_PATH) else core.DEFAULT_CFG
        self.base = cfg
        f = cfg_to_form(cfg)
        self.vars = {}
        main = ttk.Frame(root, padding=10)
        main.grid()

        def row(r, label, key, width=8, hint=""):
            ttk.Label(main, text=label).grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(f[key])); self.vars[key] = v
            ttk.Entry(main, textvariable=v, width=width).grid(row=r, column=1, sticky="w")
            if hint:
                ttk.Label(main, text=hint, foreground="#777").grid(row=r, column=2, sticky="w", padx=6)

        row(0, "Хоткей: один раз", "once", hint="например F8 или ctrl+alt+x")
        row(1, "Хоткей: спам вкл/выкл", "spam_toggle")
        row(2, "Хоткей: выход", "quit")
        row(3, "Пауза после U, мс", "delay_open", hint="время на открытие клавиатуры в игре")
        row(4, "Пауза перед финальным Enter, мс", "delay_send")
        row(5, "Удержание клавиши, мс", "hold")
        row(6, "Спам: интервал от, мс", "spam_min")
        row(7, "Спам: интервал до, мс", "spam_max", hint="пауза между циклами выбирается случайно")
        row(8, "Окно (часть заголовка)", "window", width=20, hint="пусто = в любом окне")

        self.vars["send_enter"] = tk.BooleanVar(value=f["send_enter"])
        ttk.Checkbutton(main, text="Нажимать Enter после вставки (отправить)", variable=self.vars["send_enter"]
                        ).grid(row=9, column=0, columnspan=3, sticky="w")
        self.vars["method"] = tk.StringVar(value=f["method"])
        ttk.Label(main, text="Способ ввода").grid(row=10, column=0, sticky="w", pady=2)
        ttk.Combobox(main, textvariable=self.vars["method"], values=["paste", "type"], width=8, state="readonly"
                     ).grid(row=10, column=1, sticky="w")
        ttk.Label(main, text="paste — через буфер, type — посимвольно", foreground="#777"
                  ).grid(row=10, column=2, sticky="w", padx=6)

        ttk.Label(main, text="Фразы (по одной на строку)").grid(row=11, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.text = tk.Text(main, width=60, height=8)
        self.text.grid(row=12, column=0, columnspan=3)
        self.phr_path = os.path.join(BASE, cfg["phrases_file"])
        self.load_phrases()

        ttk.Button(main, text="Сохранить и применить", command=self.apply).grid(row=13, column=0, pady=8, sticky="w")
        self.status = ttk.Label(main, text="", foreground="#070")
        self.status.grid(row=13, column=1, columnspan=2, sticky="w")
        self.log = tk.Text(main, width=60, height=5, state="disabled", foreground="#555")
        self.log.grid(row=14, column=0, columnspan=3)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.apply(first=True)
        self.pump()

    def load_phrases(self):
        try:
            with open(self.phr_path, encoding="utf-8-sig") as fh:
                data = json.load(fh)
            data = data.get("phrases", []) if isinstance(data, dict) else data
        except (OSError, ValueError):
            data = []
        self.text.delete("1.0", "end")
        self.text.insert("1.0", "\n".join(str(p) for p in data))

    def form(self):
        out = {}
        for k, v in self.vars.items():
            out[k] = v.get()
        return out

    def apply(self, first=False):
        try:
            form = self.form()
            for k in ("delay_open", "delay_send", "hold", "spam_min", "spam_max"):
                if int(form[k]) < 0:
                    raise ValueError(f"{k} должно быть >= 0")
            cfg = form_to_cfg(form, self.base)
            phrases = [p.strip() for p in self.text.get("1.0", "end").splitlines() if p.strip()]
            if not phrases:
                raise ValueError("добавь хотя бы одну фразу")
            lo, hi = cfg["spam"]["interval_ms"]
            if lo > hi:
                raise ValueError("интервал спама: «от» больше «до»")
            for n in ("once", "spam_toggle", "quit"):
                core.parse_hotkey(cfg["hotkeys"][n])
            if self.svc:
                self.svc.stop()
            with open(self.phr_path, "w", encoding="utf-8") as fh:
                json.dump(phrases, fh, ensure_ascii=False, indent=2)
            with open(CFG_PATH, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
            self.base = cfg
            self.svc = HotkeyService(cfg, lambda m: self.q.put("\0quit"))
            self.svc.start()
        except (ValueError, OSError) as e:
            self.svc = None
            self.status.config(text="Ошибка", foreground="#b00")
            if not first:
                messagebox.showerror("Toolza", str(e))
            else:
                self.q.put(f"[!] {e}\n")
            return
        h = cfg["hotkeys"]
        self.status.config(text=f"Работает: {h['once']} — раз, {h['spam_toggle']} — спам, {h['quit']} — выход",
                           foreground="#070")

    def pump(self):  # раз в 300 мс забираем сообщения; нагрузка ничтожна
        try:
            while True:
                s = self.q.get_nowait()
                if s == "\0quit":
                    return self.close()
                self.log.config(state="normal")
                self.log.insert("end", s)
                self.log.see("end")
                self.log.config(state="disabled")
        except queue.Empty:
            pass
        self.root.after(300, self.pump)

    def close(self):
        if self.svc:
            self.svc.stop()
        self.root.destroy()


def main():
    if sys.platform != "win32":
        sys.exit("Toolza работает только в Windows.")
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
