#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  #
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

import gc
import importlib.util
import io
import threading
import time
import wave
from pathlib import Path

import av
import numpy as np

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from config.settings import settings
from services.voice.tts_text import prepare_tts_text


class VoiceProviderUnavailable(RuntimeError):
    """Провайдер распознавания/синтеза речи выключен или не готов."""


class _CachedVoiceProvider:
    """Общая ленивая загрузка и выгрузка модели по простою."""

    name = ''
    _model = None
    _load_lock = threading.Lock()
    _run_lock = threading.Lock()
    _last_used = 0.0

    @classmethod
    def _idle_ttl_seconds(cls) -> int:
        raise NotImplementedError

    @classmethod
    def is_loaded(cls) -> bool:
        return cls._model is not None

    @classmethod
    def _touch(cls) -> None:
        cls._last_used = time.monotonic()

    @classmethod
    def _ensure_model(cls, loader):
        if cls._model is not None:
            return cls._model
        with cls._load_lock:
            if cls._model is None:
                cls._model = loader()
            return cls._model

    @classmethod
    def unload_if_idle(cls) -> bool:
        ttl = max(0, int(cls._idle_ttl_seconds() or 0))
        if ttl <= 0 or cls._model is None:
            return False
        if time.monotonic() - cls._last_used < ttl:
            return False
        with cls._run_lock:
            if cls._model is None:
                return False
            if time.monotonic() - cls._last_used < ttl:
                return False
            cls._model = None
        gc.collect()
        Logger.info(
            f'{cls.name}: model unloaded after {ttl}s idle',
            LoggerType.SERVICES,
        )
        return True


class FasterWhisperSTT(_CachedVoiceProvider):
    """Локальное распознавание речи (faster-whisper, CPU по умолчанию)."""

    name = 'faster_whisper'
    _model = None
    _load_lock = threading.Lock()
    _run_lock = threading.Lock()
    _last_used = 0.0

    @classmethod
    def _idle_ttl_seconds(cls) -> int:
        return settings.VOICE_STT_IDLE_TTL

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
    def _create_model(cls):
        if not settings.VOICE_STT_ENABLED:
            raise VoiceProviderUnavailable('STT is disabled (VOICE_STT_ENABLED=false)')
        if not cls.model_prepared():
            raise VoiceProviderUnavailable(
                'STT model is not prepared: download the model into '
                f'{settings.VOICE_STT_DOWNLOAD_ROOT}'
            )
        try:
            if importlib.util.find_spec('faster_whisper') is None:
                raise VoiceProviderUnavailable('faster-whisper is not installed')
            from faster_whisper import WhisperModel
        except VoiceProviderUnavailable:
            raise
        except Exception as e:
            raise VoiceProviderUnavailable(f'faster-whisper is not installed: {e}')
        try:
            model = WhisperModel(
                settings.VOICE_STT_MODEL,
                device=settings.VOICE_STT_DEVICE,
                compute_type=settings.VOICE_STT_COMPUTE_TYPE,
                download_root=settings.VOICE_STT_DOWNLOAD_ROOT,
                cpu_threads=max(1, int(settings.VOICE_STT_CPU_THREADS)),
            )
        except Exception as e:
            raise VoiceProviderUnavailable(f'STT model failed to load: {e}')
        try:
            segments, _info = model.transcribe(
                np.zeros(1600, dtype=np.float32),
                language=settings.VOICE_STT_LANGUAGE or None,
                vad_filter=False,
                beam_size=1,
                condition_on_previous_text=False,
            )
            for _segment in segments:
                pass
        except Exception as e:
            Logger.warn(f'STT warmup failed: {e}', LoggerType.SERVICES)
        return model

    @classmethod
    def _load(cls):
        return cls._ensure_model(cls._create_model)

    @classmethod
    def status(cls) -> tuple[bool, str | None]:
        if not settings.VOICE_STT_ENABLED:
            return False, 'STT is disabled'
        if not cls.model_prepared():
            return False, 'STT model is not prepared'
        try:
            if importlib.util.find_spec('faster_whisper') is None:
                return False, 'faster-whisper is not installed'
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
        cls._touch()
        samples = cls.decode_audio(audio)
        if samples.size == 0:
            raise ValueError('Audio is empty')
        with cls._run_lock:
            cls._touch()
            model = cls._load()
            try:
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
            cls._touch()
        return text, cls.name


class PiperTTS(_CachedVoiceProvider):
    """Локальный синтез речи Piper (WAV)."""

    name = 'piper'
    _model = None
    _load_lock = threading.Lock()
    _run_lock = threading.Lock()
    _last_used = 0.0

    @classmethod
    def _idle_ttl_seconds(cls) -> int:
        return settings.VOICE_TTS_IDLE_TTL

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
    def _create_voice(cls):
        if not settings.VOICE_TTS_ENABLED:
            raise VoiceProviderUnavailable('TTS is disabled (VOICE_TTS_ENABLED=false)')
        if not cls.model_prepared():
            raise VoiceProviderUnavailable(
                'TTS voice is not prepared: check VOICE_TTS_MODEL_PATH and config .json'
            )
        try:
            if importlib.util.find_spec('piper_tts') is None:
                raise VoiceProviderUnavailable('piper-tts is not installed')
            from piper_tts import PiperVoice, SynthesisConfig
        except VoiceProviderUnavailable:
            raise
        except Exception as e:
            raise VoiceProviderUnavailable(f'piper-tts is not installed: {e}')
        try:
            voice = PiperVoice.load(
                str(cls._model_path()),
                config_path=str(cls._config_path()),
            )
        except Exception as e:
            raise VoiceProviderUnavailable(f'TTS voice failed to load: {e}')
        try:
            warmup_text = prepare_tts_text('a', settings.VOICE_TTS_LANGUAGE) or 'a'
            buffer = io.BytesIO()
            with wave.open(buffer, 'wb') as wav_file:
                voice.synthesize_wav(
                    warmup_text,
                    wav_file,
                    syn_config=SynthesisConfig(
                        length_scale=float(settings.VOICE_TTS_LENGTH_SCALE),
                        volume=float(settings.VOICE_TTS_VOLUME),
                    ),
                    set_wav_format=True,
                )
        except Exception as e:
            Logger.warn(f'TTS warmup failed: {e}', LoggerType.SERVICES)
        return voice

    @classmethod
    def _load(cls):
        return cls._ensure_model(cls._create_voice)

    @classmethod
    def status(cls) -> tuple[bool, str | None]:
        if not settings.VOICE_TTS_ENABLED:
            return False, 'TTS is disabled'
        if not cls.model_prepared():
            return False, 'TTS voice is not prepared'
        try:
            if importlib.util.find_spec('piper_tts') is None:
                return False, 'piper-tts is not installed'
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
        cls._touch()
        with cls._run_lock:
            cls._touch()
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
                with wave.open(buffer, 'wb') as wav_file:
                    voice.synthesize_wav(
                        speech_text, wav_file,
                        syn_config=syn_config, set_wav_format=True,
                    )
                cls._touch()
                return buffer.getvalue(), 'audio/wav'
            except Exception as e:
                raise RuntimeError(f'TTS failed: {e}')


_REAPER_INTERVAL = 15.0
_REAPER_STOP = threading.Event()
_REAPER_THREAD: threading.Thread | None = None


def _voice_model_reaper_loop() -> None:
    while not _REAPER_STOP.wait(_REAPER_INTERVAL):
        for provider in (FasterWhisperSTT, PiperTTS):
            try:
                provider.unload_if_idle()
            except Exception as e:
                Logger.warn(
                    f'{provider.name}: idle unload failed: {e}',
                    LoggerType.SERVICES,
                )


def start_voice_model_reaper() -> None:
    global _REAPER_THREAD
    if _REAPER_THREAD is not None and _REAPER_THREAD.is_alive():
        return
    _REAPER_STOP.clear()
    _REAPER_THREAD = threading.Thread(
        target=_voice_model_reaper_loop,
        name='voice-model-reaper',
        daemon=True,
    )
    _REAPER_THREAD.start()


def stop_voice_model_reaper() -> None:
    global _REAPER_THREAD
    _REAPER_STOP.set()
    thread = _REAPER_THREAD
    if thread is not None and thread.is_alive():
        thread.join(timeout=5.0)
    _REAPER_THREAD = None
