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

from fastapi import UploadFile
from classes.storages.storage import StorageBase
from entities.location import LocationEntity


class LocationStorage(StorageBase):

    @classmethod
    def get_cover(cls, location: LocationEntity, width: int):
        path = location.photo
        if path is None:
            path = 'static/images/no-image.jpg'
        return cls.image_response(cls.get_path(path), width)

    @classmethod
    def cover_upload(cls, location: LocationEntity, file: UploadFile):
        return cls.upload_file(
            folder=str(location.id),
            file=file,
            as_name='cover'
        )


location_storage = LocationStorage('locations')
