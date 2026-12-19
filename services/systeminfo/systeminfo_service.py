#  Copyright (C) 2025 Mikhail Sazanov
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

import platform
import socket
import time

import psutil

from classes.thread.daemon import Daemon
from services.base_service import BaseService
from services.systeminfo.models.all_memory_model import AllMemoryModel
from services.systeminfo.models.cpu_model import CpuModel
from services.systeminfo.models.disk_usage_model import DiskUsage
from services.systeminfo.models.drive_model import DriveModel
from services.systeminfo.models.memory_stat_model import MemoryModel
from services.systeminfo.models.net_usage_model import NetUsageModel
from services.systeminfo.models.systeminfo_model import SysteminfoModel

MAX_HISTORY = 300


def _append_history(values: list, timestamps: list[int], value, now: int) -> None:
    values.append(value)
    timestamps.append(now)
    if len(values) > MAX_HISTORY:
        del values[:len(values) - MAX_HISTORY]
    if len(timestamps) > MAX_HISTORY:
        del timestamps[:len(timestamps) - MAX_HISTORY]


class SysteminfoService(BaseService):
    name = 'systeminfo'
    title = 'System info service'
    description = 'Collects CPU, memory, disk and network metrics'
    drives: list[DriveModel] = []
    memory: AllMemoryModel = AllMemoryModel()
    net: NetUsageModel | None = None
    cpu: CpuModel = CpuModel()
    daemon: Daemon = None
    info: SysteminfoModel | None = None
    hostname: str = ''
    platform_name: str = ''
    load_avg: list[float] = []
    process_memory: int = 0
    process_memory_values: list[int] = []
    process_memory_timestamps: list[int] = []
    _process: psutil.Process | None = None
    _net_prev = None
    _net_prev_time: float | None = None

    def health(self) -> tuple[bool, str | None]:
        if not self.running:
            return False, 'Service is stopped'
        if self.daemon is None or self.daemon.thread is None or not self.daemon.thread.is_alive():
            return False, 'System info collector is not running'
        return True, None

    def metrics(self) -> dict:
        last_ts = self.cpu.timestamps[-1] if self.cpu.timestamps else None
        return {
            'collector_alive': bool(
                self.daemon and self.daemon.thread and self.daemon.thread.is_alive()
            ),
            'last_sample_age_seconds': max(0, int(time.time() - last_ts)) if last_ts else None,
            'hostname': self.hostname,
            'platform': self.platform_name,
            'process_memory_mb': round(self.process_memory / (1024 * 1024), 2) if self.process_memory else 0,
            'cpu_percent': self.cpu.last if self.info else None,
            'cpu_cores': self.cpu.cores,
            'memory_percent': self.memory.virtual.percent if self.memory.virtual else None,
        }

    def run(self):
        self.memory.swap = MemoryModel()
        self.memory.virtual = MemoryModel()
        self.cpu.cores = psutil.cpu_count(logical=True) or 0
        self.hostname = socket.gethostname()
        self.platform_name = platform.platform()
        self._process = psutil.Process()
        # Первый вызов cpu_percent(interval=None) задаёт точку отсчёта.
        psutil.cpu_percent(interval=None)
        self.daemon = Daemon(self.collect_systeminfo)

    def collect_systeminfo(self):
        while True:
            now = int(time.time())
            self.update_disk_stat()
            self.get_memory_stat(now)
            self.get_cpu_stat(now)
            self.get_net_stat(now)
            self.get_load_stat()
            self.get_process_memory_stat(now)
            SysteminfoService.info = SysteminfoModel(
                disks=self.drives,
                net=self.net,
                memory=self.memory,
                cpu=self.cpu,
                hostname=self.hostname,
                platform=self.platform_name,
                uptime=int(time.time() - psutil.boot_time()),
                load_avg=self.load_avg,
                process_memory=self.process_memory,
            )
            time.sleep(1)

    @classmethod
    def get_existing_drive_index(cls, mountpoint: str):
        for __index__, __drive__ in enumerate(cls.drives):
            if __drive__.mountpoint == mountpoint:
                return __index__
        return None

    @classmethod
    def get_cpu_stat(cls, now: int):
        cls.cpu.last = round(psutil.cpu_percent(interval=None), 2)
        _append_history(cls.cpu.values, cls.cpu.timestamps, cls.cpu.last, now)

    @classmethod
    def get_net_stat(cls, now: int):
        net = psutil.net_io_counters()
        sent_rate = 0.0
        received_rate = 0.0
        if cls._net_prev is not None and cls._net_prev_time is not None:
            elapsed = max(now - cls._net_prev_time, 1)
            sent_rate = max(0.0, (net.bytes_sent - cls._net_prev.bytes_sent) / elapsed)
            received_rate = max(0.0, (net.bytes_recv - cls._net_prev.bytes_recv) / elapsed)
        cls._net_prev = net
        cls._net_prev_time = now
        prev = cls.net or NetUsageModel(
            bytes_sent=0, bytes_received=0, packets_sent=0, packets_received=0
        )
        sent_values = list(prev.sent_values)
        received_values = list(prev.received_values)
        timestamps = list(prev.timestamps)
        _append_history(sent_values, timestamps, round(sent_rate, 2), now)
        # received_values синхронизируем с теми же отметками времени.
        received_values.append(round(received_rate, 2))
        if len(received_values) > MAX_HISTORY:
            del received_values[:len(received_values) - MAX_HISTORY]
        cls.net = NetUsageModel(
            bytes_sent=net.bytes_sent,
            bytes_received=net.bytes_recv,
            packets_sent=net.packets_sent,
            packets_received=net.packets_recv,
            sent_rate=round(sent_rate, 2),
            received_rate=round(received_rate, 2),
            sent_values=sent_values,
            received_values=received_values,
            timestamps=timestamps,
        )

    @classmethod
    def get_load_stat(cls):
        try:
            cls.load_avg = [round(value, 2) for value in psutil.getloadavg()]
        except (AttributeError, OSError):
            cls.load_avg = []

    @classmethod
    def get_process_memory_stat(cls, now: int):
        try:
            process = cls._process or psutil.Process()
            cls._process = process
            cls.process_memory = int(process.memory_info().rss)
        except Exception:
            cls.process_memory = 0
        _append_history(cls.process_memory_values, cls.process_memory_timestamps, cls.process_memory, now)

    @classmethod
    def get_memory_stat(cls, now: int):
        """Gets memory stat"""
        ram = psutil.virtual_memory()
        swap = psutil.swap_memory()
        cls.memory.swap.total = swap.total
        cls.memory.swap.used = swap.used
        cls.memory.swap.free = swap.free
        cls.memory.swap.percent = swap.percent

        cls.memory.virtual.total = ram.total
        cls.memory.virtual.used = ram.used
        cls.memory.virtual.free = ram.free
        cls.memory.virtual.percent = ram.percent

        _append_history(cls.memory.virtual.values, cls.memory.virtual.timestamps, ram.percent, now)
        _append_history(cls.memory.swap.values, cls.memory.swap.timestamps, swap.percent, now)

    @classmethod
    def update_disk_stat(cls):
        disks = psutil.disk_partitions(all=False)
        for part in disks:
            try:
                current_index = cls.get_existing_drive_index(part.mountpoint)
                if current_index is not None:
                    drive = cls.drives[current_index]
                else:
                    drive = DriveModel()

                stat = psutil.disk_usage(part.mountpoint)
                drive.device = part.device
                drive.mountpoint = part.mountpoint
                drive.fstype = part.fstype
                drive.opts = part.opts.split(',')
                drive.stat = DiskUsage(
                    free=stat.free,
                    total=stat.total,
                    used=stat.used
                )
                if current_index is None:
                    cls.drives.append(drive)
            except Exception:
                pass
