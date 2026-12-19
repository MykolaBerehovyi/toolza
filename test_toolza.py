import copy, json, os, tempfile, time, unittest
import toolza as t


class Fake:
    def __init__(self): self.log = []; self.title = "BlueStacks App Player"
    def key_down(self, vk): self.log.append(("d", vk))
    def key_up(self, vk): self.log.append(("u", vk))
    def set_clipboard(self, s): self.log.append(("clip", s))
    def type_text(self, s): self.log.append(("type", s))
    def foreground_title(self): return self.title
    def is_down(self, vk): return False


def bank(phr, order="random"):
    d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(phr, fh, ensure_ascii=False)
    return t.PhraseBank(p, order)


def mk(sets, **over):
    cfg = copy.deepcopy(t.DEFAULT_CFG)
    cfg["key_hold_ms"] = 0
    cfg["delays_ms"] = {k: 0 for k in cfg["delays_ms"]}
    cfg["profiles"] = [{"name": f"P{i}", "once": f"F{i + 1}", "spam": f"F{i + 5}", "phrases_file": "x"} for i in range(len(sets))]
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    fake = Fake()
    return t.Tool(cfg, fake, [bank(s) for s in sets]), fake


class Tests(unittest.TestCase):
    def test_hotkey(self):
        self.assertEqual(t.parse_hotkey("ctrl+alt+F8"), (3, 0x77, ["ctrl", "alt"]))
        self.assertEqual(t.parse_hotkey("f9")[1], 0x78)
        self.assertEqual(t.key_vk("["), 0xDB)
        self.assertEqual(t.vk_to_name(13), "enter")
        with self.assertRaises(ValueError): t.parse_hotkey("foo+f1")
        with self.assertRaises(ValueError): t.parse_hotkey("ctrl+zzz")

    def test_bank_no_repeat_and_covers_all(self):
        b = bank({"phrases": ["a", "b", "c"]}["phrases"])
        seq = [b.next() for _ in range(30)]
        self.assertTrue(all(x != y for x, y in zip(seq, seq[1:])))
        self.assertEqual(set(seq[:3]), {"a", "b", "c"})

    def test_random_pass_has_no_repeats_even_if_file_edited(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
        def write(items):
            with open(p, "w", encoding="utf-8") as fh: json.dump(items, fh)
            os.utime(p, (time.time() + write.n, time.time() + write.n)); write.n += 1
        write.n = 1
        write(["a", "b", "c", "d", "e", "d"])           # дубль в файле не должен давать повтор
        b = t.PhraseBank(p, "random")
        for _ in range(3):                                # три прохода подряд: каждый — ровно по одному разу
            self.assertEqual(sorted(b.next() for _ in range(5)), ["a", "b", "c", "d", "e"])
        first_two = [b.next(), b.next()]
        write(["a", "b", "c", "d", "e", "f"])           # добавили фразу посреди прохода
        rest = [b.next() for _ in range(4)]               # остаток прохода: 3 старых + новая
        self.assertEqual(len(set(first_two + rest)), 6)
        self.assertEqual(set(first_two + rest), {"a", "b", "c", "d", "e", "f"})

    def test_pass_survives_restart_and_is_shared(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
        with open(p, "w", encoding="utf-8") as fh: json.dump(["a", "b", "c", "d", "e", "f"], fh)
        b1 = t.PhraseBank.shared(p)
        shown = [b1.next() for _ in range(4)]
        # «Сохранить и применить» / смена клавиш: тот же объект, прогресс не теряется
        self.assertIs(t.PhraseBank.shared(p), b1)
        # перезапуск программы: новый объект читает .state и продолжает проход
        b2 = t.PhraseBank(p)
        shown += [b2.next() for _ in range(2)]
        self.assertEqual(sorted(shown), ["a", "b", "c", "d", "e", "f"])
        # два набора на одном файле делят колоду: вместе тоже без повторов
        p = os.path.join(tempfile.mkdtemp(), "q.json")
        with open(p, "w", encoding="utf-8") as fh: json.dump(["a", "b", "c", "d", "e", "f"], fh)
        c1, c2 = t.PhraseBank.shared(p), t.PhraseBank.shared(p)
        self.assertIs(c1, c2)
        both = [c1.next(), c2.next(), c1.next(), c2.next(), c1.next(), c2.next()]
        self.assertEqual(sorted(both), ["a", "b", "c", "d", "e", "f"])
        c1.reset(); self.assertEqual(t.PhraseBank(p)._used, set())

    def test_sequential_order_wraps_and_resets(self):
        b = bank(["1", "2", "3"], "sequential")
        self.assertEqual([b.next() for _ in range(7)], ["1", "2", "3", "1", "2", "3", "1"])
        b.reset()
        self.assertEqual([b.next() for _ in range(2)], ["1", "2"])

    def test_reset_hotkey(self):
        tool, f = mk([["a", "b", "c"]])
        tool.cfg["profiles"][0]["reset"] = "F12"
        tool.banks[0] = bank(["a", "b", "c"], "sequential")
        tool.once(0); tool.once(0)
        class B:
            def register(s, *a): pass
            def unregister_all(s, ids): pass
        svc = t.Service(tool.cfg, B(), tool)
        hid = [h for h, v in svc.table.items() if v[0] == "reset"][0]
        svc.handle(hid)
        tool.once(0)
        self.assertEqual([x[1] for x in f.log if x[0] == "clip"], ["a", "b", "a"])

    def test_mouse_buttons_as_hotkeys(self):
        self.assertEqual(t.parse_hotkey("mouse4"), (0, 5, []))
        self.assertEqual(t.parse_hotkey("ctrl+mouse5")[1], 6)
        self.assertEqual(t.vk_to_name(5), "mouse4")
        w = t.MouseWatcher(); w.binds = {(0, 5): 7, (0, 6): 8}
        self.assertEqual(w.poll({5}, 0), [7])           # нажали «назад»
        self.assertEqual(w.poll({5}, 0), [])            # держим — не повторяется
        self.assertEqual(w.poll(set(), 0), [])
        self.assertEqual(w.poll({5, 6}, 0), [7, 8])
        self.assertEqual(w.poll(set(), 0), []); self.assertEqual(w.poll({6}, 2), [])  # другие модификаторы — мимо

    def test_hook_matcher_swallows_and_ignores_repeat(self):
        m = t.KeyMatcher(); m.binds = {(0, 0x75): 1, (2, 0x75): 2}
        self.assertEqual(m.feed(0x75, True, 0), (True, 1))     # F6: сработал и «съеден»
        self.assertEqual(m.feed(0x75, True, 0), (True, None))  # автоповтор: молча съеден
        self.assertEqual(m.feed(0x75, False, 0), (True, None))
        self.assertEqual(m.feed(0x75, True, 2), (True, 2))     # Ctrl+F6 — другой хоткей
        m.feed(0x75, False, 2)
        self.assertEqual(m.feed(0x41, True, 0), (False, None)) # посторонняя клавиша проходит
        self.assertEqual(m.feed(0x41, False, 0), (False, None))

    def test_mouse_button_not_allowed_as_step(self):
        cfg = copy.deepcopy(t.DEFAULT_CFG); cfg["keys"]["chat_1"] = "mouse4"
        with self.assertRaises(ValueError): t.validate_config(cfg)
        cfg = copy.deepcopy(t.DEFAULT_CFG); cfg["profiles"][0]["spam"] = "mouse5"; t.validate_config(cfg)
        cfg["hotkey_mode"] = "zzz"
        with self.assertRaises(ValueError): t.validate_config(cfg)

    def test_empty_file_rejected(self):
        with self.assertRaises(ValueError): bank([])

    def test_sequence_default(self):
        tool, f = mk([["hi"]]); tool.once(0)
        E, U, CTRL, V = 13, 85, 0x11, 86
        J = 74
        self.assertEqual(f.log, [("d", E), ("u", E), ("d", U), ("u", U), ("clip", "hi"),
                                 ("d", CTRL), ("d", V), ("u", V), ("u", CTRL), ("d", E), ("u", E),
                                 ("d", J), ("u", J)])   # последним — выход из чата (J)

    def test_two_chat_keys_and_no_send(self):
        tool, f = mk([["hi"]], keys={"open_chat": "enter", "chat_1": "u", "chat_2": "i", "send": "", "exit_chat": ""})
        tool.once(0)
        downs = [vk for k, vk in f.log if k == "d"]
        self.assertEqual(downs, [13, 85, 73, 0x11, 86])   # enter, u, i, ctrl, v — без Enter и J

    def test_extra_key_per_profile(self):
        # набор 0: enter-u-(ctrl+v)-j, набор 1: enter-o-u-(ctrl+v)-j; «отправить» отключено
        tool, f = mk([["a"], ["b"]], keys={"send": ""})
        tool.cfg["profiles"][1]["extra_key"] = "o"
        tool.sequences = [t.build_sequence(tool.cfg, p) for p in tool.cfg["profiles"]]
        tool.once(0); first = [vk for k, vk in f.log if k == "d"]; f.log.clear()
        tool.once(1); second = [vk for k, vk in f.log if k == "d"]
        self.assertEqual(first, [13, 85, 0x11, 86, 74])
        self.assertEqual(second, [13, 79, 85, 0x11, 86, 74])

    def test_exit_only_without_send(self):
        tool, f = mk([["hi"]], keys={"send": ""})
        tool.once(0)
        self.assertEqual([vk for k, vk in f.log if k == "d"], [13, 85, 0x11, 86, 74])

    def test_empty_open_key_skipped(self):
        tool, f = mk([["hi"]], keys={"open_chat": "", "chat_1": "u", "chat_2": "", "send": "", "exit_chat": ""})
        tool.once(0)
        self.assertEqual([vk for k, vk in f.log if k == "d"], [85, 0x11, 86])

    def test_profiles_use_own_phrases(self):
        tool, f = mk([["one"], ["two"]])
        tool.once(0); tool.once(1)
        self.assertEqual([x[1] for x in f.log if x[0] == "clip"], ["one", "two"])

    def test_type_method(self):
        tool, f = mk([["hi"]], input_method="type"); tool.once(0)
        self.assertIn(("type", "hi"), f.log)

    def test_window_filter(self):
        tool, f = mk([["hi"]]); f.title = "Chrome"; tool.once(0)
        self.assertEqual(f.log, [])

    def test_spam_toggle(self):
        tool, f = mk([["hi", "yo"]], spam={"interval_ms": [1, 2]}, keys={"open_chat": "enter", "chat_1": "", "chat_2": "", "send": "", "exit_chat": ""})
        tool.toggle_spam(0); time.sleep(0.3)
        self.assertGreater(len(f.log), 10)
        tool.toggle_spam(0); tool.spam_thread.join(2)
        self.assertFalse(tool.spam_thread.is_alive())
        m = len(f.log); time.sleep(0.1); self.assertEqual(m, len(f.log))

    def test_spam_switches_between_profiles(self):
        tool, f = mk([["AAA"], ["BBB"]], spam={"interval_ms": [1, 2]})
        tool.toggle_spam(0); time.sleep(0.15)
        tool.toggle_spam(1); time.sleep(0.15)
        self.assertEqual(tool.spam_idx, 1)
        self.assertTrue(tool.spam_running())
        clips = [x[1] for x in f.log if x[0] == "clip"]
        self.assertIn("AAA", clips); self.assertIn("BBB", clips)
        self.assertEqual(clips[-1], "BBB")
        tool.toggle_spam(1); tool.spam_thread.join(2)
        self.assertFalse(tool.spam_running())

    def test_config_validation(self):
        base = copy.deepcopy(t.DEFAULT_CFG)
        t.validate_config(base)
        bad = copy.deepcopy(base); bad["keys"]["chat_1"] = "nope"
        with self.assertRaises(ValueError): t.validate_config(bad)
        badorder = copy.deepcopy(base); badorder["profiles"][0]["order"] = "zzz"
        with self.assertRaises(ValueError): t.validate_config(badorder)
        dup = copy.deepcopy(base); dup["profiles"][0]["spam"] = "F10"
        with self.assertRaises(ValueError): t.validate_config(dup)
        rng = copy.deepcopy(base); rng["spam"]["interval_ms"] = [900, 100]
        with self.assertRaises(ValueError): t.validate_config(rng)

    def test_repo_config_loads(self):
        cfg = t.load_config(os.path.join(os.path.dirname(t.__file__), "config.json"))
        self.assertEqual(len(cfg["profiles"]), 2)

    def test_migrate_old_config(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "c.json")
        with open(p, "w") as fh:
            json.dump({"hotkeys": {"once": "F3", "spam_toggle": "F4", "quit": "F12"}, "phrases_file": "old.json",
                       "sequence": [{"key": "enter"}]}, fh)
        cfg = t.load_config(p)
        self.assertEqual(cfg["quit_hotkey"], "F12")
        self.assertEqual(cfg["profiles"][0], {"name": "Набор 1", "once": "F3", "spam": "F4", "phrases_file": "old.json"})

    def test_service_table_and_dispatch(self):
        tool, f = mk([["a"], ["b"]])
        calls = []
        tool.run_once_async = lambda i, v: calls.append(("once", i))
        tool.toggle_spam = lambda i, v: calls.append(("spam", i))

        class B:
            def __init__(s): s.reg = []
            def register(s, hid, mask, vk): s.reg.append(hid)
            def unregister_all(s, ids): s.reg = []
        b = B()
        svc = t.Service(tool.cfg, b, tool)
        svc.register()
        self.assertEqual(sorted(b.reg), [1, 100, 101, 103, 104])
        svc.handle(103); svc.handle(101)
        self.assertEqual(calls, [("once", 1), ("spam", 0)])
        self.assertIs(svc.handle(1), False)


unittest.main()
