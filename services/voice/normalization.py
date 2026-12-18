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

import re

VOICE_LANGUAGE = 'ru'


def normalize_voice_text(text: str) -> str:
    """Нормализует русскую фразу: нижний регистр, ё → е, без пунктуации."""
    text = (text or '').lower().replace('ё', 'е')
    text = re.sub(r'[^a-zа-я0-9\s]', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()
