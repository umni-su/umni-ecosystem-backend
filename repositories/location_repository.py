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

from fastapi import HTTPException, UploadFile
from sqlmodel import select, col, update

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.location_storage import location_storage
from classes.storages.upload_validator import UploadValidator
from database.session import write_session, read_session
from entities.camera import CameraEntity
from entities.device import DeviceEntity
from entities.location import LocationEntity
from entities.presence import PresenceZoneEntity
from models.location_model import LocationBaseModel, LocationModel
from repositories.base_repository import BaseRepository


class LocationRepository(BaseRepository):
    entity_class = LocationEntity
    model_class = LocationModel

    @classmethod
    def get_locations(cls) -> list[LocationModel]:
        with read_session() as sess:
            locations = sess.exec(
                select(LocationEntity).order_by(col(LocationEntity.name).asc())
            ).all()
            return [
                LocationModel.model_validate(location.to_dict())
                for location in locations
            ]

    @classmethod
    def get_location(cls, location_id: int) -> LocationModel | None:
        with read_session() as sess:
            location = sess.get(LocationEntity, location_id)
            if location is None:
                return None
            return LocationModel.model_validate(location.to_dict())

    @classmethod
    def create_location(cls, model: LocationBaseModel) -> LocationModel | None:
        with write_session() as sess:
            try:
                location = LocationEntity(
                    name=model.name,
                    description=model.description,
                    lat=model.lat,
                    long=model.long
                )
                sess.add(location)
                sess.flush()
                return LocationModel.model_validate(location.to_dict())
            except Exception as e:
                Logger.err(f'Error create location: {e}', LoggerType.APP)

    @classmethod
    def update_location(cls, location_id: int, model: LocationBaseModel) -> LocationModel | None:
        with write_session() as sess:
            location = sess.get(LocationEntity, location_id)
            if location is None:
                return None
            location.name = model.name
            location.description = model.description
            location.lat = model.lat
            location.long = model.long
            sess.add(location)
            sess.flush()
            return LocationModel.model_validate(location.to_dict())

    @classmethod
    def upload_location_cover(cls, location_id: int, cover: UploadFile) -> LocationModel | None:
        with write_session() as sess:
            location = sess.get(LocationEntity, location_id)
            if location is None:
                return None
            validator = UploadValidator(cover)
            validator.is_image().max_size(5).validate()
            location.photo = location_storage.cover_upload(location=location, file=cover)
            sess.add(location)
            sess.flush()
            return LocationModel.model_validate(location.to_dict())

    @classmethod
    def delete_location(cls, location_id: int) -> bool:
        with write_session() as sess:
            location = sess.get(LocationEntity, location_id)
            if location is None:
                return False
            sess.execute(
                update(DeviceEntity)
                .where(col(DeviceEntity.location_id) == location_id)
                .values(location_id=None)
            )
            sess.execute(
                update(CameraEntity)
                .where(col(CameraEntity.location_id) == location_id)
                .values(location_id=None)
            )
            sess.execute(
                update(PresenceZoneEntity)
                .where(col(PresenceZoneEntity.location_id) == location_id)
                .values(location_id=None)
            )
            photo = location.photo
            sess.delete(location)
            if photo:
                try:
                    location_storage.remove(photo)
                except Exception as e:
                    Logger.err(f'Error remove location cover: {e}', LoggerType.APP)
            return True

    @classmethod
    def get_location_cover(cls, location_id: int, width: int):
        with read_session() as sess:
            location = sess.get(LocationEntity, location_id)
            if location is None or location.photo is None:
                raise HTTPException(status_code=404, detail="Location cover not found")
            return location_storage.get_cover(location=location, width=width)
