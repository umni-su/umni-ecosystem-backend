#  Copyright (C) 2026 Mikhail Sazanov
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

from pydantic import Field

from classes.l10n.l10n import _
from classes.storages.drivers.local import PathStorageDriver, LocalStorageOptions


class NfsStorageOptions(LocalStorageOptions):
    model_description = _("NFS share")
    server: str | None = Field(
        default=None,
        title=_("Server"),
        description=_("NFS server (reference only, the mount is configured on the host)")
    )
    export: str | None = Field(
        default=None,
        title=_("Export"),
        description=_("NFS export path (reference only)")
    )


class NfsStorageDriver(PathStorageDriver):
    type = 'nfs'
    name = 'NFS'
    description = _("Network filesystem mounted on the host")
    options_model = NfsStorageOptions

    def check(self) -> tuple[bool, str | None]:
        ok, error = super().check()
        if not ok:
            return False, f"{error}. Mount the NFS share on the host first"
        return ok, error
