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

from fastapi import APIRouter, Depends, UploadFile, HTTPException

from classes.l10n.l10n import _
from classes.permissions.permission_decorators import register_category_permissions
from classes.permissions.permission_dependency import check_permission
from models.location_model import LocationBaseModel, LocationModel
from repositories.location_repository import LocationRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut

tag = "locations"
locations = APIRouter(
    prefix='/locations',
    tags=['locations']
)

register_category_permissions(
    category_code=tag,
    category_name=_('Locations management'),
    permissions=[
        {
            "code": f"{tag}:view",
            "name": _("View locations"),
            "description": _("Allow to view locations list")
        },
        {
            "code": f"{tag}:create",
            "name": _("Creating locations"),
            "description": _("Allow to create locations")
        },
        {
            "code": f"{tag}:update",
            "name": _("Updating locations"),
            "description": _("Allow to update locations")
        },
        {
            "code": f"{tag}:delete",
            "name": _("Deleting locations"),
            "description": _("Allow to delete locations")
        }
    ]
)


@locations.get('', response_model=list[LocationModel])
def get_locations(
        user: Annotated[UserResponseOut, Depends(check_permission("locations:view"))]
):
    return LocationRepository.get_locations()


@locations.post('', response_model=LocationModel)
def create_location(
        model: LocationBaseModel,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:create"))]
):
    location = LocationRepository.create_location(model)
    if location is None:
        raise HTTPException(status_code=500, detail="Failed to create location")
    return location


@locations.get('/{location_id}', response_model=LocationModel)
def get_location(
        location_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:view"))]
):
    location = LocationRepository.get_location(location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    return location


@locations.put('/{location_id}', response_model=LocationModel)
def update_location(
        location_id: int,
        model: LocationBaseModel,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:update"))]
):
    location = LocationRepository.update_location(location_id, model)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    return location


@locations.delete('/{location_id}', response_model=SuccessResponse)
def delete_location(
        location_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:delete"))]
):
    success = LocationRepository.delete_location(location_id)
    if not success:
        raise HTTPException(status_code=404, detail="Location not found")
    return SuccessResponse(success=True)


@locations.post('/{location_id}/cover', response_model=LocationModel)
def upload_location_cover(
        location_id: int,
        cover: UploadFile,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:update"))]
):
    location = LocationRepository.upload_location_cover(location_id, cover)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    return location


@locations.get('/{location_id}/cover/{width}')
def get_location_cover(
        location_id: int,
        width: int,
        user: Annotated[UserResponseOut, Depends(check_permission("locations:view"))]
):
    return LocationRepository.get_location_cover(location_id, width)
