"""Model-list tests use no real service credentials and make no external calls."""
import unittest
from unittest.mock import patch

import httpx

from figure_models import Router
import figure_providers as providers
from figure_studio import build


def response(data, status=200):
    return httpx.Response(status, json=data, request=httpx.Request("GET", "https://example.org/models"))


class DiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui = build()
        cls.callbacks = {f.fn.__name__: f.fn for f in ui.fns.values() if f.fn}

    def setUp(self):
        self.book, self.default, self.picks = providers.initial()
        self.url = "https://api.deepseek.com"
        self.secret = "dummy-only-secret"
        self.book["old"] = providers.Provider("A", "api", ("one",), self.url, self.secret, protocol="none")

    @patch("httpx.get")
    def test_preset_addresses_protocols_and_clear(self, get):
        for name, endpoint, protocol in (
                ("DeepSeek", "https://api.deepseek.com", "none"),
                ("OpenAI", "https://api.openai.com/v1", "images"),
                ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "images"),
                ("Groq", "https://api.groq.com/openai/v1", "none")):
            fields = self.callbacks["choose_preset"](self.book, "new", name)
            self.assertEqual((fields[1], fields[2], fields[4]["value"], fields[8]["value"]),
                             (name, "api", endpoint, protocol))
            self.assertEqual(fields[5]["value"], "")
            self.assertEqual(fields[10], "")
            self.assertFalse(fields[4]["interactive"])
        self.assertFalse(self.callbacks["choose_preset"](self.book, "new", "codex")[3]["visible"])
        self.assertTrue(self.callbacks["choose_preset"](self.book, "new", "custom")[4]["interactive"])
        get.assert_not_called()

    @patch("httpx.get")
    def test_test_connection_and_preserve_manual(self, get):
        get.return_value = response({"data": [{"id": "one"}, {"id": "two"}, {"id": "one"}, {}, None]})
        models, status = self.callbacks["test_connection"](self.book, "old", self.url + "/", "", False, "extra,one")
        self.assertEqual(models, "one\ntwo\nextra")
        self.assertIn("连接成功", status)
        get.assert_called_once_with(self.url + "/models", headers={"Authorization": "Bearer " + self.secret},
                                    follow_redirects=False, timeout=12, trust_env=True)
        self.assertEqual(self.book["old"].models, ("one",))

    @patch("figure_preferences.save_provider")
    @patch("httpx.get")
    def test_automatic_apply_and_manual_bypass(self, get, save):
        get.return_value = response({"data": [{"id": "models/gemini-test"}, {"id": "other"}]})
        url, protocol = providers.PRESETS["Gemini"]
        applied = self.callbacks["apply_provider"]("new", "Gemini", "api", "", url, self.secret, True, protocol,
                                                    "", False, self.book, self.default, *self.picks)
        uid = applied[12]["value"]
        save.assert_called_once_with(uid, applied[0][uid])
        self.assertEqual(applied[0][uid].models, ("gemini-test", "other"))
        self.assertNotIn(self.secret, repr(applied))
        self.assertEqual(get.call_args.args[0], url + "/models")
        providers.update_provider(self.book, "new", "B", "api", "manual", url, self.secret, True, protocol, "", False)
        self.assertEqual(get.call_count, 1)

    @patch("httpx.get")
    def test_no_saved_key_reuse_after_switch(self, get):
        for uid, url, forget in [("old", "https://api.openai.com/v1", False), ("old", self.url, True),
                                  ("new", self.url, False)]:
            with self.assertRaisesRegex(ValueError, "API Key"):
                providers.discover(self.book, uid, url, "", forget)
        with self.assertRaises(ValueError):
            providers.discover({}, "new", "http://example.org", self.secret)
        get.assert_not_called()

    @patch("httpx.get")
    def test_friendly_errors_without_server_body_or_keys(self, get):
        for status in [301, 401, 403, 404, 429, 500]:
            get.return_value = response({"error": self.secret}, status)
            _, message = self.callbacks["test_connection"](self.book, "old", self.url, "", False, "keep")
            self.assertIn(str(status), message)
            self.assertNotIn(self.secret, message)
        for invalid in ({"data": []}, {"data": [{"id": self.secret}]}, {}, {"data": "bad"}):
            get.return_value = response(invalid)
            with self.assertRaises(ValueError):
                providers.discover(self.book, "old", self.url, "")
        get.side_effect = httpx.ReadTimeout(self.secret)
        with self.assertRaisesRegex(ValueError, "超时"):
            providers.discover(self.book, "old", self.url, "")

    def test_chat_only_guard(self):
        config, keys = providers.settings(self.book, "old:one", *self.picks)
        router = Router(config, session_key=keys)
        self.assertEqual(router.route("text").protocol, "chat")
        with self.assertRaisesRegex(ValueError, "图像生成模型"):
            router.route("generate")


if __name__ == "__main__":
    unittest.main()
