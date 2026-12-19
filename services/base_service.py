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

from datetime import datetime
from threading import Thread

from classes.configuration.configuration import EcosystemDatabaseConfiguration


class BaseService:
    name: str
    title: str = ''
    description: str = ''
    thread: Thread | None
    installed: bool = False
    running: bool = True
    autorun: bool = True
    started_at: datetime | None = None
    config: EcosystemDatabaseConfiguration | None = None

    def __init__(self, config: EcosystemDatabaseConfiguration):
        self.config = config
        self.started_at = datetime.now()

        self.thread = Thread(
            daemon=True,
            target=self.run_while
        )
        self.thread.start()

    def run_while(self):
        self.run()

    def run(self):
        return

    def stop(self):
        """Хук остановки сервиса. По умолчанию ничего не делает."""
        self.running = False

    def health(self) -> tuple[bool, str | None]:
        """Read-only проверка состояния сервиса."""
        if not self.running:
            return False, 'Service is stopped'
        if self.thread is not None and not self.thread.is_alive():
            return False, 'Service thread is not running'
        return True, None

    def metrics(self) -> dict:
        """Read-only метрики сервиса."""
        return {}

    def get_status_info(self) -> dict:
        try:
            healthy, detail = self.health()
        except Exception as e:
            healthy, detail = False, str(e)
        try:
            metrics = self.metrics() or {}
        except Exception as e:
            metrics = {'metrics_error': str(e)}
        started = self.started_at
        return {
            'name': self.name,
            'title': self.title or self.name,
            'description': self.description,
            'autorun': self.autorun,
            'status': 'running' if healthy else 'stopped',
            'healthy': healthy,
            'status_detail': detail,
            'started_at': started,
            'uptime_seconds': int((datetime.now() - started).total_seconds()) if started else None,
            'metrics': metrics,
        }
