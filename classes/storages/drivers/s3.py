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
from classes.logger.logger import Logger
from classes.logger.logger_types import LoggerType
from classes.storages.base import BaseStorageDriver, StorageOptionsBaseModel


class S3StorageOptions(StorageOptionsBaseModel):
    model_description = _("S3 compatible storage")
    endpoint_url: str | None = Field(
        default=None,
        title=_("Endpoint URL"),
        description=_("Custom endpoint URL (MinIO, selectel, etc.). Leave empty for AWS S3")
    )
    bucket: str = Field(..., title=_("Bucket"), description=_("Bucket name"))
    region: str | None = Field(default=None, title=_("Region"), description=_("Region"))
    access_key: str | None = Field(
        default=None,
        title=_("Access key"),
        description=_("Access key ID")
    )
    secret_key: str | None = Field(
        default=None,
        title=_("Secret key"),
        json_schema_extra={"sensitive": True, "sensitive_type": "password"},
        description=_("Secret access key")
    )
    prefix: str | None = Field(
        default='',
        title=_("Prefix"),
        description=_("Key prefix inside the bucket")
    )
    path_style: bool = Field(
        default=False,
        title=_("Path style"),
        description=_("Path-style addressing (enable for MinIO and most S3-compatible services)")
    )


class S3StorageDriver(BaseStorageDriver):
    type = 's3'
    name = 'S3'
    description = _("S3 compatible object storage (backup only)")
    capabilities = {'backup'}
    options_model = S3StorageOptions

    def _client(self):
        try:
            import boto3
            from botocore.config import Config
        except ImportError as e:
            raise RuntimeError("boto3 is not installed (add boto3 to requirements)") from e

        options: S3StorageOptions = self.options
        kwargs = {}
        if options.endpoint_url:
            kwargs['endpoint_url'] = options.endpoint_url
        if options.region:
            kwargs['region_name'] = options.region
        access_key = options.access_key
        secret_key = options.get_decrypted('secret_key')
        if access_key:
            kwargs['aws_access_key_id'] = access_key
        if secret_key:
            kwargs['aws_secret_access_key'] = secret_key
        kwargs['config'] = Config(
            connect_timeout=5,
            read_timeout=10,
            retries={"max_attempts": 1},
            s3={"addressing_style": "path" if options.path_style else "auto"},
        )
        return boto3.client('s3', **kwargs)

    def _key(self, rel_path: str) -> str:
        prefix = (self.options.prefix or '').strip('/')
        path = str(rel_path or '').lstrip('/')
        if prefix and path:
            return f"{prefix}/{path}"
        return prefix or path

    def check(self) -> tuple[bool, str | None]:
        try:
            client = self._client()
            client.list_objects_v2(
                Bucket=self.options.bucket,
                Prefix=self._key(''),
                MaxKeys=1,
            )
            return True, None
        except Exception as e:
            return False, str(e)

    def usage(self) -> dict | None:
        """Суммарный размер объектов бакета под префиксом. Квоты у S3 нет."""
        try:
            client = self._client()
            total_size = 0
            objects = 0
            paginator = client.get_paginator('list_objects_v2')
            for page in paginator.paginate(
                    Bucket=self.options.bucket,
                    Prefix=self._key(''),
            ):
                for item in page.get('Contents') or []:
                    total_size += int(item.get('Size') or 0)
                    objects += 1
            return {
                "used": total_size,
                "total": None,
                "free": None,
                "percent": None,
                "used_total": None,
                "objects": objects,
            }
        except Exception as e:
            Logger.warn(
                f"S3 usage calculation failed for bucket '{self.options.bucket}': {e}",
                LoggerType.STORAGES
            )
            return None

    def exists(self, rel_path: str) -> bool:
        try:
            self._client().head_object(
                Bucket=self.options.bucket,
                Key=self._key(rel_path),
            )
            return True
        except Exception:
            return False

    def read_bytes(self, rel_path: str) -> bytes | None:
        try:
            response = self._client().get_object(
                Bucket=self.options.bucket,
                Key=self._key(rel_path),
            )
            return response['Body'].read()
        except Exception:
            return None

    def write_bytes(self, rel_path: str, data: bytes) -> bool:
        self._client().put_object(
            Bucket=self.options.bucket,
            Key=self._key(rel_path),
            Body=data,
        )
        return True

    def delete(self, rel_path: str) -> bool:
        self._client().delete_object(
            Bucket=self.options.bucket,
            Key=self._key(rel_path),
        )
        return True

    def write_stream(self, rel_path: str, chunks) -> bool:
        client = self._client()
        key = self._key(rel_path)
        part_size = 8 * 1024 * 1024
        upload_id = client.create_multipart_upload(Bucket=self.options.bucket, Key=key)['UploadId']
        parts = []
        buf = bytearray()
        part_number = 1
        try:
            def flush_part():
                nonlocal buf, part_number
                resp = client.upload_part(
                    Bucket=self.options.bucket,
                    Key=key,
                    UploadId=upload_id,
                    PartNumber=part_number,
                    Body=bytes(buf),
                )
                parts.append({'ETag': resp['ETag'], 'PartNumber': part_number})
                part_number += 1
                buf = bytearray()

            for chunk in chunks:
                if not chunk:
                    continue
                buf.extend(chunk)
                while len(buf) >= part_size:
                    piece = bytes(buf[:part_size])
                    del buf[:part_size]
                    resp = client.upload_part(
                        Bucket=self.options.bucket,
                        Key=key,
                        UploadId=upload_id,
                        PartNumber=part_number,
                        Body=piece,
                    )
                    parts.append({'ETag': resp['ETag'], 'PartNumber': part_number})
                    part_number += 1
            if buf or not parts:
                flush_part()
            client.complete_multipart_upload(
                Bucket=self.options.bucket,
                Key=key,
                UploadId=upload_id,
                MultipartUpload={'Parts': parts},
            )
            return True
        except Exception:
            try:
                client.abort_multipart_upload(Bucket=self.options.bucket, Key=key, UploadId=upload_id)
            except Exception:
                pass
            raise

    def read_stream(self, rel_path: str, offset: int = 0, length: int | None = None):
        client = self._client()
        kwargs = {'Bucket': self.options.bucket, 'Key': self._key(rel_path)}
        if offset or length is not None:
            if length is None:
                kwargs['Range'] = f'bytes={offset}-'
            else:
                kwargs['Range'] = f'bytes={offset}-{offset + length - 1}'
        try:
            response = client.get_object(**kwargs)
        except Exception:
            return None

        def iterator():
            body = response['Body']
            try:
                while True:
                    chunk = body.read(1024 * 1024)
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    body.close()
                except Exception:
                    pass

        return iterator()

    def stat_size(self, rel_path: str) -> int | None:
        try:
            resp = self._client().head_object(Bucket=self.options.bucket, Key=self._key(rel_path))
            return int(resp.get('ContentLength'))
        except Exception:
            return None

    def cleanup_incomplete(self) -> int:
        client = self._client()
        prefix = self._key('backups/')
        aborted = 0
        kwargs = {'Bucket': self.options.bucket, 'Prefix': prefix}
        try:
            while True:
                resp = client.list_multipart_uploads(**kwargs)
                for upload in resp.get('Uploads', []) or []:
                    try:
                        client.abort_multipart_upload(
                            Bucket=self.options.bucket,
                            Key=upload['Key'],
                            UploadId=upload['UploadId'],
                        )
                        aborted += 1
                    except Exception:
                        pass
                if not resp.get('IsTruncated'):
                    break
                kwargs['KeyMarker'] = resp.get('NextKeyMarker')
                kwargs['UploadIdMarker'] = resp.get('NextUploadIdMarker')
        except Exception:
            pass
        return aborted
