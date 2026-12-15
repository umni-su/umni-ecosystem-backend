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

import html
import os
from typing import Any

from models.notification_queue_model import NotificationQueueModel


def queue_options(queue: NotificationQueueModel) -> dict[str, Any]:
    return queue.options if isinstance(queue.options, dict) else {}


def attachment_mode(queue: NotificationQueueModel) -> str:
    return str(queue_options(queue).get('attach') or 'auto')


def queue_artifacts(queue: NotificationQueueModel) -> list[dict[str, Any]]:
    artifacts = queue_options(queue).get('artifacts') or []
    return [item for item in artifacts if isinstance(item, dict)]


def _unique_links(queue: NotificationQueueModel) -> list[dict[str, str]]:
    if attachment_mode(queue) == 'none':
        return []
    links: list[dict[str, str]] = []
    seen: set[str] = set()
    artifacts = queue_artifacts(queue)

    seen_events: set[int] = set()
    for item in artifacts:
        event_id = item.get('event_id')
        url = item.get('url')
        if event_id is not None and url and event_id not in seen_events:
            seen_events.add(event_id)
            seen.add(url)
            links.append({'label': f'Открыть событие #{event_id}', 'url': url})

    for item in artifacts:
        media_url = item.get('media_url')
        if not media_url or media_url in seen:
            continue
        kind = item.get('kind')
        if kind == 'recording':
            label = 'Запись'
        elif kind == 'screenshot':
            label = 'Скриншот'
        else:
            continue
        seen.add(media_url)
        links.append({'label': label, 'url': media_url})
    return links


def links_plain(queue: NotificationQueueModel) -> str:
    return '\n'.join(f"{item['label']}: {item['url']}" for item in _unique_links(queue))


def links_html(queue: NotificationQueueModel) -> str:
    return '<br>'.join(
        f'<a href="{html.escape(item["url"])}">{html.escape(item["label"])}</a>'
        for item in _unique_links(queue)
    )


def screenshot_path(queue: NotificationQueueModel) -> str | None:
    for item in queue_artifacts(queue):
        if item.get('kind') == 'screenshot':
            path = item.get('path')
            if path and os.path.exists(path):
                return path
    return None


def recording_path(queue: NotificationQueueModel) -> str | None:
    for item in queue_artifacts(queue):
        if item.get('kind') == 'recording':
            path = item.get('path')
            if path and os.path.exists(path):
                return path
    return None
