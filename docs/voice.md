# Голосовой API «Присутствия»

Контракт для `umni-uni-tool` и будущих голосовых сателлитов.  
Все методы требуют права `presence:voice` (суперпользователь имеет его автоматически).

Серверные провайдеры:

- **STT** — локальный `faster-whisper` (по умолчанию `small`, CPU, `int8`, язык `ru`);
- **TTS** — локальный `Piper` (по умолчанию голос `ru_RU-dmitri-medium`, WAV;
  подготовка текста по JSON-профилю `VOICE_TTS_LANGUAGE`);
- **интенты** — детерминированные правила без LLM; фразы и синонимы зон
  хранятся в БД, предустановленный набор можно дополнять и отключать через API
  и веб-интерфейс;
- **управление устройствами** — интенты `state`, `on`, `off` находят
  управляемые устройства зоны (или по названию) и передают `on/off` в
  интеграцию через `device_manager` → плагин `set_sensor_value`;
- **показания датчиков** — интент `sensor.state` читает температуру, влажность,
  давление, CO₂, освещённость, заряд и другие значения датчиков зоны/устройства;
- **камеры и движение** — интент `camera.state` (read-only) показывает статус
  привязанных камер/ROI и последнее событие движения из `camera_events`;
  `presence.summary` дополняется временем последнего движения или активностью.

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
# выгрузить модель после простоя, сек (0 — не выгружать)
VOICE_STT_IDLE_TTL=600

VOICE_TTS_ENABLED=true
VOICE_TTS_LANGUAGE=ru
VOICE_TTS_MODEL_PATH=storage/models/voice/piper/ru_RU-dmitri-medium.onnx
# необязательно: по умолчанию берётся <model>.onnx.json
# VOICE_TTS_CONFIG_PATH=storage/models/voice/piper/ru_RU-dmitri-medium.onnx.json
VOICE_TTS_LENGTH_SCALE=1.0
VOICE_TTS_VOLUME=1.0
VOICE_TTS_IDLE_TTL=1800
```

Модели лежат в `storage/models/voice/` (каталог `storage` в `.gitignore`) и в
репозиторий не попадают. Провайдер считается доступным, только если он включён
и файлы модели подготовлены; иначе `/voice/status` вернёт `available: false`, а
аудиометоды — `503`. Модели загружаются лениво при первом `transcribe` /
`synthesize`, прогреваются коротким прогоном и выгружаются фоновым
reaper'ом после `VOICE_STT_IDLE_TTL` / `VOICE_TTS_IDLE_TTL` секунд простоя
(проверка раз в ~15 секунд; `0` отключает выгрузку).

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
  "stt": {"available": true, "loaded": false, "provider": "faster_whisper", "detail": null},
  "tts": {"available": true, "loaded": false, "provider": "piper", "detail": null},
  "interpretation": {
    "available": true,
    "provider": "builtin_rules",
    "intents": [
      "presence.summary", "presence.quiet", "presence.observe",
      "device.state", "device.on", "device.off", "sensor.state",
      "camera.state", "voice.help", "unknown"
    ]
  },
  "voice_control": {
    "ptt_default": true,
    "wake_word_required": false,
    "raw_audio_retention": false,
    "security_factor": false
  }
}
```

`/status` не загружает модели: он проверяет только настройки, наличие файлов и
пакетов. Поле `loaded` показывает, загружена ли модель в память сейчас. Первый
`transcribe` / `synthesize` загружает и прогревает модель (STT `small` на CPU —
несколько секунд, Piper — меньше секунды); после `VOICE_STT_IDLE_TTL` /
`VOICE_TTS_IDLE_TTL` секунд без запросов reaper выгружает её и память
освобождается. Если провайдер выключен, модель не подготовлена или пакет не
установлен, `available` будет `false`, а `detail` объяснит причину.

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
| `device.state` | «состояние», «что включено в зале», «что с устройствами» | читает состояние управляемых устройств (`action: "state"`, `executed: false`) |
| `device.on` | «включи в зале», «включи свет в зале», «запусти насос» | отправляет `on` устройству через интеграцию (`action: "turn_on"`) |
| `device.off` | «выключи в зале», «выключи свет в зале», «отключи реле» | отправляет `off` устройству через интеграцию (`action: "turn_off"`) |
| `sensor.state` | «какая температура в зале», «сколько градусов», «какая влажность в зале», «что с датчиками» | читает показания датчиков (`action: "state"`, `executed: false`) |
| `camera.state` | «камера в зале работает», «что на камере в зале», «было ли движение», «какие камеры онлайн» | читает статус камер и события движения (`action: "state"`, `executed: false`) |
| `voice.help` | «что ты умеешь», «помощь» | подсказка |
| `unknown` | всё остальное | ничего не делает |

Это стартовый предустановленный набор фраз (9 интентов, 282 фразы); он хранится в
БД и редактируется (см. ниже). Матчинг: текст нормализуется (`нижний регистр`,
`ё → е`, без пунктуации), выбирается самая длинная включённая фраза, совпавшая в
тексте; при равной длине — интент с большим `priority`. Отключённые интенты и
фразы не участвуют. Если словарь пуст или ничего не совпало — `unknown`.

Зона берётся из `zone_id` или ищется в тексте по названию и **синонимам (алиасам)**
зоны. Побеждает самое длинное совпавшее название/алиас; если претендуют две зоны
с одинаковой длиной совпадения, зона не выбирается. Если зону не удалось
определить для команды режима, `/command` ничего не меняет и просит уточнить
зону. Режим `assist` голосом включить нельзя.

`POST /api/voice/command`

```json
{"text": "Тихий режим на входе"}
```

Возвращает то же, что `/interpret`, плюс `executed` и `action`. Для режимов:
`summary`, `set_mode`, `needs_zone`, `zone_not_found`, `none`. Для устройств:
`state`, `turn_on`, `turn_off`, `needs_zone`, `needs_target`, `device_not_found`,
`device_error`, `none`; для `sensor.state`/`camera.state` — `state`. Подробности — в
разделах «Управление устройствами», «Показания датчиков» и «Состояние камер».

Голос **не является фактором доступа** и не управляет замками/СКУД. Управление
устройствами идёт только через интеграцию и ограничено типами сенсоров
`SWITCH`, `LIGHT`, `FAN`.

## Словарь команд и синонимы зон

### Интенты и фразы

`GET /api/voice/intents` — право `presence:view`. Возвращает список интентов
(`id`, `code`, `title`, `description`, `priority`, `enabled`, `is_builtin`,
`phrases`) с фразами:

```json
[
  {
    "id": 2,
    "code": "presence.quiet",
    "title": "Тихий режим",
    "description": "Перевести зону в режим «тишина»",
    "priority": 80,
    "enabled": true,
    "is_builtin": true,
    "phrases": [
      {
        "id": 8,
        "intent_id": 2,
        "phrase": "тихий режим",
        "normalized": "тихий режим",
        "language": "ru",
        "enabled": true,
        "is_builtin": true
      }
    ]
  }
]
```

`PUT /api/voice/intents/{intent_id}` — право `presence:manage`, тело
`{"enabled": false}`. Отключённый интент игнорируется при разборе (его фразы
ведут себя как `unknown`). Ответ — интент с фразами.

`POST /api/voice/phrases` — право `presence:manage`:

```json
{"intent_id": 4, "phrase": "расскажи обстановку", "enabled": true}
```

`PUT /api/voice/phrases/{phrase_id}` — право `presence:manage`, тело
`{"phrase": "расскажи обстановку", "enabled": false}`. Можно менять текст и
включённость; привязка к интенту не меняется.

`DELETE /api/voice/phrases/{phrase_id}` — право `presence:manage`, ответ
`{"success": true}`.

`POST /api/voice/phrases/reset` — право `presence:manage`. Восстанавливает
предустановленный набор: возвращает встроенные интенты и фразы, снова включает их
и обновляет текст. Пользовательские фразы остаются; если пользовательская фраза
занимает ту же нормализованную форму, встроенная не перезаписывает её.

Ограничения: `phrase` после нормализации не должен быть пустым (`422 Phrase must
contain letters or digits`), одна нормализованная форма на язык уникальна
(`422 Phrase already exists`), неизвестный интент — `422`.

### Синонимы (алиасы) зон

Алиасы — дополнительные названия зоны, по которым её можно найти в голосовом
тексте. Хранятся в `presence_zone_aliases`, возвращаются в `PresenceZoneModel` в
поле `aliases`.

| Метод | Путь | Право | Ответ |
|---|---|---|---|
| `GET` | `/api/presence/zones/{zone_id}/aliases` | `presence:view` | Список алиасов зоны |
| `POST` | `/api/presence/zones/{zone_id}/aliases` | `presence:manage` | Зона целиком с обновлённым `aliases` |
| `PUT` | `/api/presence/zones/{zone_id}/aliases/{alias_id}` | `presence:manage` | Зона целиком |
| `DELETE` | `/api/presence/zones/{zone_id}/aliases/{alias_id}` | `presence:manage` | Зона целиком |

Тело `POST`/`PUT`: `{"alias": "крыльцо"}`. Нормализованная форма (`lower`,
`ё → е`, без пунктуации и лишних пробелов) хранится в `normalized`. Дубли в одной
зоне (`422 Alias already exists`), алиас другой зоны или совпадение с названием
другой зоны (`422 Alias is already used ...`) отклоняются. При удалении зоны
алиасы удаляются каскадом.

Изменения словаря и алиасов сразу сбрасывают кэш текущего процесса; в других
процессах/воркерах изменения подхватываются в течение `30` секунд. В
веб-интерфейсе словарь вынесен на отдельную страницу
**«Присутствие → Словарь команд»** (`#/presence/dictionary`): группы интентов
сворачиваются, есть поиск и фильтр по статусу, добавление/редактирование/
удаление/включение фраз и сброс предустановленного набора. В карточке зоны
синонимы добавляются и редактируются inline (без отдельного окна).

## Управление устройствами

Интенты `device.state`, `device.on`, `device.off` работают с активными
сенсорами типов **`SWITCH` (100), `LIGHT` (300), `FAN` (215)**. Замки (`LOCK`),
СКУД и остальные типы через голос не управляются.

### Поиск цели

1. Зона ищется по названию/алиасу (как для режимов). Если в тексте упомянуто
   несколько зон неоднозначно — просит уточнить зону, глобального fallback нет.
2. В зоне кандидаты — активные управляемые сенсоры из `presence_bindings`:
   прямая привязка `sensor` или все подходящие сенсоры привязанного `device`.
   Один кандидат в зоне — команда применяется к нему.
3. Если кандидатов несколько: сначала ищется совпадение с названием сенсора,
   устройства или `identifier` (в том числе по основе слова от 4 символов:
   «лампу» → «лампочка»); затем по категориям: «свет/лампа/освещение» →
   `light`, «вентиляция/вытяжка» → `fan`, «реле/розетка/выход/питание» →
   `switch`. Если совпадений нет, но в фразе есть «всё/все» — берутся все
   кандидаты; иначе `needs_target` со списком кандидатов в `args.candidates`.
4. Без зоны можно назвать устройство или категорию («выключи свет»,
   «состояние лампы»); если цель не определена — `needs_zone`. Фраза
   «выключи» без зоны/устройства вернёт `needs_zone`.

### Выполнение

`POST /api/voice/command` с «выключи в зале»:

```json
{
  "text": "выключи в зале",
  "intent": "device.off",
  "confidence": 0.9,
  "zone_id": 4,
  "args": {
    "zone_id": 4,
    "zone_name": "Зал",
    "state": false,
    "sensor_id": 685,
    "device_id": 48,
    "targets": [
      {
        "sensor_id": 685,
        "sensor_name": "Output 1 (port 7)",
        "device_id": 48,
        "device_name": "C1-TEST1",
        "online": true,
        "value": "0",
        "state": false,
        "kind": "switch"
      }
    ],
    "results": [{"sensor_id": 685, "device_id": 48, "ok": true, "state": false}]
  },
  "reply": "В зоне «Зал» выключено: Output 1 (port 7) (C1-TEST1).",
  "executed": true,
  "action": "turn_off"
}
```

- `/interpret` только планирует: `reply` содержит «будет включено/выключено»,
  интеграция не вызывается.
- `/command` вызывает `device_manager.turn_on(sensor_id)` /
  `turn_off(sensor_id)`, который делегирует команду плагину интеграции
  (`set_sensor_value(sensor, True/False)`). После успеха значение сенсора
  обновляется в локальном реестре/БД для отображения состояния.
- `executed: true` только если интеграция подтвердила команду для всех
  выбранных устройств. При отказе интеграции — `executed: false`,
  `action: "device_error"`, `args.results` с `ok: false` и пояснение в `reply`.
- `args.results` содержит `sensor_id`, `device_id`, `ok`, `state`.
- Для одиночной цели дополнительно выставлены `args.sensor_id` и
  `args.device_id`.

### Состояние

`POST /api/voice/interpret` (или `/command`) с «состояние в зале»,
«что включено в зале», «что с устройствами»:

- `device.state` читает текущие `value` управляемых сенсоров; `executed` всегда
  `false`, `action: "state"`.
- `args.states` — список записей
  `{sensor_id, sensor_name, device_id, device_name, online, value, state, kind,
  display_name, zone_id?, zone_name?}`; `state` — `true`/`false`/`null`.
- «что включено / что работает» фильтрует `state: true` (`args.filter: "on"`),
  «что выключено / что не работает» — `state: false` (`filter: "off"`).
- Без зоны и названия возвращается состояние управляемых устройств активных
  зон (с префиксом `«Зона»:`); в `reply` показывается до 12 записей, полный
  список — в `args.states`.

`sensor.state` читает текущие `value` активных датчиков; `executed` всегда
`false`, `action: "state"`, `args.categories` — запрошенные категории
(`temperature`, `humidity`, `pressure`, `co2`, `illuminance`, `battery`,
`energy`), `args.readings` — список записей
`{sensor_id, sensor_name, sensor_identifier, capability, role, device_id,
device_name, online, value, unit, formatted_value, category, zone_id?,
zone_name?}`. Если в зоне нет подходящих датчиков — `В зоне «…» нет датчиков…`;
без зоны категория ищется по всем активным датчикам. Подробнее — ниже.

## Показания датчиков

Интент `sensor.state` отвечает на вопросы о температуре, влажности, давлении,
CO₂, освещённости, заряде и других показаниях. Примеры:

- «какая температура в зале», «сколько градусов в зале»;
- «какая влажность в зале»;
- «какая температура и влажность в зале»;
- «что с датчиками в зале», «показания датчиков», «состояние датчиков»;
- «какая температура» без зоны — по всем активным датчикам температуры.

Как выбираются датчики:

- категории определяются по типу сенсора и роли: `temperature` (`TEMPERATURE`,
  `NTC`, роль temperature), `humidity` (`HUMIDITY`), `pressure`, `co2`,
  `illuminance`, `battery`, `energy` (`POWER`/`ENERGY`/`VOLTAGE`/`CURRENT`);
- если указана зона, берутся датчики из её активных привязок `sensor` и
  `device`; при запросе категории («какая температура») остаются только
  датчики этой категории;
- без зоны и без категории показания группируются по активным зонам;
- ключевые слова категорий: «температура», «градус», «влажность», «давление»,
  «co2/углекислый газ», «освещённость/люкс», «батарея/заряд», «энергия/
  мощность/напряжение»;
- единицы берутся из `unit` сенсора, иначе подставляются `°C`, `%`, `гПа`,
  `ppm`, `лк` для соответствующих категорий;
- пустые значения пропускаются; в `reply` показывается до 12 записей, полный
  список — в `args.readings`.

Пример `POST /api/voice/command` с `{"text": "какая температура в зале"}`:

```json
{
  "intent": "sensor.state",
  "confidence": 0.9,
  "zone_id": 4,
  "args": {
    "zone_id": 4,
    "zone_name": "Зал",
    "categories": ["temperature"],
    "sensor_id": 693,
    "device_id": 48,
    "readings": [
      {
        "sensor_id": 693,
        "sensor_name": "NTC Sensor 1",
        "sensor_identifier": "ntc1",
        "capability": "ntc",
        "device_id": 48,
        "device_name": "C1-TEST1",
        "online": true,
        "value": "28.24",
        "unit": "°C",
        "formatted_value": "28.24 °C",
        "category": "temperature",
        "zone_id": 4,
        "zone_name": "Зал"
      }
    ]
  },
  "reply": "В зоне «Зал»: Температура (C1-TEST1 / NTC Sensor 1) — 28.24 °C.",
  "executed": false,
  "action": "state"
}
```

## Состояние камер

Интент `camera.state` — read-only: статус камер/ROI и события движения. Камеры в
зоне берутся из активных привязок `camera` и `camera_area`:

- привязка `camera` (роль `eye`) учитывает камеру и все её ROI;
- привязка `camera_area` (роль `zone`) учитывает конкретную ROI и её камеру;
- без зоны показываются все камеры либо совпавшие по названию камеры/зоны;
- если в зоне камеры не привязаны: `В зоне «…» камеры не привязаны.`

Активным движением считается событие `MOTION_START` без `end` у онлайн-камеры не
старше 10 минут; последнее движение — последнее событие из `camera_events` с
`action` `MOTION_START`/`MOTION_END`. Детекция — OpenCV-движение по ROI; это не
распознавание лиц/людей.

Примеры:

- «камера в зале работает?» / «какие камеры онлайн»;
- «что на камере в зале» / «что с камерами в зале»;
- «было ли движение в зале», «последнее событие в зале»;
- «камера Баня» — фильтр по названию камеры/зоны.

Ответ:

```json
{
  "intent": "camera.state",
  "zone_id": 4,
  "args": {
    "zone_id": 4,
    "zone_name": "Зал",
    "camera_id": 5,
    "camera_name": "Глаз",
    "cameras": [
      {
        "camera_id": 5,
        "camera_name": "Глаз",
        "online": true,
        "active": true,
        "areas": [
          {"area_id": 5, "camera_id": 5, "area_name": "Гостиная", "active": true}
        ]
      }
    ],
    "active_motion": false,
    "active_events": [],
    "last_motion": {
      "event_id": 32273,
      "camera_id": 5,
      "camera_name": "Глаз",
      "area_id": 5,
      "area_name": "Гостиная",
      "action": 2,
      "start": "2026-12-18T21:56:37.155967",
      "end": "2026-12-18T21:56:42.357529",
      "duration": 5,
      "has_recording": true
    }
  },
  "reply": "В зоне «Зал»: камера «Глаз» — в сети (зона: «Гостиная»); последнее движение — камера «Глаз», зона «Гостиная» — 21:56:37, 5 сек, есть запись.",
  "executed": false,
  "action": "state"
}
```

Ссылки на медиа в `reply` не выводятся; `camera_events` и запись остаются в API
событий/веб-интерфейсе. `presence.summary` для зон с привязанными камерами
дописывает `, движение сейчас` / `, последнее движение — HH:MM:SS (N сек)` /
`, движений по камерам нет`.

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

Перед передачей в Piper текст проходит универсальную подготовку
`services/voice/tts_text.py` (`prepare_tts_text(text, language)`). Вся языковая
специфика вынесена из кода в JSON-профили
`services/voice/tts/locales/<lang>.json`, выбор языка — `VOICE_TTS_LANGUAGE`
(по умолчанию `ru`):

- `phrase_replacements` — словарь фраз (case-insensitive, длинные совпадения
  имеют приоритет), например `WiFi Temperature & Humidity Sensor` →
  «вайфай датчик температуры и влажности»;
- `terms` — токены/идентификаторы (`temperature`, `va_temperature`, `gu10`,
  `switch_led` …);
- `symbols` — символы и единицы (`°C`, `%`, `&`, тире, `/`, `CO₂` …);
- `latin.mode` — что делать с латинскими токенами: `keep` (оставить как есть,
  профиль `en.json`), `spell` (продиктовать буквами) или `transliterate`
  (по таблице `rules`, профиль `ru.json`);
- `latin.letter_names` — названия букв для аббревиатур;
- `latin.spell_max_length` — максимальная длина аббревиатуры для
  произнесения по буквам.

Пример для `ru`: `C1-TEST1` → «цэ 1 тест 1», `GU10` → «джи ю десять»,
`25.5 °C` → «25.5 градусов Цельсия», `CO2` → «цэ о два», `50%` →
«50 процентов». В `en.json` латиница остаётся (`mode: keep`), а `°C`, `%`,
`&` заменяются английскими словами. Если профиль для языка не найден,
применяется только универсальная нормализация пробелов и пунктуации, без
транслитерации и чужих словарей. Чтобы добавить язык, достаточно положить
`<lang>.json` в `services/voice/tts/locales/` и при необходимости сменить
`VOICE_TTS_MODEL_PATH` на голос этого языка. Отображаемый `reply` не меняется —
преобразуется только произносимый текст.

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
- LLM не используется; интенты детерминированные. Словарь фраз и алиасы зон
  редактируются в БД: `af1418088b81` создаёт таблицы `voice_intents`,
  `voice_phrases`, `presence_zone_aliases` и заполняет 37 фраз, `e89748cefda7`
  добавляет интенты `device.state`/`device.on`/`device.off` и ещё 113 фраз,
  `4187cc7be4f8` добавляет `sensor.state` и ещё 63 фразы, `f03d49e300d0` —
  `camera.state` и ещё 69 фраз (всего 9 интентов, 282 фразы).
- Морфологии нет: совпадение фраз и названий/алиасов — подстрока в
  нормализованном тексте (для целей устройств дополнительно сравниваются основы
  слов от 4 символов), поэтому для словоформ лучше добавлять основы или
  варианты фраз.
- Управление устройствами доступно только для активных сенсоров `SWITCH`,
  `LIGHT`, `FAN`, привязанных к зоне (или найденных по названию). Замки/СКУД
  исключены; фактическую отправку выполняет плагин интеграции, поэтому без
  работающего плагина команда вернёт `device_error`.
- `camera.state` и `presence.summary` работают только на чтение `camera_events` и
  привязок камер; распознавания людей нет — используется существующая детекция
  движения OpenCV по ROI. Правила «Присутствия» пока не исполняются.
- Профили `tts/locales/*.json` — это данные языка, а не UI-перевод: при
  отсутствии профиля TTS не транслитерирует текст. Сейчас включены `ru` и
  базовый `en`; ответы голосовых интентов и предустановленные фразы словаря
  пока русскоязычные, их локализация — отдельный следующий этап.
- Сырое аудио не сохраняется на сервере.

## Для `umni-uni-tool`

- PTT включается, когда `/status` возвращает `stt.available: true`; озвучка —
  при `tts.available: true`. Клиент уже готов, обновление не требуется.
- При `503` tool показывает `detail` и остаётся на текстовом вводе.
- При ошибке аудио (`400`) или сессии (`401`) tool показывает сообщение и
  предлагает повторить запись/войти заново.
