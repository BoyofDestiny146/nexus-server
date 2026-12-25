"""Sherpa PCM input: skip second Opus decode and temp WAV on the default path."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ASSETS = ROOT / "config" / "assets"
WAKEUP_WAV = ASSETS / "wakeup_words.wav"
BIND_WAV = ASSETS / "bind_code.wav"


def _install_import_stubs() -> None:
    """Host test runtime may lack Nexus service packages. Do not install them."""

    if "loguru" not in sys.modules:
        loguru = types.ModuleType("loguru")

        class _Logger:
            def bind(self, **kwargs):
                return self

            def info(self, *args, **kwargs):
                return None

            def debug(self, *args, **kwargs):
                return None

            def error(self, *args, **kwargs):
                return None

            def warning(self, *args, **kwargs):
                return None

        loguru.logger = _Logger()
        sys.modules["loguru"] = loguru

    if "opuslib_next" not in sys.modules:
        opus = types.ModuleType("opuslib_next")

        class OpusError(Exception):
            pass

        class Decoder:
            def __init__(self, *args, **kwargs):
                pass

            def decode(self, packet, bufsize):
                if packet == b"bad-opus":
                    raise OpusError("invalid packet")
                return packet

        opus.OpusError = OpusError
        opus.Decoder = Decoder
        sys.modules["opuslib_next"] = opus

    if "sherpa_onnx" not in sys.modules:
        sherpa = types.ModuleType("sherpa_onnx")

        class OfflineRecognizer:
            @staticmethod
            def from_whisper(**kwargs):
                rec = mock.Mock()
                rec._whisper_kwargs = kwargs
                return rec

            @staticmethod
            def from_sense_voice(**kwargs):
                rec = mock.Mock()
                rec._sense_kwargs = kwargs
                return rec

        sherpa.OfflineRecognizer = OfflineRecognizer
        sys.modules["sherpa_onnx"] = sherpa

    if "modelscope" not in sys.modules:
        modelscope = types.ModuleType("modelscope")
        hub = types.ModuleType("modelscope.hub")
        download = types.ModuleType("modelscope.hub.file_download")

        def model_file_download(**kwargs):
            raise RuntimeError("model download is disabled in tests")

        download.model_file_download = model_file_download
        sys.modules["modelscope"] = modelscope
        sys.modules["modelscope.hub"] = hub
        sys.modules["modelscope.hub.file_download"] = download

    if "config.logger" not in sys.modules:
        logger_mod = types.ModuleType("config.logger")

        def setup_logging():
            class _Logger:
                def bind(self, **kwargs):
                    return self

                def info(self, *args, **kwargs):
                    return None

                def debug(self, *args, **kwargs):
                    return None

                def error(self, *args, **kwargs):
                    return None

                def warning(self, *args, **kwargs):
                    return None

            return _Logger()

        logger_mod.setup_logging = setup_logging
        sys.modules["config.logger"] = logger_mod

    handle = types.ModuleType("core.handle")
    receive = types.ModuleType("core.handle.receiveAudioHandle")

    async def startToChat(conn, text):
        conn.started_text = text

    async def handleAudioMessage(conn, audio):
        return None

    receive.startToChat = startToChat
    receive.handleAudioMessage = handleAudioMessage
    report = types.ModuleType("core.handle.reportHandle")

    def enqueue_asr_report(conn, text, audio):
        conn.reported = (text, audio)

    report.enqueue_asr_report = enqueue_asr_report
    util = types.ModuleType("core.utils.util")

    def remove_punctuation_and_length(text):
        cleaned = "".join(ch for ch in (text or "") if ch.isalnum() or ch.isspace())
        return len(cleaned.strip()), cleaned

    util.remove_punctuation_and_length = remove_punctuation_and_length
    sys.modules.setdefault("core.handle", handle)
    sys.modules["core.handle.receiveAudioHandle"] = receive
    sys.modules["core.handle.reportHandle"] = report
    sys.modules.setdefault("core.utils", types.ModuleType("core.utils"))
    sys.modules["core.utils.util"] = util


_install_import_stubs()

from core.providers.asr.base import ASRProviderBase  # noqa: E402
from core.providers.asr.sherpa_onnx_local import (  # noqa: E402
    ASRProvider,
    _detect_whisper_model,
)


def _wav_to_mono16(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise AssertionError(f"{path} is not 16-bit")
    samples = np.frombuffer(frames, dtype=np.int16)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1).astype(np.int16)
    return samples.tobytes(), rate


def _resample_mono16(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    if src_rate == dst_rate:
        return pcm
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return b""
    duration = samples.size / float(src_rate)
    dst_count = max(1, int(round(duration * dst_rate)))
    src_x = np.linspace(0.0, 1.0, samples.size, endpoint=False)
    dst_x = np.linspace(0.0, 1.0, dst_count, endpoint=False)
    resampled = np.interp(dst_x, src_x, samples)
    return resampled.astype(np.int16).tobytes()


def _fixture_pcm_frames(path: Path, frame_bytes: int = 1920) -> list[bytes]:
    pcm, rate = _wav_to_mono16(path)
    pcm16 = _resample_mono16(pcm, rate, 16000)
    return [pcm16[i : i + frame_bytes] for i in range(0, len(pcm16), frame_bytes) if pcm16[i : i + frame_bytes]]


class FakeStream:
    def __init__(self):
        self.sample_rate = None
        self.samples = None
        self.result = types.SimpleNamespace(text="fixture transcript")

    def accept_waveform(self, sample_rate, samples):
        self.sample_rate = sample_rate
        self.samples = np.array(samples, copy=True)


class FakeModel:
    def __init__(self):
        self.streams = []
        self.decode_calls = 0

    def create_stream(self):
        stream = FakeStream()
        self.streams.append(stream)
        return stream

    def decode_stream(self, stream):
        self.decode_calls += 1


def _bare_sherpa(tmpdir: str, delete_audio_file: bool = True) -> ASRProvider:
    provider = ASRProvider.__new__(ASRProvider)
    ASRProviderBase.__init__(provider)
    provider.model = FakeModel()
    provider.output_dir = tmpdir
    provider.delete_audio_file = delete_audio_file
    provider.language = "en"
    provider.accepts_decoded_pcm = True
    provider.interface_type = None
    return provider


class SherpaPcmInputTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_existing_sherpa_opus_path_decodes_once_and_skips_wav(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=True)
        frames = _fixture_pcm_frames(WAKEUP_WAV)
        decode_calls = {"n": 0}
        original = provider.decode_opus

        def wrapped(opus_data):
            decode_calls["n"] += 1
            return original(opus_data)

        provider.decode_opus = wrapped
        text, file_path = asyncio.run(
            provider.speech_to_text(frames, "session-opus", "opus")
        )
        self.assertEqual(text, "fixture transcript")
        self.assertIsNone(file_path)
        self.assertEqual(decode_calls["n"], 1)
        self.assertEqual(provider.model.decode_calls, 1)
        self.assertEqual(provider.model.streams[0].sample_rate, 16000)
        self.assertEqual(list(Path(self.tmpdir).glob("*.wav")), [])

    def test_pcm_input_does_not_decode_opus(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=True)
        frames = _fixture_pcm_frames(BIND_WAV)

        def boom(_opus_data):
            raise AssertionError("PCM input must not decode Opus")

        provider.decode_opus = boom
        text, file_path = asyncio.run(
            provider.speech_to_text(frames, "session-pcm", "pcm")
        )
        self.assertEqual(text, "fixture transcript")
        self.assertIsNone(file_path)
        expected, rate = provider.pcm_frames_to_samples(frames)
        self.assertEqual(rate, 16000)
        np.testing.assert_array_equal(provider.model.streams[0].samples, expected)
        self.assertEqual(list(Path(self.tmpdir).glob("*.wav")), [])

    def test_pcm_waveform_matches_previous_wav_roundtrip(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=True)
        frames = _fixture_pcm_frames(WAKEUP_WAV)
        wav_path = provider.save_audio_to_file(frames, "equiv")
        wav_samples, wav_rate = provider.read_wave(wav_path)
        pcm_samples, pcm_rate = provider.pcm_frames_to_samples(frames)
        self.assertEqual(wav_rate, 16000)
        self.assertEqual(pcm_rate, 16000)
        np.testing.assert_array_equal(pcm_samples, wav_samples)
        os.remove(wav_path)

        asyncio.run(provider.speech_to_text(frames, "equiv-run", "pcm"))
        np.testing.assert_array_equal(provider.model.streams[0].samples, wav_samples)
        self.assertEqual(provider.model.streams[0].sample_rate, 16000)

    def test_empty_or_invalid_audio_returns_empty_text(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=True)
        text, path = asyncio.run(provider.speech_to_text([], "empty", "pcm"))
        self.assertEqual(text, "")
        self.assertIsNone(path)
        self.assertEqual(provider.model.decode_calls, 0)

        text, path = asyncio.run(provider.speech_to_text([b""], "empty-frame", "pcm"))
        self.assertEqual(text, "")
        self.assertEqual(provider.model.decode_calls, 0)

        text, path = asyncio.run(
            provider.speech_to_text([b"bad-opus"], "invalid-opus", "opus")
        )
        self.assertEqual(text, "")
        self.assertEqual(provider.model.decode_calls, 0)

        odd = _fixture_pcm_frames(WAKEUP_WAV)[0] + b"\x00"
        samples, rate = provider.pcm_frames_to_samples([odd])
        self.assertEqual(rate, 16000)
        self.assertEqual(samples.size, len(odd[:-1]) // 2)

    def test_whisper_detection_and_loader_kwargs_unchanged(self):
        model_dir = Path(self.tmpdir) / "whisper"
        model_dir.mkdir()
        encoder = model_dir / "base.en-encoder.int8.onnx"
        decoder = model_dir / "base.en-decoder.int8.onnx"
        tokens = model_dir / "base.en-tokens.txt"
        encoder.write_bytes(b"enc")
        decoder.write_bytes(b"dec")
        tokens.write_text("tok")
        detected = _detect_whisper_model(str(model_dir))
        self.assertIsNotNone(detected)
        self.assertEqual(detected["encoder"], str(encoder))
        self.assertEqual(detected["decoder"], str(decoder))
        self.assertEqual(detected["tokens"], str(tokens))

        captured = {}

        def fake_from_whisper(**kwargs):
            captured.update(kwargs)
            return FakeModel()

        with mock.patch(
            "core.providers.asr.sherpa_onnx_local.sherpa_onnx.OfflineRecognizer.from_whisper",
            side_effect=fake_from_whisper,
        ):
            provider = ASRProvider(
                {
                    "model_dir": str(model_dir),
                    "output_dir": str(Path(self.tmpdir) / "out"),
                    "language": "en",
                },
                delete_audio_file=True,
            )
        self.assertTrue(provider.accepts_decoded_pcm)
        self.assertEqual(captured["language"], "en")
        self.assertEqual(captured["task"], "transcribe")
        self.assertEqual(captured["num_threads"], 2)
        self.assertEqual(captured["decoding_method"], "greedy_search")
        self.assertEqual(captured["encoder"], str(encoder))
        self.assertEqual(captured["decoder"], str(decoder))
        self.assertEqual(captured["tokens"], str(tokens))

    def test_handle_voice_stop_feeds_sherpa_decoded_pcm(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=True)
        frames = _fixture_pcm_frames(WAKEUP_WAV)
        captured = {}

        async def fake_speech(audio, session_id, audio_format="opus"):
            captured["audio"] = audio
            captured["session_id"] = session_id
            captured["format"] = audio_format
            return "hello there", None

        provider.speech_to_text = fake_speech
        provider.decode_opus = lambda opus_data: frames

        conn = types.SimpleNamespace(
            audio_format="opus",
            session_id="sess-1",
            voiceprint_provider=None,
        )
        asyncio.run(provider.handle_voice_stop(conn, [b"opus-packet"] * 16))
        self.assertEqual(captured["format"], "pcm")
        self.assertEqual(captured["audio"], frames)
        self.assertEqual(captured["session_id"], "sess-1")
        self.assertEqual(conn.started_text, "hello there")

    def test_other_asr_provider_still_receives_original_packets(self):
        class OtherASR(ASRProviderBase):
            async def speech_to_text(self, opus_data, session_id, audio_format="opus"):
                self.seen = (opus_data, session_id, audio_format)
                return "other", None

        provider = OtherASR()
        packets = [b"opus-packet"] * 16
        provider.decode_opus = lambda opus_data: [b"\x00\x00"]
        conn = types.SimpleNamespace(
            audio_format="opus",
            session_id="sess-other",
            voiceprint_provider=None,
        )
        asyncio.run(provider.handle_voice_stop(conn, packets))
        self.assertEqual(provider.seen[0], packets)
        self.assertEqual(provider.seen[2], "opus")

    def test_debug_wav_kept_only_when_delete_audio_false(self):
        provider = _bare_sherpa(self.tmpdir, delete_audio_file=False)
        frames = _fixture_pcm_frames(WAKEUP_WAV)
        text, file_path = asyncio.run(
            provider.speech_to_text(frames, "debug-session", "pcm")
        )
        self.assertEqual(text, "fixture transcript")
        self.assertIsNotNone(file_path)
        self.assertTrue(os.path.exists(file_path))
        self.assertIn("debug-session", os.path.basename(file_path))


if __name__ == "__main__":
    unittest.main()
