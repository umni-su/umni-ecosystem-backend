# Голосовой API «Присутствия»

Контракт для `umni-uni-tool` и будущих голосовых сателлитов.  
Все методы требуют права `presence:voice` (суперпользователь имеет его автоматически).

Серверные провайдеры:

- **STT** — локальный `faster-whisper` (по умолчанию `small`, CPU, `int8`, язык `ru`);
- **TTS** — локальный `Piper` (по умолчанию голос `ru_RU-dmitri-medium`, WAV);
- **интенты** — детерминированные правила без LLM.

## Настройки окружения

`env_config/.env` (шаблон — `env_config/.env.template`):

```env
VOICE_STT_ENABLED=true
VOICE_STT_MODEL=small
VOICE_STT_DEVICE=cpu
VOICE_STT_COMPUTE_TYPE=int8
VOICE_STT_LANGUAGE=ru
VOICE_STT_DOWNLOAD_ROOT=storage/models/voice/faster-whisper
VOICE_STT_CPU_THREADS=4
VOICE_STT_BEAM_SIZE=1
VOICE_STT_VAD_FILTER=true

VOICE_TTS_ENABLED=true
VOICE_TTS_MODEL_PATH=storage/models/voice/piper/ru_RU-dmitri-medium.onnx
# необязательно: по умолчанию берётся <model>.onnx.json
# VOICE_TTS_CONFIG_PATH=storage/models/voice/piper/ru_RU-dmitri-medium.onnx.json
VOICE_TTS_LENGTH_SCALE=1.0
VOICE_TTS_VOLUME=1.0
```

Модели лежат в `storage/models/voice/` (каталог `storage` в `.gitignore`) и в
репозиторий не попадают. Провайдер считается доступным, только если он включён
и файлы модели подготовлены; иначе `/voice/status` вернёт `available: false`, а
аудиометоды — `503`.

### Подготовка моделей

STT (`small`, около 460 МБ, скачивается из HuggingFace):

```powershell
.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8', download_root='storage/models/voice/faster-whisper', cpu_threads=4)"
```

TTS (Piper, русский голос `ru_RU-dmitri-medium`, лицензия голоса CC0):

```powershell
.\.venv\Scripts\python.exe -m piper.download_voices --download-dir storage/models/voice/piper ru_RU-dmitri-medium
```

Проверка TTS вручную:

```powershell
.\.venv\Scripts\python.exe -m piper -m storage/models/voice/piper/ru_RU-dmitri-medium.onnx -f speech.wav "Здравствуйте, Анна, проходите"
```

В Docker каталог `storage/models` нужно примонтировать в `/app/storage` (или
положить модели в образ). `libgomp1` уже добавлен в runtime-образ.

## Статус

`GET /api/voice/status`

```json
{
  "language": "ru",
  "stt": {"available": true, "provider": "faster_whisper", "detail": null},
  "tts": {"available": true, "provider": "piper", "detail": null},
  "interpretation": {
    "available": true,
    "provider": "builtin_rules",
    "intents": ["presence.summary", "presence.quiet", "presence.observe", "voice.help", "unknown"]
  },
  "voice_control": {
    "ptt_default": true,
    "wake_word_required": false,
    "raw_audio_retention": false,
    "security_factor": false
  }
}
```

Первый вызов `/status` (или первый запрос) загружает модели в память: STT
`small` на CPU — несколько секунд, Piper — меньше секунды. Дальше модели
остаются в памяти процесса. Если провайдер выключен или модель не подготовлена,
`available` будет `false`, а `detail` объяснит причину.

## Текстовая интерпретация

`POST /api/voice/interpret`

```json
{"text": "Что на входе?", "zone_id": null}
```

Возвращает намерение, уверенность, зону, аргументы и готовый ответ, **не выполняя действий**:

```json
{
  "text": "Что на входе?",
  "intent": "presence.summary",
  "confidence": 0.9,
  "zone_id": 1,
  "args": {"zone_id": 1},
  "reply": "«Вход»: режим «наблюдение», компоненты не добавлены, правил нет"
}
```

| Интент | Примеры фраз | Действие в `/command` |
|---|---|---|
| `presence.summary` | «что происходит», «что на входе», «обстановка» | только читает сводку зоны/зон |
| `presence.quiet` | «тихий режим», «не беспокоить» | переводит указанную зону в `quiet` |
| `presence.observe` | «обычный режим», «верни наблюдение» | переводит зону в `observe` |
| `voice.help` | «что ты умеешь», «помощь» | подсказка |
| `unknown` | всё остальное | ничего не делает |

Зона берётся из `zone_id` или ищется по названию в тексте. Если зону не удалось
определить для команды режима, `/command` ничего не меняет и просит уточнить
зону. Режим `assist` голосом включить нельзя.

`POST /api/voice/command`

```json
{"text": "Тихий режим на входе"}
```

Возвращает то же, что `/interpret`, плюс `executed` и `action` (`summary`,
`set_mode`, `needs_zone`, `zone_not_found`, `none`).

Голос **не является фактором доступа** и не управляет реле напрямую.

## Аудио

### `POST /api/voice/transcribe`

`multipart/form-data`, поле `audio` (до 10 МБ, `audio/*`, `application/octet-stream`
или `video/webm`). Поддерживаются WebM/Opus (формат `MediaRecorder` в tool), OGG,
WAV и другие контейнеры, декодируемые PyAV. Аудио декодируется в 16 кГц mono
float32 и передаётся в faster-whisper с `vad_filter`.

Успешный ответ:

```json
{"text": "Что происходит на входе?", "provider": "faster_whisper", "language": "ru"}
```

Ошибки: `400` — пустое/битое аудио, `413` — больше 10 МБ, `415` — неподходящий
тип, `503` — STT выключен или модель не подготовлена, `500` — сбой инференса.

### `POST /api/voice/synthesize`

```json
{"text": "Здравствуйте, Анна, проходите", "format": "wav"}
```

Успешный ответ — `audio/wav` (байты RIFF WAV). Сейчас поддерживается только
`wav`; другой `format` вернёт `400`. `503` — TTS выключен или голос не
подготовлен.

## Модели и лицензии

- `faster-whisper` — MIT; модель `small` (Systran/faster-whisper-small) —
  MIT/Whisper.
- `piper-tts` — MIT; голос `ru_RU-dmitri-medium` — CC0 (по MODEL_CARD).
  Другие голоса могут иметь иные условия — проверяйте карточку голоса.
- Для коммерческого использования проверьте лицензии выбранных моделей/голосов.

## Ограничения текущей версии

- STT и TTS работают локально на CPU; GPU (`VOICE_STT_DEVICE=cuda` и др.) не
  проверялся и требует CUDA-совместимой сборки CTranslate2.
- Инференс STT и синтез TTS сериализуются блокировками (один запрос за раз).
- LLM не используется; интенты детерминированные.
- Сырое аудио не сохраняется на сервере.

## Для `umni-uni-tool`

- PTT включается, когда `/status` возвращает `stt.available: true`; озвучка —
  при `tts.available: true`. Клиент уже готов, обновление не требуется.
- При `503` tool показывает `detail` и остаётся на текстовом вводе.
- При ошибке аудио (`400`) или сессии (`401`) tool показывает сообщение и
  предлагает повторить запись/войти заново.
