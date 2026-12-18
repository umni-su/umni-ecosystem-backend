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

from fastapi import APIRouter, Depends, HTTPException

from classes.l10n.l10n import _
from classes.permissions.permission_decorators import register_category_permissions
from classes.permissions.permission_dependency import check_permission
from models.presence_model import (
    PresenceBindingInput,
    PresenceRuleInput,
    PresenceZoneAliasInput,
    PresenceZoneAliasModel,
    PresenceZoneInput,
    PresenceZoneModel,
)
from repositories.presence_repository import PresenceRepository
from responses.success import SuccessResponse
from responses.user import UserResponseOut

tag = "presence"
presence = APIRouter(
    prefix='/presence',
    tags=[tag]
)

register_category_permissions(
    category_code=tag,
    category_name=_('Presence management'),
    permissions=[
        {
            "code": "presence:view",
            "name": _("View presence"),
            "description": _("View presence zones, bindings and rules")
        },
        {
            "code": "presence:manage",
            "name": _("Manage presence"),
            "description": _("Create and edit presence zones, bindings and rules")
        },
        {
            "code": "presence:voice",
            "name": _("Use voice assistant"),
            "description": _("Ask the presence assistant and use safe voice commands")
        }
    ]
)


@presence.get('/zones', response_model=list[PresenceZoneModel])
def get_presence_zones(
        user: Annotated[UserResponseOut, Depends(check_permission("presence:view"))]
):
    return PresenceRepository.get_zones()


@presence.post('/zones', response_model=PresenceZoneModel)
def create_presence_zone(
        model: PresenceZoneInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.create_zone(model)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.get('/zones/{zone_id}', response_model=PresenceZoneModel)
def get_presence_zone(
        zone_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:view"))]
):
    zone = PresenceRepository.get_zone(zone_id)
    if zone is None:
        raise HTTPException(status_code=404, detail="Presence zone not found")
    return zone


@presence.put('/zones/{zone_id}', response_model=PresenceZoneModel)
def update_presence_zone(
        zone_id: int,
        model: PresenceZoneInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.update_zone(zone_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.delete('/zones/{zone_id}', response_model=SuccessResponse)
def delete_presence_zone(
        zone_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    if not PresenceRepository.delete_zone(zone_id):
        raise HTTPException(status_code=404, detail="Presence zone not found")
    return SuccessResponse(success=True)


@presence.post('/zones/{zone_id}/bindings', response_model=PresenceZoneModel)
def add_presence_binding(
        zone_id: int,
        model: PresenceBindingInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.add_binding(zone_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.put('/zones/{zone_id}/bindings/{binding_id}', response_model=PresenceZoneModel)
def update_presence_binding(
        zone_id: int,
        binding_id: int,
        model: PresenceBindingInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.update_binding(zone_id, binding_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.delete('/zones/{zone_id}/bindings/{binding_id}', response_model=PresenceZoneModel)
def delete_presence_binding(
        zone_id: int,
        binding_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.delete_binding(zone_id, binding_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@presence.post('/zones/{zone_id}/rules', response_model=PresenceZoneModel)
def add_presence_rule(
        zone_id: int,
        model: PresenceRuleInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.add_rule(zone_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@presence.put('/zones/{zone_id}/rules/{rule_id}', response_model=PresenceZoneModel)
def update_presence_rule(
        zone_id: int,
        rule_id: int,
        model: PresenceRuleInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.update_rule(zone_id, rule_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@presence.delete('/zones/{zone_id}/rules/{rule_id}', response_model=PresenceZoneModel)
def delete_presence_rule(
        zone_id: int,
        rule_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.delete_rule(zone_id, rule_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@presence.get('/zones/{zone_id}/aliases', response_model=list[PresenceZoneAliasModel])
def get_presence_zone_aliases(
        zone_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:view"))]
):
    try:
        return PresenceRepository.get_aliases(zone_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@presence.post('/zones/{zone_id}/aliases', response_model=PresenceZoneModel)
def add_presence_zone_alias(
        zone_id: int,
        model: PresenceZoneAliasInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.add_alias(zone_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.put('/zones/{zone_id}/aliases/{alias_id}', response_model=PresenceZoneModel)
def update_presence_zone_alias(
        zone_id: int,
        alias_id: int,
        model: PresenceZoneAliasInput,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.update_alias(zone_id, alias_id, model)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@presence.delete('/zones/{zone_id}/aliases/{alias_id}', response_model=PresenceZoneModel)
def delete_presence_zone_alias(
        zone_id: int,
        alias_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission("presence:manage"))]
):
    try:
        return PresenceRepository.delete_alias(zone_id, alias_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
