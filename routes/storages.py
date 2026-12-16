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

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from classes.auth.auth import Auth
from classes.storages.storage_factory import StorageFactory
from models.storage_model import StorageModel, StorageModelBase, StorageTypeModel
from repositories.storage_repository import StorageRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut
from services.storage.storage_service import StorageService

storages = APIRouter(
    prefix='/storages',
    tags=['storages']
)


@storages.get('/types', response_model=list[StorageTypeModel])
def get_storage_types(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return StorageFactory.list_types()


@storages.get('', response_model=list[StorageModel])
def get_storages(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        role: str | None = Query(default=None),
):
    items: list[StorageModel] = StorageRepository.get_storages(role=role)
    return items


@storages.post('', response_model=StorageModel)
def add_storage(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        model: StorageModelBase,
):
    storage: StorageModel = StorageRepository.add_storage(model)
    return storage


@storages.put('/{id}', response_model=StorageModel)
def update_storage(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
        id: int,
        model: StorageModel,
):
    if model.id != id:
        model.id = id
    storage: StorageModel = StorageRepository.update_storage(model)
    return storage


@storages.post('/{storage_id}/check', response_model=StorageModel)
def check_storage(
        storage_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    storage = StorageRepository.get_storage(storage_id)
    if storage is None:
        raise HTTPException(status_code=404, detail='Storage not found')
    return StorageService.check_one(storage, force_usage=True, manual=True)


@storages.delete('/{storage_id}', response_model=SuccessResponse)
def delete_storage(
        storage_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    res: SuccessResponse = StorageRepository.delete_storage(storage_id)
    return res
