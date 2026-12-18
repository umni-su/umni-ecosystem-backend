#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

import io
import threading
import wave
from pathlib import Path

import av
import numpy as np

from config.settings import settings
from services.voice.tts_text import prepare_tts_text


class VoiceProviderUnavailable(RuntimeError):
    """Провайдер распознавания/синтеза речи выключен или не готов."""


class FasterWhisperSTT:
    """Локальное распознавание речи (faster-whisper, CPU по умолчанию)."""

    name = 'faster_whisper'
    _model = None
    _load_lock = threading.Lock()
    _run_lock = threading.Lock()

    @classmethod
    def _model_root(cls) -> Path:
        return Path(settings.VOICE_STT_DOWNLOAD_ROOT)

    @classmethod
    def model_prepared(cls) -> bool:
        model = Path(settings.VOICE_STT_MODEL)
        if model.exists():
            return True
        root = cls._model_root()
        if not root.exists():
            return False
        return any(root.rglob('model.bin'))

    @classmethod
    def _load(cls):
        if cls._model is not None:
            return cls._model
        with cls._load_lock:
            if cls._model is not None:
                return cls._model
            if not settings.VOICE_STT_ENABLED:
                raise VoiceProviderUnavailable('STT is disabled (VOICE_STT_ENABLED=false)')
            if not cls.model_prepared():
                raise VoiceProviderUnavailable(
                    'STT model is not prepared: download the model into '
                    f'{settings.VOICE_STT_DOWNLOAD_ROOT}'
                )
            try:
                from faster_whisper import WhisperModel
            except Exception as e:
                raise VoiceProviderUnavailable(f'faster-whisper is not installed: {e}')
            try:
                cls._model = WhisperModel(
                    settings.VOICE_STT_MODEL,
                    device=settings.VOICE_STT_DEVICE,
                    compute_type=settings.VOICE_STT_COMPUTE_TYPE,
                    download_root=settings.VOICE_STT_DOWNLOAD_ROOT,
                    cpu_threads=max(1, int(settings.VOICE_STT_CPU_THREADS)),
                )
            except Exception as e:
                raise VoiceProviderUnavailable(f'STT model failed to load: {e}')
            return cls._model

    @classmethod
    def status(cls) -> tuple[bool, str | None]:
        if not settings.VOICE_STT_ENABLED:
            return False, 'STT is disabled'
        if not cls.model_prepared():
            return False, 'STT model is not prepared'
        try:
            cls._load()
        except Exception as e:
            return False, str(e)
        return True, None

    @staticmethod
    def decode_audio(data: bytes) -> np.ndarray:
        """Декодирует WebM/Opus, OGG, WAV и т.п. в 16 кГц mono float32.

        faster-whisper 1.2.1 вызывает av.open(metadata_errors=...), а PyAV 19
        этот аргумент уже не принимает. Поэтому декодируем сами тем же PyAV.
        """
        try:
            with av.open(io.BytesIO(data), mode='r') as container:
                stream = next((item for item in container.streams if item.type == 'audio'), None)
                if stream is None:
                    raise ValueError('Audio stream not found')
                resampler = av.AudioResampler(format='flt', layout='mono', rate=16000)
                chunks = []
                for frame in container.decode(stream):
                    for out in resampler.resample(frame):
                        chunks.append(out.to_ndarray().reshape(-1))
                for out in resampler.resample(None):
                    chunks.append(out.to_ndarray().reshape(-1))
        except Exception:
            raise ValueError('Unable to decode audio')

        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32)

    @classmethod
    def transcribe(cls, audio: bytes) -> tuple[str, str]:
        if not audio:
            raise ValueError('Audio is empty')
        model = cls._load()
        samples = cls.decode_audio(audio)
        if samples.size == 0:
            raise ValueError('Audio is empty')
        try:
            with cls._run_lock:
                segments, _info = model.transcribe(
                    samples,
                    language=settings.VOICE_STT_LANGUAGE or None,
                    vad_filter=settings.VOICE_STT_VAD_FILTER,
                    beam_size=max(1, int(settings.VOICE_STT_BEAM_SIZE)),
                    condition_on_previous_text=False,
                )
                text = ' '.join(segment.text.strip() for segment in segments).strip()
        except Exception as e:
            raise RuntimeError(f'STT failed: {e}')
        return text, cls.name


class PiperTTS:
    """Локальный синтез речи Piper (WAV)."""

    name = 'piper'
    _voice = None
    _load_lock = threading.Lock()
    _run_lock = threading.Lock()

    @classmethod
    def _model_path(cls) -> Path:
        return Path(settings.VOICE_TTS_MODEL_PATH)

    @classmethod
    def _config_path(cls) -> Path:
        if settings.VOICE_TTS_CONFIG_PATH:
            return Path(settings.VOICE_TTS_CONFIG_PATH)
        model = cls._model_path()
        return Path(str(model) + '.json')

    @classmethod
    def model_prepared(cls) -> bool:
        return cls._model_path().is_file() and cls._config_path().is_file()

    @classmethod
    def _load(cls):
        if cls._voice is not None:
            return cls._voice
        with cls._load_lock:
            if cls._voice is not None:
                return cls._voice
            if not settings.VOICE_TTS_ENABLED:
                raise VoiceProviderUnavailable('TTS is disabled (VOICE_TTS_ENABLED=false)')
            if not cls.model_prepared():
                raise VoiceProviderUnavailable(
                    'TTS voice is not prepared: check VOICE_TTS_MODEL_PATH and config .json'
                )
            try:
                from piper_tts import PiperVoice
            except Exception as e:
                raise VoiceProviderUnavailable(f'piper-tts is not installed: {e}')
            try:
                cls._voice = PiperVoice.load(
                    str(cls._model_path()),
                    config_path=str(cls._config_path()),
                )
            except Exception as e:
                raise VoiceProviderUnavailable(f'TTS voice failed to load: {e}')
            return cls._voice

    @classmethod
    def status(cls) -> tuple[bool, str | None]:
        if not settings.VOICE_TTS_ENABLED:
            return False, 'TTS is disabled'
        if not cls.model_prepared():
            return False, 'TTS voice is not prepared'
        try:
            cls._load()
        except Exception as e:
            return False, str(e)
        return True, None

    @classmethod
    def synthesize(cls, text: str, fmt: str = 'wav') -> tuple[bytes, str]:
        text = (text or '').strip()
        if not text:
            raise ValueError('Text is empty')
        if fmt.lower() != 'wav':
            raise ValueError('Only wav output is supported')
        voice = cls._load()
        try:
            from piper_tts import SynthesisConfig
            speech_text = prepare_tts_text(
                text, settings.VOICE_TTS_LANGUAGE
            ) or text
            syn_config = SynthesisConfig(
                length_scale=float(settings.VOICE_TTS_LENGTH_SCALE),
                volume=float(settings.VOICE_TTS_VOLUME),
            )
            buffer = io.BytesIO()
            with cls._run_lock:
                with wave.open(buffer, 'wb') as wav_file:
                    voice.synthesize_wav(
                        speech_text, wav_file,
                        syn_config=syn_config, set_wav_format=True,
                    )
            return buffer.getvalue(), 'audio/wav'
        except Exception as e:
            raise RuntimeError(f'TTS failed: {e}')
