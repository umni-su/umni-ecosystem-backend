# Камеры: пайплайн, диагностика и бенчмарк

Краткая карта видеоподсистемы после оптимизаций.

## Поток обработки

- **Один RTSP-коннект (основной поток)** на камеру в `CameraStream.loop_frames`.
- **Запись** пишется packet-copy (`stream copy`) для H.264/H.265: видеопакеты
  мультиплексируются в fragmented MP4 без перекодирования. Если кодек
  несовместим с MP4, автоматически включается fallback на перекодирование
  `libx264`. Аудио кодируется в AAC.
- **Преролл записи:** `CameraStream` держит ring-buffer пакетов текущего GOP.
  При старте записи (движение, правило, постоянная запись) буфер
  воспроизводится в новый контейнер — клип начинается с ближайшего
  keyframe до события (как правило, до ~1 секунды и более).
- **Аналитика (детекция движения):**
  - если у камеры указан `secondary` (обычно `stream2`), детекция идёт по
    субпотоку через `AnalyticsStream`;
  - иначе — по уменьшенному до 640 px кадру основного потока;
  - `ROITracker` хранит только предыдущий серый кадр, кэширует маски ROI,
    считает площадь через `countNonZero` и не создаёт тяжёлые события с
    отрисовкой на каждой детекции.
- **WebRTC:** `CameraMediaHub` отдаёт зрителям последний кадр по номеру;
  масштабирование под ширину зрителя выполняется один раз на зрителя,
  аудиотрек добавляется только если у камеры есть звук.

## ONVIF

Модуль `classes/onvif/` — минимальный SOAP-клиент (SOAP 1.2 + WS-Security
UsernameToken, `requests` + `xml.etree`, без внешних библиотек). ONVIF не
заменяет RTSP: он только помогает узнать RTSP-ссылки и управлять PTZ.

- `onvif` / `onvif_port` в `cameras` — флаг и HTTP-порт устройства (обычно 80),
  отдельно от RTSP-порта `port`.
- `POST /api/cameras/onvif/probe` — `GetDeviceInformation`, `GetCapabilities`,
  `GetProfiles`, `GetStreamUri` по введённым адресу/учёткам.
- `POST /api/cameras/{id}/onvif/sync` — то же по сохранённым учёткам камеры.
  Полученные пути RTSP сохраняются в `primary`/`secondary` (как `1/1?...`),
  порт — в `port`, креды из URI вырезаются. Если у субпотока другой порт,
  в поле попадёт полный URI; `CameraStream.prepare_link` поддерживает оба варианта.
- `GET /api/cameras/{id}/onvif/ptz` — поддержка PTZ и список пресетов.
- `POST /api/cameras/{id}/onvif/ptz/move` — `up|down|left|right|zoom_in|zoom_out`.
  Каждый вызов — ограниченный шаг: `ContinuousMove`, пауза `duration_ms`,
  гарантированный `Stop`, чтобы камера не крутилась при потере связи.
- `POST /api/cameras/{id}/onvif/ptz/goto` — переход к пресету камеры.

В UI: переключатель ONVIF и кнопка «Получить потоки по ONVIF» в форме камеры,
панель PTZ на странице камеры (показывается только если камера сообщила
поддержку PTZ).

## Метрики

`GET /api/cameras/streams` (право `cameras:view`) возвращает
`CameraStreamModel` для каждого потока:

| Поле | Описание |
| --- | --- |
| `running`, `stopped`, `capture_error` | состояние потока |
| `has_live_frame`, `last_frame_age_sec` | есть ли свежие кадры |
| `fps`, `frames_decoded` | фактическая частота и число декодированных кадров |
| `width`, `height`, `video_codec` | параметры входного видео |
| `viewers` | число WebRTC-зрителей |
| `detection_ms_last`, `detection_ms_avg` | время детекции (мс) |
| `analytics_source` | `primary` / `secondary` |
| `recording`, `recording_copy` | идёт ли запись и пишется ли она copy-режимом |
| `uptime_sec` | время работы потока |

`GET /health` дополнительно возвращает число потоков в реестре.

## Бенчмарк детекции

```powershell
.\.venv\Scripts\python.exe bin\scripts\benchmark_detection.py
```

Скрипт гоняет `ROITracker.detect_changes` на синтетическом кадре 640×360
без камеры и БД и печатает avg/p95/max время детекции.
