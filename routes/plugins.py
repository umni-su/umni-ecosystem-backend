# Copyright (C) 2025 Mikhail Sazanov
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
from datetime import datetime
from pathlib import Path
import shutil
import uuid

from fastapi import APIRouter, HTTPException, status, Depends, UploadFile, File, Query
from fastapi.responses import FileResponse
from typing import List, Dict, Any, Optional, TYPE_CHECKING, Annotated
from pydantic import BaseModel

from classes.auth.auth import Auth
from classes.devices.device_registry import device_registry
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from config.dependencies import get_ecosystem
from models.device_model_relations import DeviceModelWithRelations
from models.device_netif import DeviceNetifBase
from models.device_scan_model import DeviceScanModel
from models.plugin_model import PluginModel
from repositories.device_repository import DeviceRepository
from repositories.plugin_repository import PluginRepository
from responses.user import UserResponseOut
from services.plugins.catalog import CatalogError, CatalogIndex
from services.plugins.installer import MAX_ARCHIVE_SIZE, PluginInstallError

if TYPE_CHECKING:
    from services.plugins.plugins_service import PluginsService

plugins = APIRouter(prefix="/plugins", tags=["plugins"])


class RegisterDeviceRequest(BaseModel):
    external_id: str


class PluginUpdateModel(BaseModel):
    display_name: Optional[str] = None
    version: Optional[str] = None
    description: Optional[str] = None
    active: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None
    options: Optional[Dict[str, Any]] = None


class PluginToggleModel(BaseModel):
    active: bool


def _require_admin(user: UserResponseOut) -> None:
    if not user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Требуются права администратора",
        )


def _plugin_service() -> "PluginsService":
    ecosystem = get_ecosystem()
    plugin_service = ecosystem.service_runner.get_service_by_name("plugins") if ecosystem.service_runner else None
    if not plugin_service:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Plugin service not initialized",
        )
    return plugin_service


def _version_key(value: str):
    try:
        from packaging.version import Version
        return Version(value)
    except Exception:
        return value


def _store_catalog(service: "PluginsService") -> List[Dict[str, Any]]:
    index = CatalogIndex.model_validate(service.catalog.get_index())
    installed = {p.name: p for p in PluginRepository.get_plugins()}
    result = []
    for item in index.plugins:
        data = item.model_dump()
        installed_plugin = installed.get(item.id)
        data["installed"] = bool(installed_plugin and installed_plugin.installed)
        data["installed_version"] = installed_plugin.version if installed_plugin else None
        data["active"] = installed_plugin.active if installed_plugin else False
        compatible = [v for v in item.versions if v.api_version == 1]
        latest = max(compatible, key=lambda v: _version_key(v.version)) if compatible else None
        data["latest_version"] = latest.version if latest else None
        data["update_available"] = bool(
            data["installed"] and latest and installed_plugin and installed_plugin.version != latest.version
        )
        data["error_message"] = installed_plugin.error_message if installed_plugin else None
        data["versions"] = [v.model_dump() for v in item.versions]
        result.append(data)
    return result


# ==================== МАГАЗИН (литеральные маршруты до /{plugin_id}) ====================

@plugins.get("/store")
async def get_store_catalog(
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    refresh: bool = False,
):
    try:
        service = _plugin_service()
        if refresh:
            service.catalog.get_index(force=True)
        return _store_catalog(service)
    except CatalogError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        Logger.err(f"Error getting plugin store: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to get plugin store")


@plugins.post("/store/refresh")
async def refresh_store_catalog(
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    _require_admin(user)
    try:
        service = _plugin_service()
        service.catalog.get_index(force=True)
        return _store_catalog(service)
    except CatalogError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        Logger.err(f"Error refreshing plugin store: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to refresh plugin store")


@plugins.get("/store/{plugin_id}")
async def get_store_plugin(
    plugin_id: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        for item in _store_catalog(service):
            if item["id"] == plugin_id:
                return item
        raise HTTPException(status_code=404, detail="Plugin not found in store")
    except HTTPException:
        raise
    except CatalogError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        Logger.err(f"Error getting store plugin {plugin_id}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to get store plugin")


@plugins.post("/store/{plugin_id}/install")
def install_store_plugin(
    plugin_id: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    version: Optional[str] = Query(default=None),
):
    _require_admin(user)
    try:
        service = _plugin_service()
        return service.install_from_catalog(plugin_id, version)
    except (PluginInstallError, CatalogError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error installing store plugin {plugin_id}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to install plugin")


@plugins.post("/upload")
async def upload_plugin(
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    file: UploadFile = File(...),
):
    _require_admin(user)
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Нужен ZIP-архив")
    service = _plugin_service()
    upload_dir = service.staging_dir / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / f"{uuid.uuid4().hex}.zip"
    size = 0
    try:
        with open(target, "wb") as output:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ARCHIVE_SIZE:
                    raise HTTPException(status_code=400, detail="Архив слишком большой")
                output.write(chunk)
        import anyio
        result = await anyio.to_thread.run_sync(
            lambda: service.install_from_zip(target, source="local")
        )
        return result
    except PluginInstallError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error uploading plugin: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to install plugin")
    finally:
        try:
            await file.close()
        except Exception:
            pass
        try:
            target.unlink(missing_ok=True)
        except Exception:
            pass


@plugins.get("", response_model=List[PluginModel])
async def get_plugins(
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        return PluginRepository.get_plugins()
    except Exception as e:
        Logger.err(f"Error getting plugins: {str(e)}", LoggerType.PLUGINS)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get plugins",
        )


@plugins.get("/available")
async def get_available_plugins(
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        return service.get_available_plugins()
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error getting available plugins: {str(e)}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to get available plugins")


@plugins.get("/{plugin_id}", response_model=PluginModel)
async def get_plugin(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    plugin = PluginRepository.get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plugin not found")
    return plugin


@plugins.post("/{plugin_name}/install", status_code=status.HTTP_201_CREATED)
async def install_plugin(
    plugin_name: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    force: bool = False,
):
    _require_admin(user)
    service = _plugin_service()
    plugin = PluginRepository.get_plugin_by_name(plugin_name)
    if isinstance(plugin, PluginModel) and plugin.is_core:
        raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
    success = service.install_plugin(plugin_name, force=force)
    if not success:
        raise HTTPException(status_code=400, detail="Failed to install plugin")
    action = "reinstalled" if force else "installed"
    return {"message": f"Plugin {plugin_name} {action} successfully"}


@plugins.post("/{plugin_name}/reinstall")
async def reinstall_plugin(
    plugin_name: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    _require_admin(user)
    service = _plugin_service()
    plugin = PluginRepository.get_plugin_by_name(plugin_name)
    if isinstance(plugin, PluginModel) and plugin.is_core:
        raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
    if not service.install_plugin(plugin_name, force=True):
        raise HTTPException(status_code=400, detail="Failed to reinstall plugin")
    return {"message": f"Plugin {plugin_name} reinstalled successfully"}


@plugins.patch("/{plugin_id}", response_model=PluginModel)
async def update_plugin(
    plugin_id: int,
    update_data: PluginUpdateModel,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    _require_admin(user)
    service = _plugin_service()
    current_plugin = PluginRepository.get_plugin(plugin_id)
    if not current_plugin:
        raise HTTPException(status_code=404, detail="Plugin not found")
    if current_plugin.is_core:
        raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
    updated_plugin = PluginRepository.patch_plugin(plugin_id, update_data.model_dump(exclude_unset=True))
    if not updated_plugin:
        raise HTTPException(status_code=400, detail="Failed to update plugin")
    if not service.refresh_plugin(current_plugin.name):
        Logger.warn(
            f"Plugin {current_plugin.name} updated in DB but failed to refresh in service",
            LoggerType.PLUGINS,
        )
    return updated_plugin


@plugins.post("/{plugin_id}/toggle")
async def toggle_plugin(
    plugin_id: int,
    toggle_data: PluginToggleModel,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    _require_admin(user)
    service = _plugin_service()
    plugin = PluginRepository.get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=404, detail="Plugin not found")
    if plugin.is_core:
        raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
    success = service.toggle_plugin(plugin.name, toggle_data.active)
    if not success:
        updated = PluginRepository.get_plugin(plugin_id)
        detail = (updated.error_message if updated and updated.error_message else
                  f"Failed to {'start' if toggle_data.active else 'stop'} plugin")
        raise HTTPException(status_code=400, detail=detail)
    action = "started" if toggle_data.active else "stopped"
    return {"message": f"Plugin {plugin.name} {action} successfully"}


@plugins.delete("/{plugin_id}")
async def delete_plugin(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    purge: bool = Query(default=False, description="Удалить также данные плагина"),
):
    _require_admin(user)
    service = _plugin_service()
    plugin = PluginRepository.get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=404, detail="Plugin not found")
    if plugin.is_core:
        raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
    try:
        service.uninstall_plugin(plugin.name, purge=purge)
    except PluginInstallError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    message = (
        f"Plugin {plugin.name} and all data deleted successfully"
        if purge else f"Plugin {plugin.name} removed (data preserved)"
    )
    return {"message": message}


@plugins.get("/{plugin_id}/status")
async def get_plugin_status(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    service = _plugin_service()
    plugin = PluginRepository.get_plugin(plugin_id)
    if not plugin:
        raise HTTPException(status_code=404, detail="Plugin not found")
    status_info = service.get_plugin_status(plugin.name) or {"status": "not_loaded"}
    return {"plugin_id": plugin_id, "plugin_name": plugin.name, **status_info}


@plugins.get("/{plugin_name}/logo")
async def get_plugin_logo(
    plugin_name: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin_by_name(plugin_name)
        if not plugin:
            raise HTTPException(status_code=404, detail="Plugin not found")
        plugin_dir = service.plugins_dir / plugin.directory / plugin_name
        logo_path = plugin_dir / "logo.png"
        default_logo_path = service.plugins_dir / "default.png"
        if logo_path.exists():
            return FileResponse(
                str(logo_path),
                media_type="image/png",
                filename=f"{plugin_name}_logo.png",
                content_disposition_type="inline",
                headers={"Cache-Control": "public, max-age=3600"},
            )
        if default_logo_path.exists():
            return FileResponse(
                str(default_logo_path),
                media_type="image/png",
                filename="default_logo.png",
                content_disposition_type="inline",
            )
        raise HTTPException(status_code=404, detail="Logo not found")
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error getting logo for {plugin_name}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to get plugin logo")


@plugins.get("/{plugin_name}/readme")
async def get_plugin_readme(
    plugin_name: str,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    service = _plugin_service()
    plugin = PluginRepository.get_plugin_by_name(plugin_name)
    if not plugin:
        raise HTTPException(status_code=404, detail="Plugin not found")
    plugin_dir = service.plugins_dir / plugin.directory / plugin_name
    readme_path = plugin_dir / "README.md"
    if not readme_path.is_file():
        raise HTTPException(status_code=404, detail="README not found")
    try:
        return {"content": readme_path.read_text(encoding="utf-8")}
    except Exception as e:
        Logger.err(f"Error reading README for {plugin_name}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to read plugin README")


@plugins.post("/{plugin_id}/scan", response_model=List[DeviceScanModel])
async def scan_plugin_devices(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(404, "Plugin not found")
        plugin_instance = service.get_plugin_by_name(plugin.name)
        if not plugin_instance:
            raise HTTPException(400, "Plugin is not running")
        if not hasattr(plugin_instance, "scan_devices"):
            raise HTTPException(400, "Plugin does not support scanning")
        devices = plugin_instance.scan_devices()
        for i, device in enumerate(devices):
            orm_device = DeviceRepository.get_device_by_external_id(device.external_id)
            devices[i].exists = isinstance(orm_device, DeviceModelWithRelations)
        device_registry.store_scan_results(plugin_id, devices)
        Logger.info(
            f"Plugin {plugin.name} scanned {len(devices)} devices (cached for 5 min)",
            LoggerType.PLUGINS,
        )
        return devices
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Scan error: {e}", LoggerType.PLUGINS)
        raise HTTPException(500, f"Scan failed: {str(e)}")


@plugins.post("/{plugin_id}/devices")
async def register_scanned_device(
    plugin_id: int,
    request: RegisterDeviceRequest,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(404, "Plugin not found")
        cached_devices = device_registry.get_scanned_devices(plugin_id)
        if not cached_devices:
            raise HTTPException(400, "No scan results. Run /scan first.")
        device_data = None
        for cached in cached_devices:
            if cached.external_id == request.external_id:
                device_data = cached
                break
        if not device_data:
            raise HTTPException(404, f"Device '{request.external_id}' not found in scan results")
        existing = DeviceRepository.get_device_by_name(device_data.external_id)
        if existing:
            raise HTTPException(409, f"Device '{device_data.external_id}' already exists")
        device = device_registry.register_device(
            plugin_id=device_data.plugin_id,
            external_id=device_data.external_id,
            name=device_data.name,
            device_type=plugin.name,
            capabilities=device_data.capabilities or [],
        )
        if not device:
            raise HTTPException(500, "Failed to register device")
        if device_data.ip:
            device_registry.ip_store.set_ip(device.id, device_data.ip)
        if device_data.networks:
            for net in device_data.networks:
                ni = DeviceNetifBase(
                    device_id=device.id,
                    name=net.name,
                    mac=net.mac,
                    ip=net.ip,
                    mask=net.mask,
                    gw=net.gw,
                    last_sync=datetime.now(),
                )
                DeviceRepository.save_network_interface(ni)
        return {
            "message": "Device registered successfully",
            "device_id": device.id,
            "external_id": device.external_id,
            "name": device.name,
        }
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Registration error: {e}", LoggerType.PLUGINS)
        raise HTTPException(500, str(e))


@plugins.post("/{plugin_id}/sensors/cleanup")
async def cleanup_plugin_sensors(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(404, "Plugin not found")
        plugin_instance = service.get_plugin_by_name(plugin.name)
        if not plugin_instance:
            raise HTTPException(400, "Plugin is not running")
        if not hasattr(plugin_instance, "cleanup_sensors"):
            raise HTTPException(400, "Plugin does not support sensor cleanup")
        return plugin_instance.cleanup_sensors()
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Cleanup error: {e}", LoggerType.PLUGINS)
        raise HTTPException(500, f"Cleanup failed: {str(e)}")


@plugins.get("/{plugin_id}/schema")
async def get_plugin_schema(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(status_code=404, detail="Plugin not found")
        schema = service.get_plugin_config_schema(plugin.name)
        if schema is None:
            raise HTTPException(status_code=502, detail="Плагин не смог отдать схему конфигурации")
        return schema
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error getting plugin schema {plugin_id}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to get plugin schema")


@plugins.post("/{plugin_id}/schema")
def save_plugin_schema(
    plugin_id: int,
    model: Dict[str, Any],
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
):
    _require_admin(user)
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(status_code=404, detail="Plugin not found")
        config = ((model or {}).get("config") or {}).get("schema")
        if config is None:
            raise HTTPException(status_code=400, detail="Не передана конфигурация плагина")
        if not service.update_plugin_config(plugin.name, config):
            raise HTTPException(status_code=400, detail="Некорректная конфигурация плагина")
        return service.get_plugin_config_schema(plugin.name)
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error saving plugin schema {plugin_id}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail="Failed to save plugin schema")


@plugins.post("/{plugin_id}/execute")
def execute_plugin(
    plugin_id: int,
    user: Annotated[UserResponseOut, Depends(Auth.get_current_active_user)],
    data: Optional[Dict[str, Any]] = None,
):
    _require_admin(user)
    try:
        service = _plugin_service()
        plugin = PluginRepository.get_plugin(plugin_id)
        if not plugin:
            raise HTTPException(status_code=404, detail="Plugin not found")
        if plugin.is_core:
            raise HTTPException(status_code=403, detail="Core plugins do not support any actions")
        if not plugin.active:
            raise HTTPException(status_code=400, detail="Plugin is not active")
        result = service.execute_plugin(plugin.name, data)
        return {"result": result}
    except HTTPException:
        raise
    except Exception as e:
        Logger.err(f"Error executing plugin {plugin_id}: {e}", LoggerType.PLUGINS)
        raise HTTPException(status_code=500, detail=f"Plugin execution failed: {str(e)}")
