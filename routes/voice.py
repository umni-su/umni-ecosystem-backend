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

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from classes.permissions.permission_dependency import check_permission
from models.voice_model import (
    VoiceCommandResponse,
    VoiceInterpretResponse,
    VoiceStatusModel,
    VoiceSynthesizeRequest,
    VoiceTextRequest,
)
from responses.user import UserResponseOut
from services.voice.voice_service import VoiceProviderUnavailable, VoiceService

voice = APIRouter(
    prefix='/voice',
    tags=['voice']
)

MAX_AUDIO_BYTES = 10 * 1024 * 1024


@voice.get('/status', response_model=VoiceStatusModel)
def get_voice_status(
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))]
):
    return VoiceService.status()


@voice.post('/interpret', response_model=VoiceInterpretResponse)
def interpret_voice(
        payload: VoiceTextRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))]
):
    try:
        return VoiceService.interpret(payload.text, payload.zone_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@voice.post('/command', response_model=VoiceCommandResponse)
def voice_command(
        payload: VoiceTextRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))]
):
    try:
        return VoiceService.command(payload.text, payload.zone_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@voice.post('/transcribe')
async def transcribe_voice(
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))],
        audio: UploadFile = File(...)
):
    content_type = (audio.content_type or '').lower()
    if not (content_type.startswith('audio/') or content_type in ('application/octet-stream', 'video/webm')):
        raise HTTPException(status_code=415, detail="Unsupported audio content type")
    data = await audio.read(MAX_AUDIO_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Audio is empty")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio is too large")
    try:
        text = VoiceService.transcribe(data, filename=audio.filename, content_type=content_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except VoiceProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    return {"text": text, "provider": "unknown", "language": "ru"}


@voice.post('/synthesize')
def synthesize_voice(
        payload: VoiceSynthesizeRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))]
):
    try:
        VoiceService.synthesize(payload.text, payload.format)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except VoiceProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    raise HTTPException(status_code=503, detail="TTS provider is not configured yet")
