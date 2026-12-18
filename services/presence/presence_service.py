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

from repositories.presence_repository import PresenceRepository


class PresenceService:
    """Сервис «Присутствия»: пока только чтение состояния и безопасные режимы.

    Никаких allow/deny и удержания реле здесь нет. Сценарии помощи будут
    подключаться отдельно и только как явно включённые действия.
    """

    @staticmethod
    def summary(zone_id: int | None = None) -> str:
        return PresenceRepository.summary(zone_id)

    @staticmethod
    def set_mode(zone_id: int, mode: str) -> dict:
        zone = PresenceRepository.set_zone_mode(zone_id, mode)
        return {'id': zone.id, 'name': zone.name, 'mode': zone.mode}
