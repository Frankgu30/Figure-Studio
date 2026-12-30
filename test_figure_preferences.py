"""Offline profile checks, isolated from the user's Figure Studio settings."""
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import figure_preferences as prefs
from figure_models import Router
from figure_studio import build
import figure_providers as providers


def add(book, title, url, secret, models="small, big, image", uid="new", remember=True, forget=False):
    return providers.update_provider(book, uid, title, "api", models, url, secret, remember, "images", "", forget)


class MultiProviderTests(unittest.TestCase):
    def setUp(self):
        self.base = "https://example.org/v1"
        self.other = "https://another.example.org/v1"
        self.book, self.a = add({}, "甲", self.base, "secret-a")
        self.book, self.b = add(self.book, "乙", self.other, "secret-b", "vision, draw:1")
        self.default = self.a + ":small"
        self.picks = providers.INITIAL.copy()
        self.picks[1:4] = [self.b + ":vision", self.a + ":big", self.b + ":draw:1"]

    def router(self):
        config, keys = providers.settings(self.book, self.default, *self.picks)
        for key in keys.values():
            if key:
                self.assertNotIn(key, json.dumps(config))
                self.assertNotIn(key, repr(self.book))
        return Router(config, session_key=keys)

    def test_independent_endpoints_default_and_overrides(self):
        routes = self.router()
        for stage, base, secret, model in (
            ("text", self.base, "secret-a", "small"), ("analysis", self.other, "secret-b", "vision"),
            ("plan_vision", self.base, "secret-a", "big"), ("svg", self.base, "secret-a", "big"),
            ("generate", self.other, "secret-b", "draw:1"), ("edit", self.other, "secret-b", "draw:1")):
            route = routes.route(stage)
            self.assertEqual((route.base, route.key, route.model), (base, secret, model))
        self.picks[7] = self.a + ":image"
        self.assertEqual(self.router().route("edit").key, "secret-a")
        self.assertEqual(self.router().route("generate").key, "secret-b")
        self.default = self.b + ":vision"
        self.assertEqual(self.router().route("text").base, self.other)
        self.assertEqual(self.router().route("plan_vision").base, self.base)

    def test_same_address_rename_and_changed_address(self):
        self.book, uid = add(self.book, "丙", self.base, "third")
        self.picks[0] = uid + ":small"
        self.assertEqual(self.router().route("text").key, "third")
        self.book, _ = add(self.book, "丙改名", self.base + "/", "", uid=uid)
        self.assertEqual(self.router().route("text").key, "third")
        self.book, _ = add(self.book, "丙改名", self.other, "", uid=uid)
        with self.assertRaisesRegex(ValueError, "丙改名"):
            self.router().route("text")
        with self.assertRaises(ValueError):
            add(self.book, "甲", self.other, "duplicate")
        with self.assertRaises(ValueError):
            add(self.book, "非法", "https://user:key@example.org", "invalid")
        with self.assertRaises(ValueError):
            providers.check_choices({self.a: self.book[self.a]}, self.default, self.picks)

    @patch("shutil.which", return_value="mock.exe")
    def test_codex_and_api(self, _):
        local, cli, _picks = providers.initial()
        self.book.update(local)
        self.picks[3] = cli
        self.assertEqual(self.router().route("generate").backend, "codex")
        self.assertEqual(self.router().route("text").backend, "api")

    def test_old_profile(self):
        rows = {name: ["api", "local-model", name if name in providers.GROUPS else ""]
                for name in providers.NAMES}
        rows["image"][0] = "codex"
        rows["vision"][2] = "extra"
        profile = dict(version=1, models=rows, mode="mixed", base=self.base, key="old",
                       remember=True, protocol="chat", size="100x100")
        self.book, self.default, self.picks = providers.restore(profile)
        self.assertEqual(self.router().route("text").key, "old")
        self.assertEqual(self.router().route("plan_vision").model, "extra")
        self.assertEqual(self.router().route("analysis").model, "visual")
        self.assertEqual(self.picks[3], "local:local-model")
        profile["mode"] = "api"
        rows["light"][2] = ""
        self.book, self.default, self.picks = providers.restore(profile)
        with self.assertRaisesRegex(ValueError, "模型 ID"):
            self.router().route("text")


@unittest.skipUnless(os.name == "nt", "Windows user-scope encryption")
class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.base = "https://example.org/v1"
        self.secret = "test-only-private-value"
        self.book, self.uid = add({}, "A", self.base, self.secret)
        self.book, self.b = add(self.book, "B", self.base, "temporary-test", remember=False)
        self.default = self.uid + ":small"
        self.picks = providers.INITIAL.copy()
        self.picks[5] = self.b + ":big"

    def save(self):
        prefs.save_profile(self.book, self.default, *self.picks)

    def test_encrypted_roundtrip_and_page_reload(self):
        self.save()
        raw = prefs.profile_path().read_bytes()
        for value in (self.secret, self.base, "temporary-test"):
            self.assertNotIn(value.encode(), raw)
        book, default, picks = prefs.load_profile()
        self.assertEqual((default, picks), (self.default, self.picks))
        self.assertEqual(book[self.uid].key, self.secret)
        self.assertFalse(book[self.b].key)
        ui = build()
        restored = next(f.fn for f in ui.fns.values() if f.fn and f.fn.__name__ == "restore_profile")()
        self.assertNotIn(self.secret, repr(restored))
        self.assertNotIn(self.secret, json.dumps(ui.config, default=str))
        self.assertEqual([update["value"] for update in restored[2:12]], self.picks)
        self.assertIn("Critic", restored[-2])
        self.assertFalse(any("混合" in str(c["props"]) for c in ui.config["components"] if c["type"] == "radio"))

    def test_fresh_python_process(self):
        self.save()
        check = """
import sys
import figure_preferences as prefs
book, default, picks = prefs.load_profile()
assert book[default.split(":")[0]].key == sys.stdin.read()
assert picks[5].endswith(":big")
"""
        result = subprocess.run([sys.executable, "-B", "-c", check], input=self.secret,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ui_apply_before_saving(self):
        import gradio as gr
        ui = build()
        callbacks = {f.fn.__name__: f.fn for f in ui.fns.values() if f.fn}
        draft = ["new", "服务甲", "api", "alpha,beta", self.base, self.secret,
                 True, "chat", "", False]
        book, default, values = providers.initial()
        with self.assertRaises(gr.Error):
            callbacks["save_profile"](*draft, book, default, *values)
        self.assertFalse(prefs.profile_path().exists())
        applied = callbacks["apply_provider"](*draft, book, default, *values)
        self.assertNotIn(self.secret, repr(applied))
        editor = applied[12:-2]
        saved, original_default, original_values = prefs.load_profile()
        self.assertEqual(saved[editor[0]["value"]].key, self.secret)
        self.assertEqual(saved[editor[0]["value"]].models, ("alpha", "beta"))
        self.assertEqual((original_default, original_values), (default, values))
        self.assertIn("密钥已加密保存", editor[12])
        # A new process must see the provider before the user saves any model selections.
        check = """
import sys
from figure_preferences import load_profile
book, _, _ = load_profile()
assert book[sys.argv[1]].key == sys.stdin.read()
assert book[sys.argv[1]].models == ("alpha", "beta")
"""
        subprocess.run([sys.executable, "-B", "-c", check, editor[0]["value"]],
                       input=self.secret, text=True, timeout=20, check=True)
        saved_draft = [editor[0]["value"], editor[1], editor[2], editor[10],
                       editor[4]["value"], editor[5]["value"], editor[6], editor[8]["value"],
                       editor[9]["value"], editor[7]["value"]]
        first = saved_draft[0] + ":alpha"
        callbacks["save_profile"](*saved_draft, applied[0], first, *values)
        restored, selected, _ = prefs.load_profile()
        self.assertEqual(selected, first)
        self.assertEqual(restored[saved_draft[0]].key, self.secret)

    def test_apply_only_saves_provider_and_honours_opt_out(self):
        import gradio as gr
        self.save()
        apply = next(f.fn for f in build().fns.values() if f.fn and f.fn.__name__ == "apply_provider")
        ui_picks = providers.INITIAL.copy()
        draft = [self.uid, "Changed", "api", "small,big,image", self.base, "session-only",
                 False, "chat", "", False]
        result = apply(*draft, self.book, self.b + ":big", *ui_picks)
        self.assertEqual(result[0][self.uid].key, "session-only")
        self.assertIn("仅本页使用", result[12:-2][12])
        book, default, picks = prefs.load_profile()
        self.assertEqual((default, picks), (self.default, self.picks))
        self.assertEqual(book[self.uid].name, "Changed")
        self.assertFalse(book[self.uid].key)
        self.assertIn(self.b, book)
        draft[1] = "Not written"
        with patch.object(os, "replace", side_effect=PermissionError), self.assertRaises(gr.Error):
            apply(*draft, self.book, self.default, *self.picks)
        self.assertEqual(prefs.load_profile()[0][self.uid].name, "Changed")

    def test_keep_replace_forget_clear(self):
        for key, forget, expected in [("", False, self.secret), ("replacement", False, "replacement"), ("", True, "")]:
            self.book, _ = add(self.book, "A", self.base, key, uid=self.uid, forget=forget)
            self.save()
            self.assertEqual(prefs.load_profile()[0][self.uid].key, expected)
        prefs.clear_form()
        self.assertFalse(prefs.profile_path().exists())

    def test_failure_preserves_previous_file(self):
        self.save()
        with patch.object(os, "replace", side_effect=PermissionError), self.assertRaises(OSError):
            self.save()
        self.assertEqual(list(prefs.profile_path().parent.iterdir()), [prefs.profile_path()])
        self.assertEqual(prefs.load_profile()[0][self.uid].key, self.secret)
        prefs.profile_path().write_bytes(b"unreadable")
        with self.assertRaises(OSError):
            prefs.load_profile()


if __name__ == "__main__":
    unittest.main()
