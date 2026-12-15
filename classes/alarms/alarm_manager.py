# Copyright (C) 2026 Mikhail Sazanov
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
import threading

from classes.events.event_bus import event_bus
from classes.events.event_types import EventType
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from database.session import write_session
from entities.alarm_state import AlarmStateEntity
from models.alarm_model import AlarmStateModel

ALARM_ROW_ID = 1


class AlarmManager:
    """Персистентное состояние сигнализации.

    armed/triggered переживают рестарт: ARM/DISARM — намерение пользователя,
    TRIGGER — активная тревога (её сбрасывают явно через reset или disarm).
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._state: AlarmStateModel | None = None

    def _load(self) -> AlarmStateModel:
        with self._lock:
            if self._state is not None:
                return self._state.model_copy(deep=True)
            try:
                with write_session(expire_on_commit=False) as sess:
                    row = sess.get(AlarmStateEntity, ALARM_ROW_ID)
                    if row is None:
                        row = AlarmStateEntity(id=ALARM_ROW_ID)
                        sess.add(row)
                        sess.flush()
                    self._state = self._to_model(row)
            except Exception as e:
                Logger.err(f"Failed to load alarm state: {e}", LoggerType.APP)
                self._state = AlarmStateModel()
            return self._state.model_copy(deep=True)

    @staticmethod
    def _to_model(row: AlarmStateEntity) -> AlarmStateModel:
        return AlarmStateModel(
            armed=row.armed,
            triggered=row.triggered,
            triggered_at=row.triggered_at,
            source_rule_id=row.source_rule_id,
            source_execution_id=row.source_execution_id,
            source_event_id=row.source_event_id,
            updated_at=row.updated_at,
        )

    def get_state(self) -> AlarmStateModel:
        return self._load()

    def _save(self, state: AlarmStateModel, event_type: EventType | None = None) -> AlarmStateModel:
        state.updated_at = datetime.now()
        with self._lock:
            self._state = state.model_copy(deep=True)
        try:
            with write_session(expire_on_commit=False) as sess:
                row = sess.get(AlarmStateEntity, ALARM_ROW_ID)
                if row is None:
                    row = AlarmStateEntity(id=ALARM_ROW_ID)
                row.armed = state.armed
                row.triggered = state.triggered
                row.triggered_at = state.triggered_at
                row.source_rule_id = state.source_rule_id
                row.source_execution_id = state.source_execution_id
                row.source_event_id = state.source_event_id
                row.updated_at = state.updated_at
                sess.add(row)
        except Exception as e:
            Logger.err(f"Failed to persist alarm state: {e}", LoggerType.APP)
        if event_type is not None:
            event_bus.publish(event_type, state=state)
        return state.model_copy(deep=True)

    def arm(self) -> AlarmStateModel:
        state = self._load()
        state.armed = True
        Logger.info("Alarm armed", LoggerType.RULES)
        return self._save(state, EventType.ALARM_ARMED)

    def disarm(self) -> AlarmStateModel:
        state = self._load()
        state.armed = False
        state.triggered = False
        state.triggered_at = None
        state.source_rule_id = None
        state.source_execution_id = None
        state.source_event_id = None
        Logger.info("Alarm disarmed", LoggerType.RULES)
        return self._save(state, EventType.ALARM_DISARMED)

    def trigger(
            self,
            source_rule_id: int | None = None,
            source_execution_id: str | None = None,
            source_event_id: int | None = None,
    ) -> AlarmStateModel:
        state = self._load()
        state.triggered = True
        state.triggered_at = datetime.now()
        state.source_rule_id = source_rule_id
        state.source_execution_id = source_execution_id
        state.source_event_id = source_event_id
        Logger.info("Alarm triggered", LoggerType.RULES)
        return self._save(state, EventType.ALARM_TRIGGERED)

    def reset(self) -> AlarmStateModel:
        state = self._load()
        state.triggered = False
        state.triggered_at = None
        state.source_rule_id = None
        state.source_execution_id = None
        state.source_event_id = None
        Logger.info("Alarm reset", LoggerType.RULES)
        return self._save(state, EventType.ALARM_RESET)


alarm_manager = AlarmManager()
