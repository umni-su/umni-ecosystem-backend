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

from typing import Any

from classes.events.event_bus import event_bus
from classes.events.event_types import EventType
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.rules.rule_context import (
    RuleContext,
    RuleArtifact,
    public_event_url,
    public_media_url,
)
from classes.rules.rule_execution_tracker import RuleExecutionTracker
from classes.rules.rule_executor import RuleExecutor
from classes.rules.rules_store import rules_triggers_store
from classes.thread.task_manager import TaskManager
from entities.enums.camera_record_type_enum import CameraRecordTypeEnum
from models.camera_event_model import CameraEventModel
from models.camera_model import CameraModelWithRelations
from models.device_model import DeviceModel
from models.rule_model import RuleModel, RuleNodeTypeKeys
from models.sensor_model import SensorModelWithDevice
from models.storage_model import StorageModel
from repositories.camera_events_repository import CameraEventsRepository
from repositories.rule_execution_repository import RuleExecutionRepository
from repositories.rules_repository import RulesRepository
from services.base_service import BaseService

"""
Сервис-класс обработки правил автоматизаций
с регистрацией подписки на события триггеров автоматизации
"""


class RuleService(BaseService):
    name = "rule"
    title = 'Rules service'
    description = 'Subscribes to events and executes automation rules'
    task_manager: TaskManager | None = None
    execution_tracker = RuleExecutionTracker()

    def health(self) -> tuple[bool, str | None]:
        if not self.running:
            return False, 'Service is stopped'
        if self.task_manager is None or not self.task_manager.is_running:
            return False, 'Rule task manager is not running'
        return True, None

    def metrics(self) -> dict:
        manager = self.task_manager
        pending = 0
        total = 0
        workers = None
        if manager is not None:
            workers = manager.max_workers
            with manager.lock:
                total = len(manager.futures)
                pending = sum(1 for future in manager.futures.values() if not future.done())
        try:
            rules_total = len(RulesRepository.get_rules())
        except Exception:
            rules_total = None
        return {
            'task_manager_workers': workers,
            'tasks_total': total,
            'tasks_pending': pending,
            'rules_total': rules_total,
            'rules_executing': self.execution_tracker.active_count,
        }

    @staticmethod
    def _sensor_variables(sensor: SensorModelWithDevice, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        device = sensor.device
        variables = {
            "sensor.id": sensor.id,
            "sensor.name": sensor.visible_name or sensor.name or sensor.identifier,
            "sensor.identifier": sensor.identifier,
            "sensor.value": sensor.value,
            "sensor.unit": sensor.unit,
            "sensor.device.id": sensor.device_id,
            "sensor.device.name": device.name if device else None,
            "trigger.value": sensor.value,
        }
        if device is not None:
            variables["device.id"] = device.id
            variables["device.name"] = device.name
            variables["device.title"] = device.title
        if extra:
            variables.update(extra)
        return variables

    @staticmethod
    def _event_artifacts(event_model: CameraEventModel) -> list[RuleArtifact]:
        artifacts: list[RuleArtifact] = []
        event_url = public_event_url(event_model.id)
        artifacts.append(
            RuleArtifact(
                kind="screenshot",
                event_id=event_model.id,
                camera_id=event_model.camera.id if event_model.camera else None,
                path=event_model.resized or event_model.original,
                url=event_url,
                media_url=public_media_url(event_model.id, "screenshot"),
            )
        )
        try:
            event_type = CameraRecordTypeEnum(event_model.type) if event_model.type is not None else None
        except ValueError:
            event_type = None
        has_recording = event_model.recording is not None or event_type in (
            CameraRecordTypeEnum.DETECTION_VIDEO,
            CameraRecordTypeEnum.VIDEO,
        )
        if has_recording:
            record_path = event_model.recording.path if event_model.recording else None
            pending = bool(event_model.recording and not record_path and event_model.end is None)
            artifacts.append(
                RuleArtifact(
                    kind="recording",
                    event_id=event_model.id,
                    camera_id=event_model.camera.id if event_model.camera else None,
                    path=record_path,
                    url=event_url,
                    media_url=public_media_url(event_model.id, "recording"),
                    pending=pending,
                )
            )
        return artifacts

    @classmethod
    def _event_variables(cls, event: CameraEventModel) -> dict[str, Any]:
        camera = event.camera
        area = event.area
        return {
            "event.id": event.id,
            "event.url": public_event_url(event.id),
            "event.start": event.start.isoformat() if event.start else None,
            "event.end": event.end.isoformat() if event.end else None,
            "event.duration": event.duration,
            "camera.id": camera.id if camera else None,
            "camera.name": camera.name if camera else None,
            "area.id": area.id if area else None,
            "area.name": area.name if area else None,
            "trigger.value": event.id,
        }

    def run_execution_trigger(
            self,
            entity_id: int,
            trigger: RuleNodeTypeKeys,
            *,
            trigger_data: dict[str, Any] | None = None,
            variables: dict[str, Any] | None = None,
            artifacts: list[RuleArtifact] | None = None,
            **kwargs
    ):
        trigger_entity_id: int = entity_id

        exists = rules_triggers_store.find(key=trigger).exists(entity_id=trigger_entity_id)
        if not exists:
            return

        trigger_models = rules_triggers_store.find(key=trigger).find(entity_id=trigger_entity_id)
        rules: list[RuleModel] = []
        for model in trigger_models:
            Logger.debug(
                f"✅ Rule {model.rule_id} has entity {trigger_entity_id} with all ids: {model.ids}",
                LoggerType.RULES
            )
            rule = RulesRepository.get_rule(model.rule_id)
            if rule is None or not rule.enabled:
                continue
            rules.append(rule)

        # Правила с большим priority выполняются раньше
        for rule in sorted(rules, key=lambda r: r.priority or 0, reverse=True):
            if self.execution_tracker.is_executing(rule.id):
                Logger.warn(
                    f"⚠️ Rule {rule.id} is already executing, skipping",
                    LoggerType.RULES
                )
                continue
            self._execute_rule_with_tracking(
                rule,
                trigger,
                trigger_entity_id,
                trigger_data=trigger_data or {},
                variables=variables or {},
                artifacts=list(artifacts or []),
            )

    def run_execution_motion_start(self, event: CameraEventModel):
        full_event = self._full_event(event)
        self.run_execution_trigger(
            event.area_id,
            RuleNodeTypeKeys.MOTION_START,
            trigger_data=full_event.model_dump(mode='json'),
            variables=self._event_variables(full_event),
            artifacts=self._event_artifacts(full_event),
        )

    def run_execution_motion_end(self, event: CameraEventModel):
        full_event = self._full_event(event)
        self.run_execution_trigger(
            event.area_id,
            RuleNodeTypeKeys.MOTION_END,
            trigger_data=full_event.model_dump(mode='json'),
            variables=self._event_variables(full_event),
            artifacts=self._event_artifacts(full_event),
        )

    @staticmethod
    def _full_event(event: CameraEventModel) -> CameraEventModel:
        try:
            return CameraEventsRepository.get_event(event.id, relations=True)
        except Exception:
            return event

    @staticmethod
    def _device_variables(device: DeviceModel) -> dict[str, Any]:
        return {
            "device.id": device.id,
            "device.name": device.name,
            "device.title": device.title,
            "device.description": device.description,
            "device.external_id": device.external_id,
            "device.online": device.online,
            "trigger.value": device.online,
        }

    @staticmethod
    def _camera_variables(camera: CameraModelWithRelations) -> dict[str, Any]:
        return {
            "camera.id": camera.id,
            "camera.name": camera.name,
            "camera.online": camera.online,
            "camera.ip": camera.ip,
            "trigger.value": camera.online,
        }

    def run_device_online(self, device: DeviceModel):
        self.run_execution_trigger(
            device.id,
            RuleNodeTypeKeys.DEVICES_ONLINE,
            trigger_data={"device": device.model_dump(mode='json')},
            variables=self._device_variables(device),
        )

    def run_device_offline(self, device: DeviceModel):
        self.run_execution_trigger(
            device.id,
            RuleNodeTypeKeys.DEVICES_OFFLINE,
            trigger_data={"device": device.model_dump(mode='json')},
            variables=self._device_variables(device),
        )

    def run_camera_online(self, camera: CameraModelWithRelations):
        self.run_execution_trigger(
            camera.id,
            RuleNodeTypeKeys.CAMERAS_ONLINE,
            trigger_data={"camera": self._camera_variables(camera)},
            variables=self._camera_variables(camera),
        )

    def run_camera_offline(self, camera: CameraModelWithRelations):
        self.run_execution_trigger(
            camera.id,
            RuleNodeTypeKeys.CAMERAS_OFFLINE,
            trigger_data={"camera": self._camera_variables(camera)},
            variables=self._camera_variables(camera),
        )

    @staticmethod
    def _storage_variables(storage: StorageModel) -> dict[str, Any]:
        return {
            "storage.id": storage.id,
            "storage.name": storage.name,
            "storage.type": storage.type,
            "storage.online": storage.online,
            "storage.error": storage.last_error,
            "trigger.value": storage.online,
        }

    def run_storage_online(self, storage: StorageModel):
        self.run_execution_trigger(
            storage.id,
            RuleNodeTypeKeys.STORAGES_ONLINE,
            trigger_data={"storage": storage.model_dump(mode='json')},
            variables=self._storage_variables(storage),
        )

    def run_storage_offline(self, storage: StorageModel):
        self.run_execution_trigger(
            storage.id,
            RuleNodeTypeKeys.STORAGES_OFFLINE,
            trigger_data={"storage": storage.model_dump(mode='json')},
            variables=self._storage_variables(storage),
        )

    def run_sensor_change_state(self, sensor: SensorModelWithDevice):
        sensor_data = sensor.model_dump(mode='json')
        variables = self._sensor_variables(sensor)
        # Триггер "Данные сенсора"
        self.run_execution_trigger(
            sensor.id,
            RuleNodeTypeKeys.SENSORS_CHANGES,
            trigger_data={"sensor": sensor_data},
            variables=variables,
        )
        # Триггер "Состояние меняется" — смена состояния любого сенсора устройства
        if sensor.device_id is not None:
            self.run_execution_trigger(
                sensor.device_id,
                RuleNodeTypeKeys.DEVICES_CHANGES,
                trigger_data={"sensor": sensor_data},
                variables=variables,
            )

    def _execute_rule_with_tracking(
            self,
            rule: RuleModel,
            trigger: RuleNodeTypeKeys | None = None,
            entity_id: int | None = None,
            *,
            trigger_data: dict[str, Any] | None = None,
            variables: dict[str, Any] | None = None,
            artifacts: list[RuleArtifact] | None = None,
    ):
        """Запускает выполнение правила с отслеживанием статуса"""
        if not self.execution_tracker.mark_executing(rule.id):
            Logger.warn(f"Rule {rule.id} is already executing, skipping", LoggerType.RULES)
            return

        context = RuleContext(
            rule_id=rule.id,
            rule_name=rule.name,
            trigger_key=str(trigger) if trigger else None,
            trigger_entity_type=self._trigger_entity_type(trigger),
            trigger_entity_id=entity_id,
            trigger_data=trigger_data or {},
            variables=variables or {},
            artifacts=artifacts or [],
        )

        RuleExecutionRepository.start_context(context)
        try:
            if RuleService.task_manager:
                RuleService.task_manager.submit(
                    self._execute_rule,
                    rule=rule,
                    context=context,
                )
            else:
                self._execute_rule(rule, context)
        except Exception as e:
            self.execution_tracker.mark_completed(rule.id)
            Logger.err(f"Failed to schedule rule {rule.id}: {e}", LoggerType.RULES)
            RuleExecutionRepository.finish_context(context, error=str(e))

    @staticmethod
    def _trigger_entity_type(trigger: RuleNodeTypeKeys | None) -> str | None:
        if trigger == RuleNodeTypeKeys.SENSORS_CHANGES:
            return 'sensor'
        if trigger in (
                RuleNodeTypeKeys.DEVICES_CHANGES,
                RuleNodeTypeKeys.DEVICES_ONLINE,
                RuleNodeTypeKeys.DEVICES_OFFLINE,
        ):
            return 'device'
        if trigger in (RuleNodeTypeKeys.MOTION_START, RuleNodeTypeKeys.MOTION_END):
            return 'camera_area'
        if trigger in (
                RuleNodeTypeKeys.CAMERAS_ONLINE,
                RuleNodeTypeKeys.CAMERAS_OFFLINE,
        ):
            return 'camera'
        if trigger in (
                RuleNodeTypeKeys.STORAGES_ONLINE,
                RuleNodeTypeKeys.STORAGES_OFFLINE,
        ):
            return 'storage'
        return None

    def _execute_rule(self, rule: RuleModel, context: RuleContext):
        """Внутренний метод выполнения правила"""
        error = None
        try:
            RuleExecutor(rule, context=context).execute()
        except Exception as e:
            error = str(e)
            Logger.err(f"Rule {rule.id} execution failed: {e}", LoggerType.RULES)
        finally:
            RuleExecutionRepository.finish_context(context, error=error)
            self.execution_tracker.mark_completed(rule.id)

    def run(self):
        RulesRepository.reindex_triggers()
        try:
            cleaned = RuleExecutionRepository.cleanup_old(30)
            if cleaned:
                Logger.debug(f"Removed {cleaned} old rule executions", LoggerType.RULES)
        except Exception as e:
            Logger.err(f"Rule execution cleanup failed: {e}", LoggerType.RULES)

        event_bus.subscribe(EventType.MOTION_START, self.run_execution_motion_start)
        event_bus.subscribe(EventType.MOTION_END, self.run_execution_motion_end)
        event_bus.subscribe(EventType.SENSOR_CHANGE_STATE, self.run_sensor_change_state)
        event_bus.subscribe(EventType.DEVICE_ONLINE, self.run_device_online)
        event_bus.subscribe(EventType.DEVICE_OFFLINE, self.run_device_offline)
        event_bus.subscribe(EventType.CAMERA_ONLINE, self.run_camera_online)
        event_bus.subscribe(EventType.CAMERA_OFFLINE, self.run_camera_offline)
        event_bus.subscribe(EventType.STORAGE_ONLINE, self.run_storage_online)
        event_bus.subscribe(EventType.STORAGE_OFFLINE, self.run_storage_offline)

        RuleService.task_manager = TaskManager(max_workers=4)
