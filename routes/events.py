#  Copyright (C) 2025 Mikhail Sazanov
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

import io
import json
import os
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Depends, Request, Query
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from typing import Annotated
from classes.auth.auth import Auth
from classes.auth.media_tokens import verify_media_token
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from models.camera_event_model import CameraEventModel
from repositories.camera_events_repository import CameraEventsRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut

events = APIRouter(
    prefix='/events',
    tags=['events']
)

NOT_READY_HEADERS = {"Retry-After": "3"}
MIME_TYPES = {
    '.mp4': 'video/mp4',
    '.avi': 'video/x-msvideo',
    '.mov': 'video/quicktime',
}


def _event_recording_path(event: CameraEventModel, allow_missing_finished: bool = False) -> str | None:
    """Возвращает путь к записи события или HTTP-ошибку готовности.

    allow_missing_finished=True используется для скачивания ZIP: у старых
    событий с потерянной записью архив всё равно можно собрать из скриншотов.
    """
    if event.recording is None:
        raise HTTPException(status_code=404, detail="Event has no recording")
    video_path = event.recording.path
    if not video_path:
        if event.recording.end is None:
            raise HTTPException(409, "Recording is not ready yet", headers=NOT_READY_HEADERS)
        if allow_missing_finished:
            return None
        raise HTTPException(status_code=404, detail="Recording not found")
    if not os.path.exists(video_path):
        if event.recording.end is None:
            raise HTTPException(409, "Recording is not ready yet", headers=NOT_READY_HEADERS)
        if allow_missing_finished:
            return None
        raise HTTPException(status_code=404, detail="Video not found")
    if os.path.getsize(video_path) == 0:
        raise HTTPException(409, "Recording is not ready yet", headers=NOT_READY_HEADERS)
    return video_path


def _video_file_response(video_path: str, request: Request, attachment: bool = False) -> StreamingResponse:
    ext = os.path.splitext(video_path)[1].lower()
    mime_type = MIME_TYPES.get(ext, 'application/octet-stream')
    file_size = os.path.getsize(video_path)
    start = 0
    end = file_size - 1
    range_header = request.headers.get("range")
    if range_header:
        start, end = parse_range_header(range_header, file_size)
    content_length = end - start + 1
    filename = os.path.basename(video_path)
    disposition_type = 'attachment' if attachment else 'inline'
    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Type": mime_type,
        "Content-Disposition": f'{disposition_type}; filename="{filename}"',
    }

    def file_iterator():
        with open(video_path, "rb") as f:
            f.seek(start)
            remaining = content_length
            while remaining > 0:
                chunk_size = min(1024 * 1024, remaining)
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        file_iterator(),
        headers=headers,
        status_code=206 if range_header else 200,
        media_type=mime_type
    )


def _unlink_quiet(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@events.get("/{event_id}", response_model=CameraEventModel)
async def get_event(
        event_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    event = CameraEventsRepository.get_event(event_id, True)
    return event


@events.get("/{event_id}/media/{kind}")
async def get_event_media_signed(
        event_id: int,
        kind: str,
        exp: int | None = Query(default=None),
        sig: str | None = Query(default=None),
):
    """Подписанная ссылка на медиа события для писем/уведомлений/вебхуков."""
    if not verify_media_token(event_id, kind, exp, sig):
        raise HTTPException(status_code=403, detail="Invalid or expired media link")
    event = CameraEventsRepository.get_event(event_id, True)
    if kind == 'recording':
        video_path = _event_recording_path(event)
        return FileResponse(
            video_path,
            media_type=MIME_TYPES.get(os.path.splitext(video_path)[1].lower(), 'application/octet-stream'),
            content_disposition_type="inline",
        )

    file_path = event.original if kind == 'original' else event.resized
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Screenshot not found")
    filename = os.path.basename(file_path)
    return FileResponse(
        file_path,
        media_type="image/jpeg",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@events.delete("/{event_id}", response_model=SuccessResponse)
async def delete_event(
        event_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    deleted = CameraEventsRepository.delete_event(event_id)
    return SuccessResponse(success=deleted)


@events.get("/{event_id}/download/recording")
async def download_event_recording(
        event_id: int,
        request: Request,
        user: Annotated[UserResponseOut, Depends(Auth.validate_token)],
):
    event = CameraEventsRepository.get_event(event_id, True)
    video_path = _event_recording_path(event)
    return _video_file_response(video_path, request, attachment=True)


@events.get("/{event_id}/download")
async def download_camera_event(
        event_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.validate_token)],
):
    event = CameraEventsRepository.get_event(event_id, True)

    files: list[tuple[Path, str]] = []
    for path_value, arcname in (
        (event.resized, 'screenshot.jpg'),
        (event.original, 'original.jpg'),
    ):
        if path_value and os.path.exists(path_value):
            files.append((Path(path_value), arcname))

    recording_path = None
    if event.recording is not None:
        recording_path = _event_recording_path(event, allow_missing_finished=True)
        if recording_path:
            files.append((Path(recording_path), os.path.basename(recording_path)))

    if not files and recording_path is None:
        raise HTTPException(status_code=404, detail="Event files not found")

    metadata = {
        'event_id': event.id,
        'camera_id': event.camera.id if event.camera else None,
        'camera_name': event.camera.name if event.camera else None,
        'area_id': event.area_id,
        'type': event.type.value if hasattr(event.type, 'value') else event.type,
        'action': event.action.value if hasattr(event.action, 'value') else event.action,
        'start': event.start.isoformat() if event.start else None,
        'end': event.end.isoformat() if event.end else None,
        'duration': event.duration,
        'recording_included': recording_path is not None,
        'recording_path': event.recording.path if event.recording else None,
        'recording_start': event.recording.start.isoformat() if event.recording and event.recording.start else None,
        'recording_end': event.recording.end.isoformat() if event.recording and event.recording.end else None,
    }

    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.zip')
    temp_path = temp_file.name
    temp_file.close()
    try:
        with zipfile.ZipFile(temp_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as zip_file:
            for file_path, arcname in files:
                zip_file.write(file_path, arcname=arcname)
            zip_file.writestr('event.json', json.dumps(metadata, ensure_ascii=False, indent=2))
    except Exception:
        _unlink_quiet(temp_path)
        raise

    name = f"Cam-{event.camera.id if event.camera else 'x'}-Event-{event.id}-{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.zip"
    return FileResponse(
        temp_path,
        media_type='application/zip',
        filename=name,
        background=BackgroundTask(_unlink_quiet, temp_path),
    )


@events.get("/{event_id}/play")
async def stream_video(
        event_id: int,
        request: Request,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    event = CameraEventsRepository.get_event(event_id, True)
    if not event or not event.recording:
        raise HTTPException(status_code=404, detail="Event has no recording")
    video_path = _event_recording_path(event)
    return _video_file_response(video_path, request, attachment=False)


def parse_range_header(range_header: str, file_size: int) -> tuple:
    bytes_ = range_header.replace("bytes=", "").split("-")
    start = int(bytes_[0]) if bytes_[0] else 0
    end = int(bytes_[1]) if bytes_[1] else file_size - 1
    return start, end
