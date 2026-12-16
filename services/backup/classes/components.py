#  Copyright (C) 2026 Mikhail Sazanov
#  #
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

import os
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import selectinload
from sqlmodel import SQLModel, select

from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from classes.storages.path_map import path_map
import database.entities_imports  # noqa: F401
from database.session import read_session
from models.backup_model import BackupComponentModel, Selection
from services.backup.classes.errors import BackupCancelled


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise BackupCancelled('Cancelled by user')


@dataclass
class FileEntry:
    component: str
    name: str
    target: str
    size: int


@dataclass
class ComponentDef:
    id: str
    name: str
    description: str
    tables: list[str]
    has_data: bool = True
    has_files: bool = False
    depends_on: list[str] | None = None
    collect_files: Callable[[list[str], Selection], list[FileEntry]] | None = None

    def to_model(self, tables: list[str]) -> BackupComponentModel:
        return BackupComponentModel(
            id=self.id,
            name=self.name,
            description=self.description,
            has_data=self.has_data,
            has_files=self.has_files,
            tables=tables,
            depends_on=self.depends_on or [],
        )


def _existing_file(path: str | None, seen: set[str]) -> str | None:
    if not path:
        return None
    resolved = path_map.resolve(path) or path
    if not os.path.isabs(resolved):
        resolved = os.path.abspath(resolved)
    resolved = os.path.abspath(resolved)
    if resolved in seen:
        return None
    if os.path.islink(resolved) or not os.path.isfile(resolved):
        return None
    return resolved


def _walk_files(root: str, seen: set[str], exclude_roots: list[str], cancel_event=None) -> list[str]:
    result = []
    if not root or not os.path.isdir(root):
        return result
    root_abs = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root_abs):
        _check_cancel(cancel_event)
        current = os.path.abspath(dirpath)
        dirnames[:] = [
            d for d in dirnames
            if not os.path.islink(os.path.join(current, d))
            and not any(
                os.path.abspath(os.path.join(current, d)).startswith(os.path.abspath(ex))
                for ex in exclude_roots if ex
            )
        ]
        if any(current.startswith(os.path.abspath(ex)) for ex in exclude_roots if ex):
            continue
        for filename in filenames:
            full = os.path.join(current, filename)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            full_abs = os.path.abspath(full)
            if any(full_abs.startswith(os.path.abspath(ex)) for ex in exclude_roots if ex):
                continue
            if full_abs not in seen:
                result.append(full_abs)
    return result


def _add_entry(entries: list[FileEntry], component: str, path: str | None, seen: set[str]):
    resolved = _existing_file(path, seen)
    if resolved:
        seen.add(resolved)
        try:
            size = os.path.getsize(resolved)
        except OSError:
            return
        idx = len(entries)
        safe_name = os.path.basename(resolved).replace('\\', '_').replace('/', '_')
        entries.append(FileEntry(
            component=component,
            name=f'files/{component}/{idx:06d}_{safe_name}',
            target=resolved,
            size=size,
        ))


def _collect_devices_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    from entities.device import DeviceEntity
    entries: list[FileEntry] = []
    seen: set[str] = set()
    app_storage = os.path.abspath('./storage')
    with read_session() as sess:
        devices = sess.exec(select(DeviceEntity)).all()
    for device in devices:
        _check_cancel(cancel_event)
        device_dir = os.path.join(app_storage, 'devices', str(device.id))
        if os.path.isdir(device_dir):
            for name in os.listdir(device_dir):
                full = os.path.join(device_dir, name)
                if os.path.isfile(full):
                    _add_entry(entries, 'devices', full, seen)
        _add_entry(entries, 'devices', device.photo, seen)
    return entries


def _collect_sensors_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    from entities.sensor_entity import SensorEntity
    entries: list[FileEntry] = []
    seen: set[str] = set()
    app_storage = os.path.abspath('./storage')
    with read_session() as sess:
        sensors = sess.exec(select(SensorEntity)).all()
    for sensor in sensors:
        _check_cancel(cancel_event)
        if sensor.device_id is not None:
            sensor_dir = os.path.join(
                app_storage, 'devices', str(sensor.device_id), 'sensors', str(sensor.id)
            )
            for path in _walk_files(sensor_dir, seen, exclude_roots, cancel_event):
                _add_entry(entries, 'sensors', path, seen)
        _add_entry(entries, 'sensors', sensor.photo, seen)
    return entries


def _collect_locations_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    from entities.location import LocationEntity
    entries: list[FileEntry] = []
    seen: set[str] = set()
    app_storage = os.path.abspath('./storage')
    with read_session() as sess:
        locations = sess.exec(select(LocationEntity)).all()
    for location in locations:
        _check_cancel(cancel_event)
        location_dir = os.path.join(app_storage, 'locations', str(location.id))
        for path in _walk_files(location_dir, seen, exclude_roots, cancel_event):
            _add_entry(entries, 'locations', path, seen)
        _add_entry(entries, 'locations', location.photo, seen)
    return entries


def _camera_storage_path(camera) -> str | None:
    try:
        if camera.storage is None:
            return None
        return StorageFacade.local_path(camera.storage)
    except Exception:
        return None


def _collect_cameras_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    from entities.camera import CameraEntity
    entries: list[FileEntry] = []
    seen: set[str] = set()
    with read_session() as sess:
        cameras = sess.exec(
            select(CameraEntity).options(selectinload(CameraEntity.storage))
        ).all()
    for camera in cameras:
        _check_cancel(cancel_event)
        root = _camera_storage_path(camera)
        if not root:
            continue
        if camera.cover:
            _add_entry(entries, 'cameras', os.path.join(root, camera.cover), seen)
        camera_dir = os.path.join(root, str(camera.id))
        for sub in (
            os.path.join('recordings', 'stream'),
            os.path.join('screenshots', 'stream'),
        ):
            for path in _walk_files(os.path.join(camera_dir, sub), seen, exclude_roots, cancel_event):
                _add_entry(entries, 'cameras', path, seen)
    return entries


def _collect_events_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    from entities.camera_event import CameraEventEntity
    from entities.camera import CameraEntity
    entries: list[FileEntry] = []
    seen: set[str] = set()
    with read_session() as sess:
        events = sess.exec(
            select(CameraEventEntity).options(selectinload(CameraEventEntity.recording))
        ).all()
        cameras = sess.exec(
            select(CameraEntity).options(selectinload(CameraEntity.storage))
        ).all()
    for event in events:
        _check_cancel(cancel_event)
        _add_entry(entries, 'camera_events', path_map.resolve(event.resized) or event.resized, seen)
        _add_entry(entries, 'camera_events', path_map.resolve(event.original) or event.original, seen)
        if event.recording is not None and event.recording.path:
            _add_entry(entries, 'camera_events', event.recording.path, seen)
    for camera in cameras:
        _check_cancel(cancel_event)
        root = _camera_storage_path(camera)
        if not root:
            continue
        camera_dir = os.path.join(root, str(camera.id))
        for sub in (
            os.path.join('recordings', 'motions'),
            os.path.join('recordings', 'rules'),
            os.path.join('screenshots', 'motions'),
            os.path.join('screenshots', 'rules'),
        ):
            for path in _walk_files(os.path.join(camera_dir, sub), seen, exclude_roots, cancel_event):
                _add_entry(entries, 'camera_events', path, seen)
    return entries


def _collect_logs_files(exclude_roots: list[str], selection: Selection, cancel_event=None) -> list[FileEntry]:
    entries: list[FileEntry] = []
    seen: set[str] = set()
    logs_dir = os.path.abspath('./logs')
    for path in _walk_files(logs_dir, seen, exclude_roots, cancel_event):
        _add_entry(entries, 'logs', path, seen)
    return entries


COMPONENTS: list[ComponentDef] = [
    ComponentDef(
        id='devices',
        name='Devices',
        description='Devices, network interfaces and device files',
        tables=['devices', 'device_network_interfaces'],
        has_files=True,
        collect_files=_collect_devices_files,
    ),
    ComponentDef(
        id='sensors',
        name='Sensors',
        description='Sensors and sensor files',
        tables=['device_sensors'],
        has_files=True,
        depends_on=['devices'],
        collect_files=_collect_sensors_files,
    ),
    ComponentDef(
        id='sensor_history',
        name='Sensor history',
        description='Sensor measurement history',
        tables=['device_sensors_history'],
        has_files=False,
        depends_on=['sensors'],
    ),
    ComponentDef(
        id='locations',
        name='Locations',
        description='Locations and location files',
        tables=['locations'],
        has_files=True,
        collect_files=_collect_locations_files,
    ),
    ComponentDef(
        id='cameras',
        name='Cameras',
        description='Cameras, areas, stream recordings and camera files',
        tables=['cameras', 'camera_areas', 'camera_recordings'],
        has_files=True,
        depends_on=['locations'],
        collect_files=_collect_cameras_files,
    ),
    ComponentDef(
        id='camera_events',
        name='Camera events',
        description='Camera events and event media files',
        tables=['camera_events'],
        has_files=True,
        depends_on=['cameras'],
        collect_files=_collect_events_files,
    ),
    ComponentDef(
        id='logs',
        name='Logs',
        description='Database logs and log files',
        tables=['logs'],
        has_files=True,
        collect_files=_collect_logs_files,
    ),
]

SYSTEM_COMPONENT_ID = 'system'
DOMAIN_TABLE_NAMES = {t for comp in COMPONENTS for t in comp.tables}


def get_all_tables() -> list[str]:
    return sorted(SQLModel.metadata.tables.keys())


def get_system_tables() -> list[str]:
    return [t for t in get_all_tables() if t not in DOMAIN_TABLE_NAMES]


def get_component_defs() -> list[ComponentDef]:
    result = list(COMPONENTS)
    system_tables = get_system_tables()
    result.append(ComponentDef(
        id=SYSTEM_COMPONENT_ID,
        name='System',
        description='Users, roles, settings, rules, notifications, widgets, storages and other system tables',
        tables=system_tables,
        has_files=False,
    ))
    return result


def get_component(component_id: str) -> ComponentDef | None:
    for comp in get_component_defs():
        if comp.id == component_id:
            return comp
    return None


def list_components() -> list[BackupComponentModel]:
    return [comp.to_model(comp.tables) for comp in get_component_defs()]


def validate_registry() -> list[str]:
    all_tables = set(get_all_tables())
    assigned: dict[str, str] = {}
    errors = []
    for comp in get_component_defs():
        for table in comp.tables:
            if table in assigned:
                errors.append(f"Table '{table}' assigned to both '{assigned[table]}' and '{comp.id}'")
            assigned[table] = comp.id
            if table not in all_tables:
                errors.append(f"Unknown table '{table}' in component '{comp.id}'")
    for table in all_tables:
        if table not in assigned:
            errors.append(f"Table '{table}' is not assigned to any component")
    return errors


def normalize_selection(preset: str | None, selection: Selection | None) -> tuple[str, Selection]:
    defs = {comp.id: comp for comp in get_component_defs()}
    if not preset or preset == 'full':
        result = {
            comp.id: {'data': comp.has_data, 'files': comp.has_files}
            for comp in defs.values()
        }
        return 'full', result
    if selection is None:
        raise ValueError('Selection is required for custom backup')

    result: Selection = {}
    for comp_id, flags in (selection or {}).items():
        if comp_id not in defs:
            raise ValueError(f"Unknown component: {comp_id}")
        comp = defs[comp_id]
        data = bool(flags.get('data')) and comp.has_data
        files = bool(flags.get('files')) and comp.has_files
        if bool(flags.get('data')) and not comp.has_data:
            raise ValueError(f"Component '{comp_id}' has no data")
        if bool(flags.get('files')) and not comp.has_files:
            raise ValueError(f"Component '{comp_id}' has no files")
        if not data and not files:
            continue
        result[comp_id] = {'data': data, 'files': files}
    if not result:
        raise ValueError('Nothing selected for backup')
    return 'custom', result


def selected_tables(preset: str, selection: Selection) -> list[str]:
    if preset == 'full':
        return get_all_tables()
    defs = {comp.id: comp for comp in get_component_defs()}
    tables = []
    for comp_id, flags in selection.items():
        if flags.get('data') and comp_id in defs:
            tables.extend(defs[comp_id].tables)
    return sorted(set(tables))


def selected_components(selection: Selection, files: bool = False) -> list[ComponentDef]:
    defs = {comp.id: comp for comp in get_component_defs()}
    result = []
    for comp_id, flags in selection.items():
        comp = defs.get(comp_id)
        if not comp:
            continue
        if files and not flags.get('files'):
            continue
        result.append(comp)
    return result


def collect_files(selection: Selection, exclude_roots: list[str] | None = None, cancel_event=None) -> list[FileEntry]:
    exclude_roots = [ex for ex in (exclude_roots or []) if ex]
    entries: list[FileEntry] = []
    seen: set[str] = set()
    for comp in selected_components(selection, files=True):
        _check_cancel(cancel_event)
        if not comp.collect_files:
            continue
        try:
            comp_entries = comp.collect_files(exclude_roots, selection, cancel_event)
        except BackupCancelled:
            raise
        except Exception as e:
            Logger.err(f"Failed to collect files for component '{comp.id}': {e}", LoggerType.BACKUP)
            raise
        for entry in comp_entries:
            if entry.target in seen:
                continue
            seen.add(entry.target)
            entries.append(entry)
    return entries
