import copy, json, os, queue, shutil, sys, tempfile, time, types, unittest
import toolza as core
import toolza_builder as b


class Fake:
    def __init__(self): self.log = []; self.title = "BlueStacks"
    def key_down(self, vk): self.log.append(("d", vk))
    def key_up(self, vk): self.log.append(("u", vk))
    def set_clipboard(self, s): self.log.append(("clip", s))
    def foreground_title(self): return self.title
    def is_down(self, vk): return False


def bind(name, hotkey, steps, mode="once", **kw):
    d = {"name": name, "hotkey": hotkey, "mode": mode, "interval_ms": [1, 2], "order": "random", "reset": "",
         "phrases_file": "x.json", "steps": steps}
    d.update(kw)
    return d


K = lambda k: {"type": "key", "key": k}
W = lambda ms: {"type": "wait", "ms": ms}
T = {"type": "text"}


def runtime(binds, phrases):
    d = tempfile.mkdtemp()
    for i, ph in enumerate(phrases):
        binds[i]["phrases_file"] = f"p{i}.json"
        with open(os.path.join(d, f"p{i}.json"), "w", encoding="utf-8") as fh:
            json.dump(ph, fh, ensure_ascii=False)
    cfg = {"quit_hotkey": "F10", "only_when_window_contains": "BlueStacks", "key_hold_ms": 0, "binds": binds}
    b.validate_config(cfg)
    f = Fake()
    tool, adapter = b.make_runtime(cfg, f, d)
    return tool, adapter, f, cfg


class Tests(unittest.TestCase):
    def test_any_number_of_steps_in_order(self):
        steps = [K("enter"), W(0), K("o"), K("u"), T, K("j"), K("k"), K("l")]
        tool, _, f, _ = runtime([bind("a", "F1", steps)], [["hi"]])
        tool.once(0)
        downs = [x[1] for x in f.log if x[0] == "d"]
        self.assertEqual(downs, [13, 79, 85, 0x11, 86, 74, 75, 76])
        self.assertIn(("clip", "hi"), f.log)

    def test_wait_is_applied(self):
        tool, _, f, _ = runtime([bind("a", "F1", [K("a"), W(300), K("b")])], [["x"]])
        t0 = time.time(); tool.once(0)
        self.assertGreaterEqual(time.time() - t0, 0.29)

    def test_binds_independent(self):
        tool, _, f, _ = runtime([bind("a", "F1", [T], phrases_file="p0"), bind("b", "F2", [K("x"), T])], [["AAA"], ["BBB"]])
        tool.once(0); tool.once(1)
        self.assertEqual([x[1] for x in f.log if x[0] == "clip"], ["AAA", "BBB"])

    def test_spam_per_bind_interval_and_switch(self):
        tool, adapter, f, _ = runtime(
            [bind("a", "F1", [T], mode="spam"), bind("b", "F2", [T], mode="spam", interval_ms=[1, 1])], [["AAA"], ["BBB"]])
        tool.toggle_spam(0); time.sleep(0.15)
        tool.toggle_spam(1); time.sleep(0.15)
        self.assertEqual(tool.spam_idx, 1)
        clips = [x[1] for x in f.log if x[0] == "clip"]
        self.assertIn("AAA", clips); self.assertEqual(clips[-1], "BBB")
        tool.toggle_spam(1); tool.spam_thread.join(2)
        self.assertFalse(tool.spam_running())

    def test_service_modes_and_reset_without_text_step(self):
        binds = [bind("once-bind", "F1", [K("a")]), bind("spam-bind", "F2", [K("b")], mode="spam", reset="F3")]
        tool, adapter, f, _ = runtime(binds, [["x"], ["y"]])
        calls = []
        tool.run_once_async = lambda i, v: calls.append(("once", i))
        tool.toggle_spam = lambda i, v: calls.append(("spam", i))

        class B:
            def __init__(s): s.reg = {}
            def register(s, hid, mask, vk): s.reg[hid] = vk
            def unregister_all(s, ids): pass
        be = B()
        svc = core.Service(adapter, be, tool); svc.register()
        self.assertEqual(sorted(be.reg), [1, 100, 104, 105])
        svc.handle(100); svc.handle(104); svc.handle(105)   # reset у бинда без «фразы» не падает
        self.assertEqual(calls, [("once", 0), ("spam", 1)])

    def test_window_filter(self):
        tool, _, f, _ = runtime([bind("a", "F1", [K("a")])], [["x"]])
        f.title = "Chrome"; tool.once(0)
        self.assertEqual(f.log, [])

    def test_validation(self):
        ok = {"quit_hotkey": "F10", "only_when_window_contains": "", "key_hold_ms": 10, "binds": [bind("a", "F1", [K("a")])]}
        b.validate_config(ok)
        for mutate, msg in (
            (lambda c: c["binds"][0].update(steps=[]), "хотя бы один шаг"),
            (lambda c: c["binds"][0]["steps"].append(K("")), "не выбрана"),
            (lambda c: c["binds"][0]["steps"].append(W(-5)), "отрицательной"),
            (lambda c: c["binds"][0].update(hotkey="F10"), "дважды"),
            (lambda c: c["binds"][0].update(interval_ms=[9, 1]), "интервал"),
        ):
            c = copy.deepcopy(ok); mutate(c)
            with self.assertRaises(ValueError, msg=msg): b.validate_config(c)

    def test_shipped_config_loads(self):
        cfg = b.load_config(os.path.join(os.path.dirname(b.__file__), "builder_config.json"))
        self.assertEqual(len(cfg["binds"]), 1)


if __name__ == "__main__" and "--gui" not in sys.argv:
    unittest.main()
