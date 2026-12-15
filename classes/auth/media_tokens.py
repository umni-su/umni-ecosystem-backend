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

import hashlib
import hmac
import time

from classes.crypto.crypto import Crypto

MEDIA_TOKEN_TTL = 7 * 24 * 3600
ALLOWED_MEDIA_KINDS = ('screenshot', 'original', 'recording')


def _sign(event_id: int, kind: str, exp: int) -> str:
    key = Crypto.get_key_string().encode('utf-8')
    message = f"{event_id}:{kind}:{exp}".encode('utf-8')
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def build_media_token(event_id: int, kind: str, ttl: int = MEDIA_TOKEN_TTL) -> tuple[int, str]:
    exp = int(time.time()) + int(ttl)
    return exp, _sign(event_id, kind, exp)


def verify_media_token(event_id: int, kind: str, exp: int | None, sig: str | None) -> bool:
    if not exp or not sig or kind not in ALLOWED_MEDIA_KINDS:
        return False
    if int(exp) < int(time.time()):
        return False
    expected = _sign(int(event_id), kind, int(exp))
    return hmac.compare_digest(expected, str(sig))
