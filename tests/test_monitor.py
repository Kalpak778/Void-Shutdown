import tempfile
import unittest
from pathlib import Path
from main import CompletionGuard, Game, scan_steam


class StateTests(unittest.TestCase):
    def test_installed_games_do_not_trigger(self):
        g = CompletionGuard(90)
        installed = [Game("one", "Game", "complete")]
        self.assertFalse(g.update(installed, True, 0))
        self.assertFalse(g.update(installed, True, 500))

    def test_active_install_then_complete(self):
        g = CompletionGuard(90)
        self.assertFalse(g.update([Game("one", "Game", "active", 40)], True, 0))
        self.assertFalse(g.update([Game("one", "Game", "complete")], True, 10))
        self.assertFalse(g.update([Game("one", "Game", "complete")], True, 99))
        self.assertTrue(g.update([Game("one", "Game", "complete")], True, 100))

    def test_pause_and_closed_steam_block(self):
        g = CompletionGuard(30)
        g.update([Game("one", "Game", "active")], True, 0)
        g.update([Game("one", "Game", "complete")], True, 5)
        self.assertFalse(g.update([Game("one", "Game", "uncertain")], True, 70))
        self.assertFalse(g.update([Game("one", "Game", "complete")], False, 120))
        self.assertFalse(g.update([Game("one", "Game", "complete")], True, 121))

    def test_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            apps = Path(folder) / "steamapps"
            apps.mkdir()
            f = apps / "appmanifest_42.acf"
            manifest = '"AppState"\n{\n"appid" "42"\n"name" "Test"\n"StateFlags" "4"\n"BytesToDownload" "200"\n"BytesDownloaded" "200"\n"BytesToStage" "20"\n"BytesStaged" "20"\n}\n'
            f.write_text(manifest, encoding="utf-8")
            self.assertEqual(scan_steam(Path(folder))[0].state, "complete")
            f.write_text(manifest.replace('"StateFlags" "4"', '"StateFlags" "1026"'), encoding="utf-8")
            self.assertEqual(scan_steam(Path(folder))[0].state, "active")
            f.write_text(manifest.replace('"BytesDownloaded" "200"', '"BytesDownloaded" "20"'), encoding="utf-8")
            self.assertEqual(scan_steam(Path(folder))[0].state, "uncertain")


if __name__ == "__main__":
    unittest.main()
