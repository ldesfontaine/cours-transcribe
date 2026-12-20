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
from cours_transcribe.config import AVAILABLE_MODELS, DEFAULT_MODEL, PARAKEET_MODEL


def write_wav(path, seconds=2, rate=16000):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * rate * seconds)


class ConfigTests(unittest.TestCase):
    def test_parakeet_is_default_and_whisper_kept(self):
        self.assertEqual(DEFAULT_MODEL, PARAKEET_MODEL)
        self.assertEqual(set(AVAILABLE_MODELS), {PARAKEET_MODEL, "small", "medium", "large-v3-turbo"})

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


class WhisperCppEngineTests(unittest.TestCase):
    def test_transcribe_samples_converts_centiseconds(self):
        class FakeCppModel:
            def transcribe(self, audio, **kw):
                self.kw = kw
                return [SimpleNamespace(t0=0, t1=150, text="bonjour"),
                        SimpleNamespace(t0=150, t1=320, text="le monde")]

        fake_model = FakeCppModel()
        fake_mod = types.ModuleType("pywhispercpp.model")
        fake_mod.Model = lambda *a, **kw: fake_model
        with mock.patch.dict(sys.modules, {
            "pywhispercpp": types.ModuleType("pywhispercpp"),
            "pywhispercpp.model": fake_mod,
        }):
            eng = engine.WhisperCppEngine("/m.bin", threads=4)
            segs = eng.transcribe_samples([0.0] * 16000, "vocab")
        self.assertEqual([(s.start, s.end, s.text) for s in segs],
                         [(0.0, 1.5, "bonjour"), (1.5, 3.2, "le monde")])
        self.assertEqual(fake_model.kw["language"], "fr")
        self.assertEqual(fake_model.kw["initial_prompt"], "vocab")

    def test_routing_sends_large_v3_turbo_to_whisper_cpp(self):
        router = engine.RoutingEngine(2, "/m.bin")
        router._parakeet = mock.Mock()
        router._whisper = mock.Mock()
        router._whisper_cpp = mock.Mock()
        router.transcribe_samples("large-v3-turbo", [0.0], "p")
        router.transcribe_samples(PARAKEET_MODEL, [0.0], "p")
        router._whisper_cpp.transcribe_samples.assert_called_once_with([0.0], "p")
        router._parakeet.transcribe_samples.assert_called_once_with([0.0], "p")
        router._whisper.transcribe_samples.assert_not_called()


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


class ParakeetEngineTests(unittest.TestCase):
    def test_transcribe_offsets_segments_and_converts(self):
        loaded = {}

        class FakeAsr:
            def recognize(self, samples, sample_rate):
                yield SimpleNamespace(start=1.0, end=2.0, text=f"w{len(samples)}")

        fake_onnx = types.ModuleType("onnx_asr")
        fake_model = mock.Mock()
        fake_model.with_vad.return_value = FakeAsr()
        fake_onnx.load_model = lambda name, **kw: loaded.update(name=name, **kw) or fake_model
        fake_onnx.load_vad = lambda name: name

        def fake_convert(src, dst):
            write_wav(dst, seconds=4)

        progress = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(sys.modules, {"onnx_asr": fake_onnx}), \
                mock.patch.object(engine, "convert_to_wav", fake_convert), \
                mock.patch.object(engine, "iter_windows", lambda p, s: iter([(0.0, [0] * 3), (600.0, [0] * 5)])):
            result = engine.ParakeetEngine().transcribe(
                Path(d) / "in.webm", PARAKEET_MODEL, "ignoré", lambda *a: progress.append(a)
            )
        self.assertEqual(loaded, {"name": "nemo-parakeet-tdt-0.6b-v3", "quantization": "int8"})
        self.assertEqual([(s.start, s.text) for s in result.segments], [(1.0, "w3"), (601.0, "w5")])
        self.assertEqual(result.duration, 4.0)
        self.assertEqual(progress[-1], (602.0, 4.0))


class WhisperEngineTests(unittest.TestCase):
    def test_initial_prompt_and_params_passed(self):
        calls = {}

        class FakeModel:
            def __init__(self, name, **kw):
                calls["init"] = (name, kw)

            def transcribe(self, path, **kw):
                calls["transcribe"] = kw
                return iter([SimpleNamespace(start=0, end=1, text="a")]), SimpleNamespace(duration=10)

        fake_fw = types.ModuleType("faster_whisper")
        fake_fw.WhisperModel = FakeModel
        with mock.patch.dict(sys.modules, {"faster_whisper": fake_fw}):
            result = engine.WhisperEngine(4).transcribe("x.webm", "small", "Vocab", lambda *a: None)
        self.assertEqual(calls["init"], ("small", {"device": "cpu", "compute_type": "int8", "cpu_threads": 4}))
        self.assertEqual(calls["transcribe"]["initial_prompt"], "Vocab")
        self.assertEqual(calls["transcribe"]["language"], "fr")
        self.assertEqual(result.duration, 10)


class RoutingTests(unittest.TestCase):
    def test_routes_by_model(self):
        router = engine.RoutingEngine(2)
        router._parakeet, router._whisper = mock.Mock(), mock.Mock()
        router.transcribe("a", PARAKEET_MODEL, "p", None)
        router.transcribe("a", "medium", "p", None)
        router._parakeet.transcribe.assert_called_once()
        router._whisper.transcribe.assert_called_once_with("a", "medium", "p", None)


if __name__ == "__main__":
    unittest.main()
