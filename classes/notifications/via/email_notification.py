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

import asyncio
import html
import os
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, make_msgid
from typing import Dict, Any, Optional

from pydantic import Field
from classes.crypto.crypto import Crypto
from classes.l10n.l10n import _
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.notifications.base_registered_notification import BaseRegisteredNotification
from classes.notifications.notification_media import (
    attachment_mode,
    links_html,
    links_plain,
    screenshot_path,
    recording_path,
)
from models.notification_model import NotificationModel, NotificationOptionsBaseModel
from models.notification_queue_model import NotificationQueueModel
from entities.enums.notification_type_enum import NotificationTypeEnum
from entities.enums.encryption_enum import EncryptionEnum

EMAIL_MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024


class EmailOptionsModel(NotificationOptionsBaseModel):
    """Модель опций для Email уведомлений"""
    model_description = _("SMTP Email Configuration")

    host: Optional[str] = Field(
        ...,
        description=_("SMTP host server")
    )
    port: Optional[int] = Field(
        default=587,
        description=_("SMTP port number")
    )
    encryption: Optional[EncryptionEnum] = Field(
        default=None,
        description=_("Encryption type"),
        json_schema_extra={
            "enum": ["ssl", "tls", "startls"]  # <- ui hack
        }
    )
    username: Optional[str] = Field(
        default=None,
        description=_("Username")
    )
    password: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "sensitive": True,
            "sensitive_type": "password"
        },
        description=_("Password")
    )
    from_name: Optional[str] = Field(
        default=None,
        description=_("Sender name displayed in emails")
    )

    @property
    def decrypted_password(self):
        return self.get_decrypted(self.password) if self.password else None

    def model_post_init(self, __context):
        if self.password and not self.password.startswith('gAAAAA'):
            self.password = Crypto.encrypt(self.password)


class EmailNotification(BaseRegisteredNotification):
    type_id = NotificationTypeEnum.EMAIL.value  # 1
    name = "email"
    description = _("Send notifications via SMTP email")
    options_model = EmailOptionsModel

    def _build_message(
            self,
            options: EmailOptionsModel,
            notification_queue: NotificationQueueModel,
    ) -> MIMEMultipart:
        mode = attachment_mode(notification_queue)
        message = notification_queue.message or ''
        plain_links = links_plain(notification_queue)
        html_links = links_html(notification_queue)

        outer = MIMEMultipart('mixed')
        outer['From'] = formataddr((options.from_name, options.username)) if options.from_name else (options.username or '')
        outer['To'] = notification_queue.to
        outer['Subject'] = notification_queue.subject or ''

        inline_shot = screenshot_path(notification_queue) if mode in ('auto', 'file') else None
        attachment_recording = recording_path(notification_queue) if mode == 'file' else None

        body_html = html.escape(message).replace('\n', '<br>')
        if html_links:
            body_html += f'<br><br>{html_links}'
        cid = None
        if inline_shot:
            msg_id = make_msgid()
            cid = msg_id[1:-1]
            body_html += (
                f'<br><br><img src="cid:{cid}" '
                f'style="max-width:100%;height:auto" alt="screenshot">'
            )

        related = MIMEMultipart('related')
        alternative = MIMEMultipart('alternative')
        plain_text = message + (f'\n\n{plain_links}' if plain_links else '')
        alternative.attach(MIMEText(plain_text, 'plain', 'utf-8'))
        alternative.attach(MIMEText(body_html, 'html', 'utf-8'))
        related.attach(alternative)

        if inline_shot and cid:
            try:
                with open(inline_shot, 'rb') as f:
                    image = MIMEImage(f.read())
                image.add_header('Content-ID', f'<{cid}>')
                image.add_header(
                    'Content-Disposition',
                    'inline',
                    filename=os.path.basename(inline_shot),
                )
                related.attach(image)
            except Exception as e:
                Logger.err(f"Email inline image error: {e}", LoggerType.NOTIFICATIONS)

        outer.attach(related)

        if attachment_recording:
            try:
                size = os.path.getsize(attachment_recording)
                if size <= EMAIL_MAX_ATTACHMENT_BYTES:
                    part = MIMEBase('video', 'mp4')
                    with open(attachment_recording, 'rb') as f:
                        part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        'Content-Disposition',
                        'attachment',
                        filename=os.path.basename(attachment_recording),
                    )
                    outer.attach(part)
                else:
                    Logger.warn(
                        f"Recording too large for email attachment: {size} bytes",
                        LoggerType.NOTIFICATIONS,
                    )
            except Exception as e:
                Logger.err(f"Email attachment error: {e}", LoggerType.NOTIFICATIONS)
        return outer

    @staticmethod
    def _send_sync(options: EmailOptionsModel, msg: MIMEMultipart) -> bool:
        server = None
        try:
            encryption = str(options.encryption or '').lower()
            if encryption == 'ssl':
                server = smtplib.SMTP_SSL(options.host, options.port, timeout=30)
            else:
                server = smtplib.SMTP(options.host, options.port, timeout=30)
                if encryption in ('tls', 'startls'):
                    server.starttls()
            if options.username and options.decrypted_password:
                server.login(options.username, options.decrypted_password)
            server.send_message(msg)
            server.quit()
            return True
        except Exception as e:
            Logger.err(f"Email notification error: {e}", LoggerType.NOTIFICATIONS)
            try:
                if server is not None:
                    server.close()
            except Exception:
                pass
            return False

    async def send(
            self,
            notification: NotificationModel,
            notification_queue: NotificationQueueModel,
            **kwargs
    ) -> bool:
        try:
            options = self.options_model(**notification.options)
            msg = self._build_message(options, notification_queue)
            return await asyncio.to_thread(self._send_sync, options, msg)
        except Exception as e:
            Logger.err(f"Email notification error: {e}", LoggerType.NOTIFICATIONS)
            return False
