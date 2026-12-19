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

import time
from datetime import datetime

from classes.events.event_bus import event_bus
from classes.events.event_types import EventType
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.facade import StorageFacade
from classes.storages.status import StorageStatusRegistry
from classes.storages.storage_factory import StorageFactory
from classes.websockets.messages.ws_message_storage_size import WebsocketMessageStorageSize
from classes.websockets.websockets import WebSockets
from config.settings import settings
from models.storage_model import StorageModel
from repositories.storage_repository import StorageRepository
from services.base_service import BaseService


class StorageService(BaseService):
    name = 'storage'
    title = 'Storage service'
    description = 'Checks storage availability and usage'

    def metrics(self) -> dict:
        storages = StorageRepository.get_storages()
        active = [storage for storage in storages if storage.active]
        online = 0
        offline = 0
        unchecked = 0
        errors = []
        last_checked = None
        for storage in active:
            status = StorageStatusRegistry.get(storage.id)
            if status is None or status.online is None:
                unchecked += 1
            elif status.online:
                online += 1
            else:
                offline += 1
                if status.last_error:
                    errors.append(f"{storage.name}: {status.last_error}")
            if status and status.checked_at and (last_checked is None or status.checked_at > last_checked):
                last_checked = status.checked_at
        return {
            'storages_total': len(storages),
            'storages_active': len(active),
            'storages_online': online,
            'storages_offline': offline,
            'storages_unchecked': unchecked,
            'last_checked_at': last_checked,
            'check_interval_seconds': max(1, int(settings.STORAGE_CHECK_INTERVAL or 30)),
            'offline_errors': errors,
        }

    @classmethod
    def check_one(
            cls,
            storage: StorageModel,
            force_usage: bool = False,
            manual: bool = False,
    ) -> StorageModel:
        driver = None
        try:
            driver = StorageFacade.driver(storage)
            ok, error = driver.check()
        except Exception as e:
            ok, error = False, str(e)

        previous = StorageStatusRegistry.get(storage.id)
        now = datetime.now()
        usage = None
        usage_checked_at = previous.usage_checked_at if previous else None

        if ok and driver is not None:
            interval = max(1, int(settings.STORAGE_USAGE_INTERVAL or 300))
            need_usage = (
                    force_usage
                    or previous is None
                    or usage_checked_at is None
                    or (now - usage_checked_at).total_seconds() >= interval
            )
            if need_usage:
                usage = driver.usage()
                usage_checked_at = now
            else:
                usage = previous.usage

        status, previous = StorageStatusRegistry.update(
            storage.id,
            ok,
            error,
            usage,
            usage_checked_at,
        )
        updated = storage.model_copy(update={
            "capabilities": sorted(StorageFactory.capabilities_for(storage.type)),
            "online": status.online,
            "last_error": status.last_error,
            "checked_at": status.checked_at,
        })

        if ok and usage:
            try:
                WebSockets.send_broadcast(
                    WebsocketMessageStorageSize(
                        storage_id=storage.id,
                        storage_path=storage.path,
                        size=usage.get('used', 0),
                        usage=usage,
                    )
                )
            except Exception as e:
                Logger.err(f"Failed to broadcast storage size: {e}", LoggerType.STORAGES)

        initial = previous is None or previous.online is None
        changed = previous is not None and previous.online is not None and previous.online != ok
        label = f"Storage '{storage.name}' ({storage.type})"

        if initial:
            if ok:
                Logger.info(f"{label} is online", LoggerType.STORAGES)
            else:
                Logger.warn(f"{label} is offline: {error}", LoggerType.STORAGES)
        elif changed:
            event_type = EventType.STORAGE_ONLINE if ok else EventType.STORAGE_OFFLINE
            if ok:
                Logger.info(f"{label} is online", LoggerType.STORAGES)
            else:
                Logger.warn(f"{label} is offline: {error}", LoggerType.STORAGES)
            event_bus.publish(event_type, storage=updated)
        elif manual:
            if ok:
                Logger.info(f"{label} check: online", LoggerType.STORAGES)
            else:
                Logger.warn(f"{label} check: offline: {error}", LoggerType.STORAGES)

        return updated

    def run(self):
        while self.running:
            try:
                storages = StorageRepository.get_storages()
                for storage in storages:
                    if not storage.active:
                        continue
                    try:
                        self.check_one(storage)
                    except Exception as e:
                        Logger.err(
                            f"Storage '{storage.name}' check failed: {e}",
                            LoggerType.STORAGES
                        )
            except Exception as e:
                Logger.err(f"Storage service poll failed: {e}", LoggerType.STORAGES)

            interval = max(1, int(settings.STORAGE_CHECK_INTERVAL or 30))
            for _ in range(interval):
                if not self.running:
                    break
                time.sleep(1)
