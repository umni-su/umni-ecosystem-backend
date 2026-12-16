#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <https://www.gnu.org/licenses/>.

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from classes.auth.auth import Auth
from classes.l10n.l10n import _
from classes.permissions.permission_decorators import register_category_permissions
from classes.permissions.permission_dependency import check_permission
from classes.widgets.service import DashboardService
from models.dashboard_model import (
    DashboardCreateModel,
    DashboardDataRequestModel,
    DashboardLayoutItemModel,
    DashboardModel,
    DashboardUpdateModel,
    DashboardWidgetCreateModel,
    DashboardWidgetDataModel,
    DashboardWidgetUpdateModel,
)
from repositories.dashboard_repository import DashboardRepository
from responses.user import UserResponseOut

dashboards = APIRouter(
    prefix='/dashboards',
    tags=['dashboards']
)

register_category_permissions(
    category_code='dashboards',
    category_name=_('Dashboards'),
    permissions=[
        {
            'code': 'dashboards:manage',
            'name': _('Manage dashboards'),
            'description': _('Allow to edit dashboards and their widgets')
        }
    ]
)


@dashboards.get('/catalog')
def get_widget_catalog(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    permissions = DashboardService.get_permissions(user)
    return {
        'can_manage': DashboardService.can_manage(permissions),
        'widgets': DashboardService.catalog(permissions),
    }


# Обязательно ДО /{dashboard_id}: Starlette матчит роуты в порядке регистрации.
@dashboards.get('/default', response_model=DashboardModel)
def get_default_dashboard(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    dashboard = DashboardRepository.get_default_dashboard()
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return dashboard


@dashboards.get('', response_model=list[DashboardModel])
def get_dashboards(
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    return DashboardRepository.get_dashboards()


@dashboards.post('', response_model=DashboardModel)
def create_dashboard(
        model: DashboardCreateModel,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    model.slug = DashboardService.normalize_slug(model.slug or model.name)
    if not model.slug:
        raise HTTPException(status_code=400, detail=_('Dashboard slug is required'))
    try:
        dashboard = DashboardRepository.create_dashboard(model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if dashboard is None:
        raise HTTPException(status_code=400, detail=_('Error creating dashboard'))
    return dashboard


@dashboards.get('/{dashboard_id}', response_model=DashboardModel)
def get_dashboard(
        dashboard_id: int,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    dashboard = DashboardRepository.get_dashboard(dashboard_id)
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return dashboard


@dashboards.put('/{dashboard_id}', response_model=DashboardModel)
def update_dashboard(
        dashboard_id: int,
        model: DashboardUpdateModel,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    model.slug = DashboardService.normalize_slug(model.slug or model.name)
    if not model.slug:
        raise HTTPException(status_code=400, detail=_('Dashboard slug is required'))
    try:
        dashboard = DashboardRepository.update_dashboard(dashboard_id, model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return dashboard


@dashboards.delete('/{dashboard_id}')
def delete_dashboard(
        dashboard_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    if not DashboardRepository.delete_dashboard(dashboard_id):
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return {'success': True}


@dashboards.post('/{dashboard_id}/widgets', response_model=DashboardModel)
def create_dashboard_widget(
        dashboard_id: int,
        model: DashboardWidgetCreateModel,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    try:
        dashboard = DashboardService.create_widget(dashboard_id, model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return dashboard


@dashboards.put('/{dashboard_id}/widgets/{widget_id}', response_model=DashboardModel)
def update_dashboard_widget(
        dashboard_id: int,
        widget_id: int,
        model: DashboardWidgetUpdateModel,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    try:
        dashboard = DashboardService.update_widget(dashboard_id, widget_id, model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Widget not found'))
    return dashboard


@dashboards.delete('/{dashboard_id}/widgets/{widget_id}', response_model=DashboardModel)
def delete_dashboard_widget(
        dashboard_id: int,
        widget_id: int,
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    dashboard = DashboardRepository.delete_widget(dashboard_id, widget_id)
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Widget not found'))
    return dashboard


@dashboards.put('/{dashboard_id}/layout', response_model=DashboardModel)
def save_dashboard_layout(
        dashboard_id: int,
        items: list[DashboardLayoutItemModel],
        user: Annotated[UserResponseOut, Depends(check_permission('dashboards:manage'))],
):
    try:
        dashboard = DashboardRepository.save_layout(dashboard_id, items)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    return dashboard


@dashboards.post('/{dashboard_id}/data', response_model=list[DashboardWidgetDataModel])
def get_dashboard_data(
        dashboard_id: int,
        body: DashboardDataRequestModel,
        user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    dashboard = DashboardRepository.get_dashboard(dashboard_id)
    if dashboard is None:
        raise HTTPException(status_code=404, detail=_('Dashboard not found'))
    permissions = DashboardService.get_permissions(user)
    return DashboardService.fetch_dashboard_data(dashboard, body, permissions)
