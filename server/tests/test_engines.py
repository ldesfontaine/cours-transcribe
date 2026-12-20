import subprocess
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cours_transcribe import audio, config, engine


def write_wav(path, seconds=2, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * rate * seconds)


class ConfigTests(unittest.TestCase):
    def test_single_model_label(self):
        self.assertIn("large-v3-turbo", config.MODEL_LABEL)
        self.assertEqual(config.WHISPER_CPP_DEFAULT_REF, "large-v3-turbo-q8_0")

    def test_resolve_whisper_cpp_explicit_path_wins(self):
        self.assertEqual(
            config.resolve_whisper_cpp_model({"WHISPER_CPP_MODEL": "/models/x.bin"}),
            "/models/x.bin",
        )

    def test_resolve_whisper_cpp_finds_local_bin(self):
        with tempfile.TemporaryDirectory() as d:
            found = Path(d) / "ggml-large-v3-turbo-q8_0.bin"
            found.write_bytes(b"ggml")
            with mock.patch.object(config, "WHISPER_CPP_SEARCH_DIRS", (Path(d),)):
                self.assertEqual(config.resolve_whisper_cpp_model({}), str(found))

    def test_resolve_whisper_cpp_falls_back_to_download_ref(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(config, "WHISPER_CPP_SEARCH_DIRS", (Path(d),)):
                self.assertEqual(
                    config.resolve_whisper_cpp_model({}), config.WHISPER_CPP_DEFAULT_REF
                )


class AudioTests(unittest.TestCase):
    def test_missing_ffmpeg_gives_clear_error(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(audio.AudioConversionError, "ffmpeg est introuvable"):
                audio.convert_to_wav(Path("a.webm"), Path("a.wav"))

    def test_ffmpeg_failure_reports_stderr(self):
        failed = subprocess.CompletedProcess([], 1, "", "Invalid data")
        with mock.patch("subprocess.run", return_value=failed):
            with self.assertRaisesRegex(audio.AudioConversionError, "Invalid data"):
                audio.convert_to_wav(Path("a.webm"), Path("a.wav"))

    def test_ffmpeg_command_targets_16k_mono(self):
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run:
            audio.convert_to_wav(Path("a.webm"), Path("a.wav"))
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[cmd.index("-ar") + 1], "16000")
        self.assertEqual(cmd[cmd.index("-ac") + 1], "1")

    def test_wav_duration(self):
        with tempfile.TemporaryDirectory() as d:
            write_wav(Path(d) / "a.wav", seconds=3)
            self.assertEqual(audio.wav_duration(Path(d) / "a.wav"), 3.0)

    def test_windows_bound_memory_and_offsets(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy absent")
        with tempfile.TemporaryDirectory() as d:
            write_wav(Path(d) / "a.wav", seconds=5)
            windows = list(audio.iter_windows(Path(d) / "a.wav", 2))
        self.assertEqual([w[0] for w in windows], [0, 2, 4])
        self.assertEqual([len(w[1]) for w in windows], [32000, 32000, 16000])


def _fake_pywhispercpp(fake_model, captured=None):
    """Injecte un faux module pywhispercpp.model renvoyant `fake_model`."""
    mod = types.ModuleType("pywhispercpp.model")

    def Model(*a, **kw):
        if captured is not None:
            captured.update(args=a, kwargs=kw)
        return fake_model

    mod.Model = Model
    return {"pywhispercpp": types.ModuleType("pywhispercpp"), "pywhispercpp.model": mod}


class WhisperCppEngineTests(unittest.TestCase):
    def test_transcribe_samples_converts_centiseconds_and_passes_prompt(self):
        class FakeCppModel:
            redirect_whispercpp_logs_to = None

            def transcribe(self, audio_arr, **kw):
                self.kw = kw
                return [SimpleNamespace(t0=0, t1=150, text="bonjour"),
                        SimpleNamespace(t0=150, t1=320, text="le monde")]

        fake_model = FakeCppModel()
        with mock.patch.dict(sys.modules, _fake_pywhispercpp(fake_model)):
            eng = engine.WhisperCppEngine("/m.bin", threads=4, idle_unload_seconds=0)
            segs = eng.transcribe_samples([0.0] * 16000, "vocab")
        self.assertEqual([(s.start, s.end, s.text) for s in segs],
                         [(0.0, 1.5, "bonjour"), (1.5, 3.2, "le monde")])
        self.assertEqual(fake_model.kw["language"], "fr")
        self.assertEqual(fake_model.kw["initial_prompt"], "vocab")

    def test_batch_windows_offset_segments(self):
        class FakeCppModel:
            redirect_whispercpp_logs_to = None

            def transcribe(self, audio_arr, **kw):
                return [SimpleNamespace(t0=100, t1=200, text=f"w{len(audio_arr)}")]

        def fake_convert(src, dst):
            write_wav(dst, seconds=4)

        progress = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(sys.modules, _fake_pywhispercpp(FakeCppModel())), \
                mock.patch.object(engine, "convert_to_wav", fake_convert), \
                mock.patch.object(engine, "iter_windows", lambda p, s: iter([(0.0, [0] * 3), (600.0, [0] * 5)])):
            eng = engine.WhisperCppEngine("/m.bin", threads=4, idle_unload_seconds=0)
            result = eng.transcribe(Path(d) / "in.webm", "", lambda *a: progress.append(a))
        self.assertEqual([(s.start, s.text) for s in result.segments], [(1.0, "w3"), (601.0, "w5")])
        self.assertEqual(result.duration, 4.0)
        self.assertEqual(progress[-1], (602.0, 4.0))

    def test_idle_unload_frees_model(self):
        class FakeCppModel:
            redirect_whispercpp_logs_to = None

            def transcribe(self, audio_arr, **kw):
                return []

        with mock.patch.dict(sys.modules, _fake_pywhispercpp(FakeCppModel())):
            eng = engine.WhisperCppEngine("/m.bin", threads=2, idle_unload_seconds=60)
            eng.transcribe_samples([0.0] * 16, "")
            self.assertIsNotNone(eng._model)
            self.assertFalse(eng._unload_if_idle())      # récent : on garde
            eng._last_used -= 120                          # simule l'inactivité
            self.assertTrue(eng._unload_if_idle())        # déchargé
            self.assertIsNone(eng._model)

    def test_detect_device_parses_vulkan_and_cpu(self):
        vk = "ggml_vulkan: 0 = AMD Radeon Graphics (RADV GFX1150) (radv) | uma: 1"
        self.assertEqual(engine.WhisperCppEngine._detect_device(vk),
                         "AMD Radeon Graphics (RADV GFX1150)")
        self.assertEqual(engine.WhisperCppEngine._detect_device("whisper: no GPU found"), "CPU")
        self.assertIsNone(engine.WhisperCppEngine._detect_device("rien"))


if __name__ == "__main__":
    unittest.main()
