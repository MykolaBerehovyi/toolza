#!/usr/bin/env python3
"""Окно настроек Toolza: наборы фраз (у каждого свои хоткеи), последовательность клавиш, задержки.
Клавиши назначаются нажатием: кликни по кнопке и нажми нужную клавишу. Хоткеи работают, пока окно открыто."""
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

# ---- распознавание нажатия -> имя клавиши (чистые функции, тестируются без окна)

KEYSYM_ALIASES = {
    "return": "enter", "kp_enter": "enter", "escape": "esc", "prior": "pageup", "next": "pagedown",
    "control_l": "ctrl", "control_r": "ctrl", "shift_l": "shift", "shift_r": "shift",
    "alt_l": "alt", "alt_r": "alt", "iso_level3_shift": "alt",
    "semicolon": ";", "equal": "=", "comma": ",", "minus": "-", "period": ".", "slash": "/",
    "grave": "`", "bracketleft": "[", "backslash": "\\", "bracketright": "]", "apostrophe": "'",
}
KEYSYM_ALIASES.update({f"kp_{d}": f"num{d}" for d in range(10)})


MODIFIER_SYMS = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Meta_L", "Meta_R", "Caps_Lock", "Num_Lock"}


def keysym_to_name(keysym):
    ks = keysym.lower()
    ks = KEYSYM_ALIASES.get(ks, ks)
    return ks if ks in core.KEYS else None


def capture_name(keycode, keysym, state, mode, platform=sys.platform, char=""):
    """mode='key' — одна клавиша (можно и Shift/Ctrl/Alt сами по себе); mode='hotkey' — с модификаторами."""
    if platform == "win32":
        name = core.vk_to_name(keycode)  # на Windows Tk отдаёт VK-код: не зависит от раскладки (рус/англ)
        if name is None and keycode == 0xE7 and char:  # VK_PACKET: символ «напечатан» программой мыши
            name = char.lower() if char.lower() in core.KEYS else None
    else:
        name = keysym_to_name(keysym)
    if name is None:
        return None
    if name in ("shift", "ctrl", "alt"):
        return name if mode == "key" else None
    if mode == "key":
        return name
    alt_mask = 0x20000 if platform == "win32" else 0x8
    mods = [m for m, bit in (("ctrl", 0x4), ("alt", alt_mask), ("shift", 0x1)) if state & bit]
    return "+".join(mods + [name])


# ---- конфиг <-> форма

ORDER_LABELS = {"random": "Случайно", "sequential": "По порядку (по кругу)"}
ORDER_KEYS = {v: k for k, v in ORDER_LABELS.items()}


def new_profile_file(existing):
    n = 2
    while f"phrases_{n}.json" in existing:
        n += 1
    return f"phrases_{n}.json"


def read_phrases(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        data = data.get("phrases", []) if isinstance(data, dict) else data
        return [p for p in data if isinstance(p, str)]
    except (OSError, ValueError):
        return []


# ---- виджет назначения клавиши

class KeyCapture(ttk.Frame):
    def __init__(self, master, app, mode="key", value=""):
        super().__init__(master)
        self.app, self.mode, self.value, self.capturing = app, mode, value, False
        self.btn = ttk.Button(self, width=18, command=self.begin)
        self.btn.pack(side="left")
        ttk.Button(self, text="✕", width=2, command=self.clear).pack(side="left", padx=(2, 0))
        self.btn.bind("<KeyPress>", self._key)
        self.btn.bind("<FocusOut>", self._lost_focus)
        self._show()

    def _show(self):
        self.btn.config(text="Нажми клавишу…" if self.capturing else (self.value or "— не задано —"))

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        self._show()

    def clear(self):
        self.set("")

    def begin(self):
        if self.capturing:
            return
        self.capturing = True
        self.app.suspend()      # пока ждём клавишу, глобальные хоткеи отпущены, иначе F8 и т.п. не дойдут до окна
        self._show()
        self.btn.focus_set()
        if self.mode == "hotkey":  # кнопки мыши (средняя/боковые) ловим опросом, пока ждём клавишу
            self._mouse_prev = core.mouse_buttons_down()
            self._poll_mouse()

    def _poll_mouse(self):
        if not self.capturing:
            return
        down = core.mouse_buttons_down()
        new = down - self._mouse_prev
        self._mouse_prev = down
        if new:
            self.value = core.vk_to_name(min(new))
            return self._end()
        self.after(20, self._poll_mouse)

    def _end(self):
        if self.capturing:
            self.capturing = False
            self._show()
            self.app.resume()

    def _key(self, e):
        if not self.capturing:
            return None
        name = capture_name(e.keycode, e.keysym, e.state, self.mode, char=getattr(e, "char", ""))
        if name:
            self.value = name
            self._end()
        elif e.keysym not in MODIFIER_SYMS and hasattr(self.app, "status"):
            self.app.status.config(text=f"Клавиша не распознана (код {e.keycode}, символ {getattr(e, 'char', '')!r}). "
                                        "Включи «Режим перехвата» на вкладке настроек", foreground="#a60")
        return "break"

    def _lost_focus(self, _e):
        self._end()


# ---- поток хоткеев: RegisterHotKey и цикл сообщений обязаны жить в одном потоке

class HotkeyService:
    def __init__(self, cfg, q):
        self.cfg, self.q = cfg, q
        self.thread = self.tid = self.tool = None
        self.ready = threading.Event()
        self.error = None

    def start(self):
        banks = [core.PhraseBank.shared(os.path.join(BASE, p["phrases_file"]), p.get("order", "random"))
                 for p in self.cfg["profiles"]]
        self.backend = core.Win32(self.cfg.get("hotkey_mode") == "hook")
        self.tool = core.Tool(self.cfg, self.backend, banks)
        self.svc = core.Service(self.cfg, self.backend, self.tool, on_quit=lambda: self.q.put("\0quit"))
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

    def summary(self):
        return self.svc.summary()


class QueueWriter:
    def __init__(self, q):
        self.q = q

    def write(self, s):
        self.q.put(s)

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root, self.q, self.svc, self.depth = root, queue.Queue(), None, 0
        sys.stdout = QueueWriter(self.q)
        root.title("Toolza")
        root.resizable(False, False)
        try:
            cfg = core.load_config(CFG_PATH) if os.path.exists(CFG_PATH) else core.DEFAULT_CFG
        except (OSError, ValueError) as e:
            messagebox.showwarning("Toolza", f"config.json не прочитан ({e}). Взяты настройки по умолчанию.")
            cfg = core.DEFAULT_CFG
        self.base = cfg
        self.profiles = [{"name": p["name"], "once": p.get("once", ""), "spam": p.get("spam", ""),
                          "reset": p.get("reset", ""), "extra_key": p.get("extra_key", ""), "order": p.get("order", "random"), "phrases_file": p["phrases_file"],
                          "text": "\n".join(read_phrases(os.path.join(BASE, p["phrases_file"])))}
                         for p in cfg["profiles"]]
        self.cur = None

        outer = ttk.Frame(root, padding=10)
        outer.grid()
        nb = ttk.Notebook(outer)
        nb.grid(row=0, column=0, columnspan=2)
        self._build_profiles_tab(nb)
        self._build_sequence_tab(nb, cfg)

        ttk.Button(outer, text="Сохранить и применить", command=self.apply).grid(row=1, column=0, pady=8, sticky="w")
        self.status = ttk.Label(outer, text="", foreground="#070")
        self.status.grid(row=1, column=1, sticky="w", padx=8)
        self.log = tk.Text(outer, width=82, height=4, state="disabled", foreground="#555")
        self.log.grid(row=2, column=0, columnspan=2)

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_list()
        self.select(0)
        self.start_service(self.base, first=True)
        self.pump()

    # --- вкладка «Наборы фраз»
    def _build_profiles_tab(self, nb):
        tab = ttk.Frame(nb, padding=10)
        nb.add(tab, text="Наборы фраз")
        left = ttk.Frame(tab)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        self.listbox = tk.Listbox(left, width=26, height=12, exportselection=False)
        self.listbox.pack()
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self.on_select())
        bar = ttk.Frame(left)
        bar.pack(pady=4, fill="x")
        ttk.Button(bar, text="+ Добавить", command=self.add_profile).pack(side="left")
        ttk.Button(bar, text="Удалить", command=self.del_profile).pack(side="left", padx=4)

        right = ttk.Frame(tab)
        right.grid(row=0, column=1, sticky="n")
        ttk.Label(right, text="Название").grid(row=0, column=0, sticky="w", pady=2)
        self.name_var = tk.StringVar()
        ttk.Entry(right, textvariable=self.name_var, width=30).grid(row=0, column=1, sticky="w")
        ttk.Label(right, text="Клавиша «один раз»").grid(row=1, column=0, sticky="w", pady=2)
        self.k_once = KeyCapture(right, self, "hotkey")
        self.k_once.grid(row=1, column=1, sticky="w")
        ttk.Label(right, text="Клавиша «спам вкл/выкл»").grid(row=2, column=0, sticky="w", pady=2)
        self.k_spam = KeyCapture(right, self, "hotkey")
        self.k_spam.grid(row=2, column=1, sticky="w")
        ttk.Label(right, text="Доп. клавиша после «открыть чат»").grid(row=3, column=0, sticky="w", pady=2)
        self.k_extra = KeyCapture(right, self, "key")
        self.k_extra.grid(row=3, column=1, sticky="w")
        ttk.Label(right, text="Порядок фраз").grid(row=4, column=0, sticky="w", pady=2)
        self.order_var = tk.StringVar()
        ttk.Combobox(right, textvariable=self.order_var, values=list(ORDER_LABELS.values()), width=18,
                     state="readonly").grid(row=4, column=1, sticky="w")
        ttk.Label(right, text="Клавиша «сначала» (по порядку)").grid(row=5, column=0, sticky="w", pady=2)
        self.k_reset = KeyCapture(right, self, "hotkey")
        self.k_reset.grid(row=5, column=1, sticky="w")
        ttk.Label(right, text="Фразы этого набора (по одной на строку):").grid(row=6, column=0, columnspan=2,
                                                                                sticky="w", pady=(8, 0))
        self.text = tk.Text(right, width=48, height=8)
        self.text.grid(row=7, column=0, columnspan=2)

    # --- вкладка «Последовательность»
    def _build_sequence_tab(self, nb, cfg):
        tab = ttk.Frame(nb, padding=10)
        nb.add(tab, text="Последовательность и задержки")
        ttk.Label(tab, text="Шаг").grid(row=0, column=0, sticky="w")
        ttk.Label(tab, text="Клавиша").grid(row=0, column=1, sticky="w")
        ttk.Label(tab, text="Пауза после шага, мс").grid(row=0, column=2, sticky="w", padx=10)
        k, d = cfg["keys"], cfg["delays_ms"]
        self.keys, self.delays = {}, {}

        def step(r, label, key, dkey):
            ttk.Label(tab, text=label).grid(row=r, column=0, sticky="w", pady=3)
            if key:
                self.keys[key] = KeyCapture(tab, self, "key", k[key])
                self.keys[key].grid(row=r, column=1, sticky="w")
            else:
                ttk.Label(tab, text="Ctrl+V (автоматически)", foreground="#555").grid(row=r, column=1, sticky="w")
            if dkey:
                v = tk.StringVar(value=str(d[dkey]))
                self.delays[dkey] = v
                ttk.Entry(tab, textvariable=v, width=8).grid(row=r, column=2, sticky="w", padx=10)

        step(1, "1. Открыть чат", "open_chat", "after_open")
        step(2, "2. Нажать на чат — кнопка 1", "chat_1", "after_chat_1")
        step(3, "3. Нажать на чат — кнопка 2 (необяз.)", "chat_2", "after_chat_2")
        step(4, "4. Вставить фразу", None, "after_paste")
        step(5, "5. Отправить (необяз.)", "send", "after_send")
        step(6, "6. Выйти из чата (необяз.)", "exit_chat", None)
        ttk.Label(tab, text="Пустая клавиша (✕) — шаг пропускается.", foreground="#777"
                  ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 8))

        sep = ttk.Separator(tab)
        sep.grid(row=8, column=0, columnspan=3, sticky="ew", pady=4)
        self.vars = {}

        def field(r, label, key, value, width=8, hint=""):
            ttk.Label(tab, text=label).grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(value))
            self.vars[key] = v
            ttk.Entry(tab, textvariable=v, width=width).grid(row=r, column=1, sticky="w")
            if hint:
                ttk.Label(tab, text=hint, foreground="#777").grid(row=r, column=2, sticky="w", padx=10)

        field(9, "Удержание клавиши, мс", "hold", cfg["key_hold_ms"])
        field(10, "Спам: интервал от, мс", "spam_min", cfg["spam"]["interval_ms"][0])
        field(11, "Спам: интервал до, мс", "spam_max", cfg["spam"]["interval_ms"][1], hint="пауза между циклами — случайная")
        field(12, "Окно (часть заголовка)", "window", cfg["only_when_window_contains"], width=20,
              hint="пусто = в любом окне")
        ttk.Label(tab, text="Клавиша выхода").grid(row=13, column=0, sticky="w", pady=2)
        self.k_quit = KeyCapture(tab, self, "hotkey", cfg["quit_hotkey"])
        self.k_quit.grid(row=13, column=1, sticky="w")
        self.hook_var = tk.BooleanVar(value=cfg.get("hotkey_mode") == "hook")
        ttk.Checkbutton(tab, text="Режим перехвата клавиатуры (включи, если кнопка мыши с «=» / F6 не срабатывает)",
                        variable=self.hook_var).grid(row=14, column=0, columnspan=3, sticky="w", pady=(6, 0))

    # --- наборы
    def refresh_list(self):
        self.listbox.delete(0, "end")
        for p in self.profiles:
            keys = " / ".join(x for x in (p["once"], p["spam"]) if x) or "без клавиш"
            self.listbox.insert("end", f"{p['name']}  [{keys}]")
        if self.cur is not None:
            self.listbox.selection_set(self.cur)

    def _store(self):
        if self.cur is None:
            return
        p = self.profiles[self.cur]
        p["name"] = self.name_var.get().strip() or p["name"]
        p["once"], p["spam"], p["reset"] = self.k_once.get(), self.k_spam.get(), self.k_reset.get()
        p["extra_key"] = self.k_extra.get()
        p["order"] = ORDER_KEYS.get(self.order_var.get(), "random")
        p["text"] = self.text.get("1.0", "end").strip("\n")

    def select(self, i):
        self._store()
        self.cur = i
        p = self.profiles[i]
        self.name_var.set(p["name"])
        self.k_once.set(p["once"])
        self.k_spam.set(p["spam"])
        self.k_reset.set(p["reset"])
        self.k_extra.set(p["extra_key"])
        self.order_var.set(ORDER_LABELS[p["order"]])
        self.text.delete("1.0", "end")
        self.text.insert("1.0", p["text"])
        self.refresh_list()

    def on_select(self):
        sel = self.listbox.curselection()
        if sel and sel[0] != self.cur:
            self.select(sel[0])

    def add_profile(self):
        self._store()
        files = {p["phrases_file"] for p in self.profiles}
        self.profiles.append({"name": f"Набор {len(self.profiles) + 1}", "once": "", "spam": "", "reset": "",
                              "extra_key": "", "order": "random", "phrases_file": new_profile_file(files), "text": ""})
        self.select(len(self.profiles) - 1)

    def del_profile(self):
        if len(self.profiles) <= 1:
            messagebox.showinfo("Toolza", "Должен остаться хотя бы один набор.")
            return
        if not messagebox.askyesno("Toolza", f"Удалить набор «{self.profiles[self.cur]['name']}»?"):
            return
        del self.profiles[self.cur]
        self.cur = None
        self.select(0)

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
            self.svc = HotkeyService(cfg, self.q)
            self.svc.start()
        except (OSError, ValueError) as e:
            self.svc = None
            self.status.config(text="Ошибка хоткея", foreground="#b00")
            self.q.put(f"[!] {e}\n")
            if not first:
                messagebox.showerror("Toolza", str(e))
            return False
        self.status.config(text="Работает", foreground="#070")
        return True

    # --- применить
    def collect(self):
        self._store()
        try:
            ints = {k: int(self.vars[k].get()) for k in ("hold", "spam_min", "spam_max")}
            delays = {k: int(v.get()) for k, v in self.delays.items()}
        except ValueError:
            raise ValueError("паузы и интервалы — целые числа в миллисекундах")
        cfg = {
            "quit_hotkey": self.k_quit.get(),
            "only_when_window_contains": self.vars["window"].get().strip(),
            "input_method": self.base.get("input_method", "paste"),
            "hotkey_mode": "hook" if self.hook_var.get() else "register",
            "key_hold_ms": ints["hold"],
            "keys": {k: w.get() for k, w in self.keys.items()},
            "delays_ms": delays,
            "spam": {"interval_ms": [ints["spam_min"], ints["spam_max"]]},
            "profiles": [{"name": p["name"], "once": p["once"], "spam": p["spam"], "reset": p["reset"], "extra_key": p["extra_key"],
                         "order": p["order"], "phrases_file": p["phrases_file"]}
                         for p in self.profiles],
        }
        core.validate_config(cfg)
        phrases = {}
        for p in self.profiles:
            lines = [x.strip() for x in p["text"].splitlines() if x.strip()]
            if not lines:
                raise ValueError(f"в наборе «{p['name']}» нет ни одной фразы")
            phrases[p["phrases_file"]] = lines
        return cfg, phrases

    def apply(self):
        try:
            cfg, phrases = self.collect()
        except (ValueError, OSError) as e:
            self.status.config(text="Ошибка", foreground="#b00")
            messagebox.showerror("Toolza", str(e))
            return
        try:
            for fname, lines in phrases.items():
                with open(os.path.join(BASE, fname), "w", encoding="utf-8") as fh:
                    json.dump(lines, fh, ensure_ascii=False, indent=2)
            with open(CFG_PATH, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, ensure_ascii=False, indent=2)
        except OSError as e:
            messagebox.showerror("Toolza", f"не удалось сохранить файлы: {e}")
            return
        self.base = cfg
        self.refresh_list()
        if self.svc:
            self.svc.stop()
            self.svc = None
        if self.depth == 0:
            self.start_service(cfg)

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
