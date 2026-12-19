#!/usr/bin/env python3
"""Toolza Builder — конструктор биндов. Любое число биндов; у каждого — свой хоткей и своя цепочка шагов
(клавиша / пауза / вставить фразу). Отдельная программа со своим конфигом (builder_config.json):
основную Toolza (toolza.py, toolza_gui.py) не меняет — только использует её низкоуровневые части."""
import copy
import json
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import toolza as core
import toolza_gui as gui

BASE = core.BASE_DIR
CFG_PATH = os.path.join(BASE, "builder_config.json")

STEP_LABELS = {"key": "Клавиша", "wait": "Пауза, мс", "text": "Вставить фразу (Ctrl+V)"}
ORDER_LABELS = {"random": "Случайно", "sequential": "По порядку (по кругу)"}
ORDER_KEYS = {v: k for k, v in ORDER_LABELS.items()}
MODE_LABELS = {"once": "Один раз", "spam": "Спам (вкл/выкл)"}
MODE_KEYS = {v: k for k, v in MODE_LABELS.items()}

EXAMPLE_BIND = {
    "name": "Пример", "hotkey": "F8", "mode": "once", "interval_ms": [800, 1500],
    "order": "random", "reset": "", "phrases_file": "builder_phrases.json",
    "steps": [
        {"type": "key", "key": "enter"}, {"type": "wait", "ms": 100},
        {"type": "key", "key": "u"}, {"type": "wait", "ms": 200},
        {"type": "text"}, {"type": "wait", "ms": 80},
        {"type": "key", "key": "enter"}, {"type": "wait", "ms": 100},
        {"type": "key", "key": "j"},
    ],
}
DEFAULT_CFG = {
    "quit_hotkey": "F10",
    "only_when_window_contains": "BlueStacks",
    "key_hold_ms": 20,
    "binds": [EXAMPLE_BIND],
}


# ---- модель -> выполнение

def build_steps(bind):
    out = []
    for s in bind["steps"]:
        if s["type"] == "key":
            out.append({"key": s["key"], "after_ms": 0})
        elif s["type"] == "wait":
            out.append({"wait": int(s["ms"])})
        else:
            out.append({"text": True})
    return out


def has_text(bind):
    return any(s["type"] == "text" for s in bind["steps"])


def validate_config(cfg):
    if not cfg["quit_hotkey"]:
        raise ValueError("нужен хоткей выхода")
    if cfg["key_hold_ms"] < 0:
        raise ValueError("удержание клавиши не может быть отрицательным")
    seen = {}
    pairs = [("выход", cfg["quit_hotkey"])]
    for b in cfg["binds"]:
        n = f"«{b['name']}»"
        if not b.get("name"):
            raise ValueError("у каждого бинда должно быть название")
        if b["mode"] not in MODE_LABELS:
            raise ValueError(f"{n}: режим — once или spam")
        if b["order"] not in ORDER_LABELS:
            raise ValueError(f"{n}: порядок фраз — random или sequential")
        lo, hi = b["interval_ms"]
        if not (0 <= lo <= hi):
            raise ValueError(f"{n}: интервал спама — «от» не больше «до», оба >= 0")
        if not b["steps"]:
            raise ValueError(f"{n}: добавь хотя бы один шаг")
        for s in b["steps"]:
            if s["type"] == "key":
                if not s.get("key"):
                    raise ValueError(f"{n}: у шага «Клавиша» не выбрана клавиша")
                core.key_vk(s["key"])
            elif s["type"] == "wait":
                if int(s["ms"]) < 0:
                    raise ValueError(f"{n}: пауза не может быть отрицательной")
            elif s["type"] != "text":
                raise ValueError(f"{n}: неизвестный шаг {s['type']!r}")
        pairs += [(f"{n} хоткей", b["hotkey"]), (f"{n} «сначала»", b.get("reset", ""))]
    for label, text in pairs:
        if text:
            mask, vk, _ = core.parse_hotkey(text)
            if (mask, vk) in seen:
                raise ValueError(f"хоткей {text} назначен дважды: {seen[(mask, vk)]} и {label}")
            seen[(mask, vk)] = label


def load_config(path):
    with open(path, encoding="utf-8-sig") as f:
        user = json.load(f)
    cfg = {**DEFAULT_CFG, **user}
    cfg["binds"] = [{**{k: v for k, v in EXAMPLE_BIND.items() if k != "steps"}, **b} for b in cfg["binds"]]
    validate_config(cfg)
    return cfg


class NullBank:
    """Заглушка для бинда без шага «фраза»."""
    def reset(self): pass
    def next(self): return ""


class BuilderTool(core.Tool):
    """Движок основной Toolza (Tool) с цепочками шагов и интервалом спама отдельно для каждого бинда."""

    def __init__(self, cfg, adapter, backend, banks):
        self.cfg, self.os, self.banks = adapter, backend, banks
        self.hold = cfg["key_hold_ms"] / 1000
        self.method = "paste"
        self.window = cfg["only_when_window_contains"].lower()
        self.sequences = [build_steps(b) for b in cfg["binds"]]
        self.intervals = [b["interval_ms"] for b in cfg["binds"]]
        self.interval = self.intervals[0] if self.intervals else [800, 1500]
        self.stop, self.busy = threading.Event(), threading.Lock()
        self.spam_thread = self.spam_idx = None

    def toggle_spam(self, idx, hotkey_vks=()):
        self.interval = self.intervals[idx]  # читается потоком спама один раз при старте
        super().toggle_spam(idx, hotkey_vks)


def make_runtime(cfg, backend, base=None):
    """-> (tool, service). Хоткеи бинда: режим once -> 'once', spam -> 'spam' (так их понимает core.Service)."""
    base = base or BASE
    adapter = {
        "quit_hotkey": cfg["quit_hotkey"],
        "only_when_window_contains": cfg["only_when_window_contains"],
        "profiles": [{"name": b["name"], "once": b["hotkey"] if b["mode"] == "once" else "",
                      "spam": b["hotkey"] if b["mode"] == "spam" else "", "reset": b.get("reset", "")}
                     for b in cfg["binds"]],
    }
    banks = [core.PhraseBank.shared(os.path.join(base, b["phrases_file"]), b["order"]) if has_text(b) else NullBank()
             for b in cfg["binds"]]
    tool = BuilderTool(cfg, adapter, backend, banks)
    return tool, adapter


class BuilderService:
    def __init__(self, cfg, q):
        self.cfg, self.q = cfg, q
        self.thread = self.tid = self.tool = None
        self.ready = threading.Event()
        self.error = None

    def start(self):
        self.backend = core.Win32()
        self.tool, adapter = make_runtime(self.cfg, self.backend)
        self.svc = core.Service(adapter, self.backend, self.tool, on_quit=lambda: self.q.put("\0quit"))
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.ready.wait(3)
        if self.error:
            raise OSError(self.error)

    def _run(self):
        try:
            self.svc.register()
            self.tid = self.backend.thread_id()
        except OSError as e:
            self.error = f"хоткей {e}"
            return
        finally:
            self.ready.set()
        self.svc.loop()
        self.svc.unregister()

    def stop(self):
        if self.tool:
            self.tool.stop.set()
        if self.thread and self.tid:
            self.backend.post_quit(self.tid)
            self.thread.join(2)
        self.tool = self.thread = self.tid = None


# ---- окно

def new_file(existing):
    n = 2
    while f"builder_phrases_{n}.json" in existing:
        n += 1
    return f"builder_phrases_{n}.json"


class App:
    def __init__(self, root):
        self.root, self.q, self.svc, self.depth = root, queue.Queue(), None, 0
        sys.stdout = gui.QueueWriter(self.q)
        root.title("Toolza Builder")
        try:
            cfg = load_config(CFG_PATH) if os.path.exists(CFG_PATH) else load_config_default()
        except (OSError, ValueError) as e:
            messagebox.showwarning("Toolza Builder", f"builder_config.json не прочитан ({e}). Взят пример.")
            cfg = load_config_default()
        self.base = cfg
        self.binds = []
        for b in cfg["binds"]:
            m = copy.deepcopy(b)
            m["text"] = "\n".join(gui.read_phrases(os.path.join(BASE, b["phrases_file"])))
            m["imin"], m["imax"] = str(b["interval_ms"][0]), str(b["interval_ms"][1])
            self.binds.append(m)
        self.cur = None
        self.step_widgets = []

        outer = ttk.Frame(root, padding=10)
        outer.grid(sticky="nsew")
        self._build_left(outer)
        self._build_right(outer)
        bottom = ttk.Frame(outer)
        bottom.grid(row=1, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Button(bottom, text="Сохранить и применить", command=self.apply).pack(side="left")
        self.status = ttk.Label(bottom, text="", foreground="#070")
        self.status.pack(side="left", padx=8)
        ttk.Label(bottom, text="Клавиша выхода:").pack(side="left", padx=(30, 4))
        self.k_quit = gui.KeyCapture(bottom, self, "hotkey", cfg["quit_hotkey"])
        self.k_quit.pack(side="left")
        ttk.Label(bottom, text="Окно (часть заголовка):").pack(side="left", padx=(20, 4))
        self.window_var = tk.StringVar(value=cfg["only_when_window_contains"])
        ttk.Entry(bottom, textvariable=self.window_var, width=14).pack(side="left")
        ttk.Label(bottom, text="Удержание, мс:").pack(side="left", padx=(20, 4))
        self.hold_var = tk.StringVar(value=str(cfg["key_hold_ms"]))
        ttk.Entry(bottom, textvariable=self.hold_var, width=5).pack(side="left")
        self.log = tk.Text(outer, width=110, height=4, state="disabled", foreground="#555")
        self.log.grid(row=2, column=0, columnspan=2)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_list()
        self.select(0 if self.binds else None)
        self.start_service(self.base, first=True)
        self.pump()

    # --- левая колонка: список биндов
    def _build_left(self, outer):
        left = ttk.Frame(outer)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        ttk.Label(left, text="Бинды").pack(anchor="w")
        self.listbox = tk.Listbox(left, width=28, height=20, exportselection=False)
        self.listbox.pack()
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self.on_select())
        for text, cmd in (("+ Добавить", self.add_bind), ("Дублировать", self.dup_bind), ("Удалить", self.del_bind)):
            ttk.Button(left, text=text, command=cmd).pack(fill="x", pady=1)

    # --- правая колонка: настройки выбранного бинда
    def _build_right(self, outer):
        right = ttk.Frame(outer)
        right.grid(row=0, column=1, sticky="n")
        top = ttk.Frame(right)
        top.pack(fill="x")
        ttk.Label(top, text="Название").grid(row=0, column=0, sticky="w", pady=2)
        self.name_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.name_var, width=26).grid(row=0, column=1, sticky="w")
        ttk.Label(top, text="Клавиша бинда").grid(row=1, column=0, sticky="w", pady=2)
        self.k_hot = gui.KeyCapture(top, self, "hotkey")
        self.k_hot.grid(row=1, column=1, sticky="w")
        ttk.Label(top, text="Режим").grid(row=0, column=2, sticky="w", padx=(20, 4))
        self.mode_var = tk.StringVar()
        cb = ttk.Combobox(top, textvariable=self.mode_var, values=list(MODE_LABELS.values()), width=16, state="readonly")
        cb.grid(row=0, column=3, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda _e: self.on_mode())
        ttk.Label(top, text="Спам: пауза от/до, мс").grid(row=1, column=2, sticky="w", padx=(20, 4))
        sp = ttk.Frame(top)
        sp.grid(row=1, column=3, sticky="w")
        self.imin, self.imax = tk.StringVar(), tk.StringVar()
        self.e_imin = ttk.Entry(sp, textvariable=self.imin, width=6)
        self.e_imax = ttk.Entry(sp, textvariable=self.imax, width=6)
        self.e_imin.pack(side="left")
        ttk.Label(sp, text=" — ").pack(side="left")
        self.e_imax.pack(side="left")

        ttk.Label(right, text="Шаги (выполняются сверху вниз):").pack(anchor="w", pady=(10, 2))
        box = ttk.Frame(right, relief="sunken", borderwidth=1)
        box.pack(fill="x")
        self.canvas = tk.Canvas(box, height=230, width=640, highlightthickness=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.inner = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

        add = ttk.Frame(right)
        add.pack(anchor="w", pady=4)
        for t, label in (("key", "+ Клавиша"), ("wait", "+ Пауза"), ("text", "+ Вставить фразу")):
            ttk.Button(add, text=label, command=lambda t=t: self.add_step(t)).pack(side="left", padx=(0, 4))

        ph = ttk.Frame(right)
        ph.pack(fill="x", pady=(8, 0))
        ttk.Label(ph, text="Фразы этого бинда (по одной на строку) — нужны для шага «Вставить фразу»").grid(
            row=0, column=0, columnspan=4, sticky="w")
        self.text = tk.Text(ph, width=78, height=6)
        self.text.grid(row=1, column=0, columnspan=4)
        ttk.Label(ph, text="Порядок").grid(row=2, column=0, sticky="w", pady=4)
        self.order_var = tk.StringVar()
        ttk.Combobox(ph, textvariable=self.order_var, values=list(ORDER_LABELS.values()), width=22,
                     state="readonly").grid(row=2, column=1, sticky="w")
        ttk.Label(ph, text="Клавиша «сначала»").grid(row=2, column=2, sticky="e", padx=(20, 4))
        self.k_reset = gui.KeyCapture(ph, self, "hotkey")
        self.k_reset.grid(row=2, column=3, sticky="w")

    def _wheel(self, e):
        self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    # --- шаги
    def render_steps(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self.step_widgets = []
        steps = self.binds[self.cur]["steps"] if self.cur is not None else []
        for i, st in enumerate(steps):
            ttk.Label(self.inner, text=f"{i + 1}.", width=3).grid(row=i, column=0, pady=2)
            ttk.Label(self.inner, text=STEP_LABELS[st["type"]], width=24).grid(row=i, column=1, sticky="w")
            if st["type"] == "key":
                w = gui.KeyCapture(self.inner, self, "key", st.get("key", ""))
                w.grid(row=i, column=2, sticky="w")
            elif st["type"] == "wait":
                w = tk.StringVar(value=str(st.get("ms", 100)))
                ttk.Entry(self.inner, textvariable=w, width=8).grid(row=i, column=2, sticky="w")
            else:
                w = None
                ttk.Label(self.inner, text="случайная/следующая фраза", foreground="#777").grid(row=i, column=2, sticky="w")
            self.step_widgets.append(w)
            ttk.Button(self.inner, text="▲", width=2, command=lambda i=i: self.move_step(i, -1)).grid(row=i, column=3, padx=(10, 0))
            ttk.Button(self.inner, text="▼", width=2, command=lambda i=i: self.move_step(i, 1)).grid(row=i, column=4)
            ttk.Button(self.inner, text="✕", width=2, command=lambda i=i: self.del_step(i)).grid(row=i, column=5, padx=(4, 0))

    def sync_steps(self):
        if self.cur is None:
            return
        for st, w in zip(self.binds[self.cur]["steps"], self.step_widgets):
            if st["type"] == "key":
                st["key"] = w.get()
            elif st["type"] == "wait":
                st["ms"] = w.get()

    def add_step(self, kind):
        if self.cur is None:
            return
        self.sync_steps()
        self.binds[self.cur]["steps"].append({"type": kind, **({"key": ""} if kind == "key" else {"ms": 100} if kind == "wait" else {})})
        self.render_steps()
        self.root.after(50, lambda: self.canvas.yview_moveto(1.0))

    def del_step(self, i):
        self.sync_steps()
        del self.binds[self.cur]["steps"][i]
        self.render_steps()

    def move_step(self, i, d):
        self.sync_steps()
        steps = self.binds[self.cur]["steps"]
        j = i + d
        if 0 <= j < len(steps):
            steps[i], steps[j] = steps[j], steps[i]
        self.render_steps()

    # --- бинды
    def refresh_list(self):
        self.listbox.delete(0, "end")
        for b in self.binds:
            self.listbox.insert("end", f"{b['name']}  [{b['hotkey'] or 'без клавиши'} · {'спам' if b['mode'] == 'spam' else 'раз'}]")
        if self.cur is not None:
            self.listbox.selection_set(self.cur)

    def _store(self):
        if self.cur is None:
            return
        b = self.binds[self.cur]
        self.sync_steps()
        b["name"] = self.name_var.get().strip() or b["name"]
        b["hotkey"], b["reset"] = self.k_hot.get(), self.k_reset.get()
        b["mode"] = MODE_KEYS.get(self.mode_var.get(), "once")
        b["order"] = ORDER_KEYS.get(self.order_var.get(), "random")
        b["imin"], b["imax"] = self.imin.get(), self.imax.get()
        b["text"] = self.text.get("1.0", "end").strip("\n")

    def select(self, i):
        self._store()
        self.cur = i
        if i is None:
            return
        b = self.binds[i]
        self.name_var.set(b["name"])
        self.k_hot.set(b["hotkey"])
        self.k_reset.set(b.get("reset", ""))
        self.mode_var.set(MODE_LABELS[b["mode"]])
        self.order_var.set(ORDER_LABELS[b["order"]])
        self.imin.set(b["imin"])
        self.imax.set(b["imax"])
        self.text.delete("1.0", "end")
        self.text.insert("1.0", b["text"])
        self.on_mode()
        self.render_steps()
        self.refresh_list()

    def on_mode(self):
        state = "normal" if MODE_KEYS.get(self.mode_var.get()) == "spam" else "disabled"
        self.e_imin.config(state=state)
        self.e_imax.config(state=state)

    def on_select(self):
        sel = self.listbox.curselection()
        if sel and sel[0] != self.cur:
            self.select(sel[0])

    def _blank(self, **over):
        files = {b["phrases_file"] for b in self.binds}
        b = {"name": f"Бинд {len(self.binds) + 1}", "hotkey": "", "mode": "once", "interval_ms": [800, 1500],
             "imin": "800", "imax": "1500", "order": "random", "reset": "", "steps": [], "text": "",
             "phrases_file": new_file(files)}
        b.update(over)
        return b

    def add_bind(self):
        self._store()
        self.binds.append(self._blank())
        self.select(len(self.binds) - 1)

    def dup_bind(self):
        if self.cur is None:
            return
        self._store()
        src = copy.deepcopy(self.binds[self.cur])
        src.update(name=src["name"] + " (копия)", hotkey="", reset="",
                   phrases_file=new_file({b["phrases_file"] for b in self.binds}))
        self.binds.append(src)
        self.select(len(self.binds) - 1)

    def del_bind(self):
        if self.cur is None:
            return
        if not messagebox.askyesno("Toolza Builder", f"Удалить бинд «{self.binds[self.cur]['name']}»?"):
            return
        del self.binds[self.cur]
        self.cur = None
        self.select(0 if self.binds else None)
        self.refresh_list()
        if not self.binds:
            self.name_var.set(""); self.text.delete("1.0", "end"); self.render_steps()

    # --- хоткеи
    def suspend(self):
        self.depth += 1
        if self.svc:
            self.svc.stop()
            self.svc = None
            self.status.config(text="Назначение клавиши… хоткеи на паузе", foreground="#a60")

    def resume(self):
        self.depth = max(0, self.depth - 1)
        if self.depth == 0 and self.svc is None:
            self.start_service(self.base)

    def start_service(self, cfg, first=False):
        try:
            self.svc = BuilderService(cfg, self.q)
            self.svc.start()
        except (OSError, ValueError) as e:
            self.svc = None
            self.status.config(text="Ошибка", foreground="#b00")
            self.q.put(f"[!] {e}\n")
            if not first:
                messagebox.showerror("Toolza Builder", str(e))
            return False
        self.status.config(text=f"Работает: биндов {len(cfg['binds'])}", foreground="#070")
        return True

    # --- применить
    def collect(self):
        self._store()
        try:
            hold = int(self.hold_var.get())
            binds, phrases = [], {}
            for m in self.binds:
                steps = []
                for s in m["steps"]:
                    steps.append({"type": "wait", "ms": int(s["ms"])} if s["type"] == "wait" else dict(s))
                b = {"name": m["name"], "hotkey": m["hotkey"], "mode": m["mode"],
                     "interval_ms": [int(m["imin"]), int(m["imax"])], "order": m["order"],
                     "reset": m.get("reset", ""), "phrases_file": m["phrases_file"], "steps": steps}
                binds.append(b)
                lines = [x.strip() for x in m["text"].splitlines() if x.strip()]
                if has_text(b) and not lines:
                    raise ValueError(f"«{m['name']}»: есть шаг «Вставить фразу», но нет ни одной фразы")
                if lines:
                    phrases[m["phrases_file"]] = lines
        except ValueError as e:
            if "invalid literal" in str(e):
                raise ValueError("паузы, интервалы и удержание — целые числа в миллисекундах")
            raise
        cfg = {"quit_hotkey": self.k_quit.get(), "only_when_window_contains": self.window_var.get().strip(),
               "key_hold_ms": hold, "binds": binds}
        validate_config(cfg)
        return cfg, phrases

    def apply(self):
        try:
            cfg, phrases = self.collect()
        except (ValueError, OSError) as e:
            self.status.config(text="Ошибка", foreground="#b00")
            messagebox.showerror("Toolza Builder", str(e))
            return
        try:
            for fname, lines in phrases.items():
                with open(os.path.join(BASE, fname), "w", encoding="utf-8") as fh:
                    json.dump(lines, fh, ensure_ascii=False, indent=2)
            with open(CFG_PATH, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
        except OSError as e:
            messagebox.showerror("Toolza Builder", f"не удалось сохранить файлы: {e}")
            return
        self.base = cfg
        self.refresh_list()
        if self.svc:
            self.svc.stop()
            self.svc = None
        if self.depth == 0:
            self.start_service(cfg)

    def pump(self):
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


def load_config_default():
    cfg = copy.deepcopy(DEFAULT_CFG)
    validate_config(cfg)
    return cfg


def main():
    if sys.platform != "win32":
        sys.exit("Toolza Builder работает только в Windows.")
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
