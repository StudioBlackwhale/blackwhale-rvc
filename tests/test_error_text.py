"""Library/OS errors reach the user as catalog messages, never raw English text."""
import ast
import errno
import json
import string
from pathlib import Path
import re
import unittest

import test_model_settings as fixtures
from tts_runner import _CHINESE_CUE
from ui_i18n import SUPPORTED_LANGUAGES

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "rvc_ui_layout_prototype"
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
KANA = re.compile(r"[\u3040-\u30ff]")
LANGUAGES = tuple(code for code in SUPPORTED_LANGUAGES if code != "ja_JP")


def leftover_japanese(language, text):
    """Untranslated Japanese in a translated string (Chinese legitimately uses kanji)."""
    return (KANA if language.startswith("zh") else JAPANESE).search(text)


class PortAudioError(Exception):
    """Same shape as sounddevice.PortAudioError: (message, code[, host info])."""

    def __str__(self):
        return "%s [PaErrorCode %d]" % (self.args[0], self.args[1])


class WindowsError_(OSError):
    winerror = 32


class ErrorTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def tearDown(self):
        import ui_i18n
        ui_i18n.set_language("ja_JP")

    def test_portaudio_codes_map_to_specific_messages(self):
        from error_text import AUDIO_OPEN_FAILED, audio_error_text, describe_error
        self.assertIn("サンプリングレート", describe_error(PortAudioError("Error opening Stream: Invalid sample rate", -9997)))
        self.assertIn("他のアプリが使用中", describe_error(PortAudioError("Error opening Stream: Device unavailable", -9985)))
        self.assertIn("同じ方式", describe_error(PortAudioError("Bad IO device combination", -9993)))
        host = PortAudioError("Unanticipated host error", -9999, ("AUDCLNT_E_DEVICE_IN_USE", -2004287478, "WASAPI"))
        self.assertIn("他のアプリが使用中", audio_error_text(host))
        self.assertEqual(describe_error(PortAudioError("Something new", -9900)), AUDIO_OPEN_FAILED)
        self.assertEqual(audio_error_text(ValueError("No device")), AUDIO_OPEN_FAILED)
        self.assertNotRegex(describe_error(PortAudioError("Device unavailable", -9985)), r"[A-Za-z]{4}")

    def test_os_errors_map_to_file_messages_with_path(self):
        from error_text import describe_error
        denied = PermissionError(errno.EACCES, "Permission denied", r"C:\data\presets.json")
        self.assertEqual(describe_error(denied), r"ファイルへのアクセス権限がありません: C:\data\presets.json")
        self.assertEqual(describe_error(OSError(errno.ENOSPC, "No space left on device")), "ディスクの空き容量が不足しています。")
        self.assertEqual(describe_error(FileNotFoundError(errno.ENOENT, "missing")), "ファイルが見つかりません。")
        in_use = WindowsError_(errno.EACCES, "used by another process", "a.json")
        self.assertEqual(describe_error(in_use), "他のプログラムがファイルを使用中です: a.json")
        self.assertEqual(describe_error(OSError(errno.EIO, "I/O error", "b.json")), "ファイルを読み書きできませんでした: b.json")

    def test_app_messages_and_gpu_memory(self):
        from error_text import GPU_OUT_OF_MEMORY, describe_error
        self.assertEqual(describe_error(RuntimeError("モデルを選んでください")), "モデルを選んでください")
        self.assertEqual(describe_error(OSError("復旧用コピーを確認できませんでした。")), "復旧用コピーを確認できませんでした。")
        self.assertEqual(describe_error(RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")), GPU_OUT_OF_MEMORY)

    def test_unsupported_gpu_voice_has_an_actionable_message(self):
        from error_text import GPU_MODEL_REQUIRED, describe_error
        self.assertEqual(describe_error(ValueError("ONNX GPU requires a v2 F0 model")), GPU_MODEL_REQUIRED)
        self.assertIn("v2 F0", GPU_MODEL_REQUIRED)

    def test_every_emitted_message_is_translated(self):
        import ui_i18n
        from error_text import catalog_sources
        for language in LANGUAGES:
            ui_i18n.set_language(language)
            for source in sorted(catalog_sources()):
                with self.subTest(language=language, source=source):
                    self.assertNotEqual(ui_i18n.tr(source), source)
                    self.assertIsNone(leftover_japanese(language, ui_i18n.tr(source)))

    def test_composed_messages_translate_completely(self):
        import ui_i18n
        from error_text import audio_error_text, describe_error
        rate = PortAudioError("Invalid sample rate", -9997)
        composed = (
            "選択したデバイスを 48000 Hz / 2 ch で開けません: " + audio_error_text(rate),
            "モニタ出力を開始できません: モニタデバイスは 48000 Hz に対応していません。",
            "モニタ出力を開始できません: " + audio_error_text(PortAudioError("Device unavailable", -9985)),
            "設定を適用できませんでした: " + describe_error(OSError(errno.ENOSPC, "full")),
            "仮想オーディオの確認を完了できませんでした。詳細を確認してください。この通知は繰り返しません。",
            "ファイルへのアクセス権限がありません: C:\\Users\\a\\設定.json",
        )
        for language in LANGUAGES:
            ui_i18n.set_language(language)
            for text in composed:
                with self.subTest(language=language, text=text):
                    translated = ui_i18n.tr(text)
                    self.assertIsNone(leftover_japanese(language, translated.replace("設定.json", "")), translated)
        ui_i18n.set_language("ko_KR")
        self.assertIn("48000", ui_i18n.tr(composed[0]))
        self.assertIn("C:\\Users\\a\\設定.json", ui_i18n.tr(composed[-1]))

    def test_error_slot_does_not_translate_names(self):
        import ui_i18n
        ui_i18n.set_language("ko_KR")
        # A device literally called "デバイス" must stay as named in non-error slots.
        self.assertIn("デバイス", ui_i18n.tr("選択デバイス: デバイス"))


# Japanese literals in the UI/backend that are not shown as UI text.
NOT_UI_TEXT = {
    ("tts_runner.py", _CHINESE_CUE.pattern),             # language detector, never shown
    ("main_window.py", "サンプリング長"),            # legacy settings key migration
    ("model_settings.py", "サンプリング長"),
    ("realtime_backend.py", "サンプリング長"),
    ("realtime_backend.py", "ステレオ ミキサー"),     # device-name matching token
    ("installation_defaults.py", "日本語"),                        # native language names
    ("installation_defaults.py", "简体中文"),
    ("installation_defaults.py", "繁體中文"),
    # Autonyms in the development speech-language picker stay in their own language.
    ("tts_runner.py", "日本語"),
    ("tts_runner.py", "中文"),
    # Emitted only with ": path" or "。" appended; those forms are checked above.
    ("error_text.py", "ファイルへのアクセス権限がありません"),
    ("error_text.py", "他のプログラムがファイルを使用中です"),
    ("error_text.py", "ファイルが見つかりません"),
    ("error_text.py", "ファイルを読み書きできませんでした"),
}


def _japanese_literals(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    docstrings = {node.body[0].value for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  and node.body and isinstance(node.body[0], ast.Expr)
                  and isinstance(node.body[0].value, ast.Constant)}

    def logged(node):
        while node is not None and not isinstance(node, ast.Call):
            node = parents.get(node)
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and "log" in ast.unparse(node.func.value).lower())

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node in docstrings or isinstance(parents.get(node), ast.JoinedStr):
                continue
            text, sample = node.value, node.value
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
            sample = text.replace("{}", "123")
        else:
            continue
        if JAPANESE.search(text) and not logged(node):
            yield node.lineno, text, sample


class CatalogCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def tearDown(self):
        import ui_i18n
        ui_i18n.set_language("ja_JP")

    def test_desktop_locale_keys_and_format_fields(self):
        from installation_defaults import LANGUAGES as install_languages
        self.assertEqual(set(SUPPORTED_LANGUAGES), install_languages)
        self.assertEqual(len(SUPPORTED_LANGUAGES), 10)
        folder = ROOT / "i18n" / "locale"
        reference = json.loads((folder / "en_US.json").read_bytes())["desktop"]
        formatter = string.Formatter()

        def fields(text):
            return sorted((name, spec, conv) for _, name, spec, conv in formatter.parse(text)
                          if name is not None)

        # Japanese uses source strings and a smaller set of reviewed overrides.
        for language in LANGUAGES:
            catalog = json.loads((folder / (language + ".json")).read_bytes())["desktop"]
            self.assertEqual(set(catalog), set(reference), language)
            for key, value in catalog.items():
                self.assertTrue(value.strip(), (language, key))
                self.assertEqual(fields(key), fields(value), (language, key))

    def test_every_japanese_ui_literal_has_translations(self):
        import ui_i18n
        missing = []
        literals = [(path, list(_japanese_literals(path))) for path in sorted(UI.glob("*.py"))]
        for language in LANGUAGES:
            ui_i18n.set_language(language)
            for path, rows in literals:
                for line, text, sample in rows:
                    if (path.name, text) in NOT_UI_TEXT:
                        continue
                    # Chinese may legitimately keep the same characters (e.g. 保存).
                    if ui_i18n.tr(sample) == sample and sample not in ui_i18n._catalog:
                        missing.append("%s %s:%d %r" % (language, path.name, line, text))
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
