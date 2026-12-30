"""Offline checks for the Windows installer. No API keys, network, CUDA or real weights."""
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import download, install
import figure_environment as env


class InstallerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_cached_download_and_retry(self):
        path = self.folder / "cached"
        digest = sha256(b"valid").hexdigest()
        with patch.object(download, "urlopen", side_effect=[IncompleteRead(b"part"), BytesIO(b"bad"), BytesIO(b"valid")]) as opener, \
                patch.object(download.time, "sleep"):
            download.fetch("https://example.invalid", path, digest)
            download.fetch("https://example.invalid", path, digest)
            self.assertEqual(opener.call_count, 3)
        self.assertEqual(path.read_bytes(), b"valid")
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_preserve_existing_weight(self):
        dest, file = self.folder / "dest", self.folder / "new"
        dest.write_bytes(b"original")
        file.write_bytes(b"new")
        with patch.dict(download.VERSIONS, checkpoint=sha256(b"new").hexdigest()):
            with self.assertRaises(ValueError):
                download.import_weight(file, dest)
            self.assertEqual(dest.read_bytes(), b"original")
            new = self.folder / "weights/sam3.pt"
            download.import_weight(file, new)
            self.assertEqual(new.read_bytes(), file.read_bytes())
            with self.assertRaises(ValueError):
                download.import_weight(dest, new)
            self.assertEqual(new.read_bytes(), b"new")

    def test_weight_choices(self):
        with patch.object(download, "WEIGHT", self.folder / "missing"), \
                patch("webbrowser.open") as browser, patch.object(download, "fetch") as fetch:
            with patch("builtins.input", side_effect=["1", "2", "4", "n", ""]):
                download.weights()
            self.assertEqual([c.args[0] for c in browser.call_args_list], [env.MS, env.HF])
            fetch.assert_not_called()
            with patch("builtins.input", side_effect=["4", "y"]):
                download.weights()
            self.assertEqual(fetch.call_args.args[0], env.MS + "/resolve/master/sam3.pt")

    def test_paper_only(self):
        with patch("sys.argv", ["install", "paper"]), patch.object(install, "WORK", self.folder), \
                patch.object(install, "source") as source, patch.object(install, "install_packages"), \
                patch.object(install, "probe", return_value=True), patch.object(install, "dataset") as data, \
                patch.object(install, "weights") as weights:
            self.assertEqual(install.main(), 0)
            source.assert_called_once_with("paperbanana")
            data.assert_called_once_with(False)
            weights.assert_not_called()
