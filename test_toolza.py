import json, os, tempfile, threading, time, unittest
import toolza as t


class Fake:
    def __init__(self): self.log = []; self.title = "BlueStacks App Player"
    def key_down(self, vk): self.log.append(("d", vk))
    def key_up(self, vk): self.log.append(("u", vk))
    def set_clipboard(self, s): self.log.append(("clip", s))
    def type_text(self, s): self.log.append(("type", s))
    def foreground_title(self): return self.title
    def is_down(self, vk): return False


def mk(phr, **over):
    d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
    with open(p, "w", encoding="utf-8") as fh: json.dump(phr, fh, ensure_ascii=False)
    cfg = {**t.DEFAULT_CFG, "key_hold_ms": 0, **over}
    fake = Fake()
    return t.Tool(cfg, fake, t.PhraseBank(p)), fake


class Tests(unittest.TestCase):
    def test_hotkey(self):
        self.assertEqual(t.parse_hotkey("ctrl+alt+F8"), (3, 0x77, ["ctrl", "alt"]))
        self.assertEqual(t.parse_hotkey("f9")[1], 0x78)
        with self.assertRaises(ValueError): t.parse_hotkey("foo+f1")
        with self.assertRaises(ValueError): t.parse_hotkey("ctrl+zzz")

    def test_bank_no_repeat_and_covers_all(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
        with open(p, "w") as fh: json.dump({"phrases": ["a", "b", "c"]}, fh)
        b = t.PhraseBank(p)
        seq = [b.next() for _ in range(30)]
        self.assertTrue(all(x != y for x, y in zip(seq, seq[1:])))
        self.assertEqual(set(seq[:3]), {"a", "b", "c"})

    def test_empty_file_rejected(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "p.json")
        with open(p, "w") as fh: json.dump([], fh)
        with self.assertRaises(ValueError): t.PhraseBank(p)

    def test_sequence_order(self):
        tool, f = mk(["hi"]); tool.once()
        self.assertEqual(f.log, [("d", 13), ("u", 13), ("d", 85), ("u", 85), ("clip", "hi"),
                                 ("d", 0x11), ("d", 86), ("u", 86), ("u", 0x11), ("d", 13), ("u", 13)])

    def test_type_method(self):
        tool, f = mk(["hi"], input_method="type"); tool.once()
        self.assertIn(("type", "hi"), f.log)

    def test_window_filter(self):
        tool, f = mk(["hi"]); f.title = "Chrome"; tool.once()
        self.assertEqual(f.log, [])

    def test_spam_toggle(self):
        tool, f = mk(["hi", "yo"], spam={"interval_ms": [1, 2]},
                     sequence=[{"key": "enter"}, {"text": True}])
        tool.toggle_spam(); time.sleep(0.3)
        n = len(f.log); self.assertGreater(n, 10)
        tool.toggle_spam(); tool.spam_thread.join(2)
        self.assertFalse(tool.spam_thread.is_alive())
        m = len(f.log); time.sleep(0.1); self.assertEqual(m, len(f.log))

    def test_config_validation(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "c.json")
        with open(p, "w") as fh: json.dump({"sequence": [{"key": "nope"}]}, fh)
        with self.assertRaises(ValueError): t.load_config(p)
        self.assertEqual(t.load_config(os.path.join(os.path.dirname(t.__file__), "config.json"))["input_method"], "paste")


unittest.main()
