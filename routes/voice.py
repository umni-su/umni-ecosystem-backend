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

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from classes.permissions.permission_dependency import check_permission
from config.settings import settings
from models.voice_model import (
    VoiceCommandResponse,
    VoiceIntentCreate,
    VoiceIntentInput,
    VoiceIntentModel,
    VoiceIntentUpdate,
    VoiceInterpretResponse,
    VoicePhraseInput,
    VoicePhraseModel,
    VoicePhraseUpdate,
    VoiceStatusModel,
    VoiceSynthesizeRequest,
    VoiceTextRequest,
)
from responses.success import SuccessResponse
from responses.user import UserResponseOut
from services.voice.dictionary_service import VoiceDictionaryService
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


@voice.get('/intents', response_model=list[VoiceIntentModel])
def get_voice_intents(
        user: Annotated[UserResponseOut, Depends(check_permission("presence:view"))]
):
    return VoiceDictionaryService.list_intents()


@voice.put('/intents/{intent_id}', response_model=VoiceIntentModel)
def update_voice_intent(
        intent_id: int,
        payload: VoiceIntentUpdate,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return VoiceDictionaryService.set_intent_enabled(intent_id, payload.enabled)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@voice.post('/intents', response_model=VoiceIntentModel)
def create_voice_intent(
        payload: VoiceIntentCreate,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return VoiceDictionaryService.create_intent(payload)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@voice.put('/intents/{intent_id}/config', response_model=VoiceIntentModel)
def update_voice_intent_config(
        intent_id: int,
        payload: VoiceIntentInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return VoiceDictionaryService.update_intent(intent_id, payload)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@voice.delete('/intents/{intent_id}', response_model=SuccessResponse)
def delete_voice_intent(
        intent_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        deleted = VoiceDictionaryService.delete_intent(intent_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not deleted:
        raise HTTPException(status_code=404, detail='Intent not found')
    return SuccessResponse(success=True)


@voice.post('/phrases', response_model=VoicePhraseModel)
def create_voice_phrase(
        payload: VoicePhraseInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return VoiceDictionaryService.add_phrase(
            payload.intent_id, payload.phrase, payload.enabled
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@voice.post('/phrases/reset', response_model=list[VoiceIntentModel])
def reset_voice_phrases(
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    return VoiceDictionaryService.reset_presets()


@voice.put('/phrases/{phrase_id}', response_model=VoicePhraseModel)
def update_voice_phrase(
        phrase_id: int,
        payload: VoicePhraseUpdate,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return VoiceDictionaryService.update_phrase(
            phrase_id, payload.phrase, payload.enabled
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@voice.delete('/phrases/{phrase_id}', response_model=SuccessResponse)
def delete_voice_phrase(
        phrase_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    if not VoiceDictionaryService.delete_phrase(phrase_id):
        raise HTTPException(status_code=404, detail='Phrase not found')
    return SuccessResponse(success=True)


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
        text, provider = await run_in_threadpool(
            VoiceService.transcribe, data, audio.filename, content_type
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except VoiceProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"text": text, "provider": provider, "language": settings.VOICE_STT_LANGUAGE}


@voice.post('/synthesize')
def synthesize_voice(
        payload: VoiceSynthesizeRequest,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:voice"))]
):
    try:
        audio, media_type = VoiceService.synthesize(payload.text, payload.format)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except VoiceProviderUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return Response(
        content=audio,
        media_type=media_type,
        headers={"Content-Disposition": 'inline; filename="speech.wav"'},
    )
