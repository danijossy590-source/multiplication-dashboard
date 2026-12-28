import hashlib
import io
import os
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.core.files.storage import FileSystemStorage, Storage
from django.utils.deconstruct import deconstructible
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload


_DRIVE_NAME_PREFIX = 'gdrive:'
_DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
_UPLOAD_CHUNK_SIZE = 8 * 1024 * 1024


@deconstructible
class GoogleDriveStorage(Storage):
    """Private Google Drive storage for files created by the application."""

    def __init__(self):
        self._local_storage = FileSystemStorage()
        self._service = None

    @staticmethod
    def _cache_dir():
        cache_dir = Path(
            getattr(
                settings,
                'POD_BOOK_CACHE_DIR',
                Path(tempfile.gettempdir()) / 'pod_book_cache',
            )
        )
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir

    @staticmethod
    def _cache_max_bytes():
        return int(getattr(settings, 'POD_BOOK_CACHE_MAX_BYTES', 250 * 1024 * 1024))

    def _cache_path(self, file_id):
        digest = hashlib.sha256(file_id.encode('utf-8')).hexdigest()
        return self._cache_dir() / f'{digest}.bin'

    def _evict_cache_if_needed(self):
        max_bytes = self._cache_max_bytes()
        entries = []
        total_bytes = 0
        for path in self._cache_dir().glob('*.bin'):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, stat.st_size, path))
            total_bytes += stat.st_size

        if total_bytes <= max_bytes:
            return

        entries.sort(key=lambda item: item[0])
        for _, file_size, path in entries:
            if total_bytes <= max_bytes:
                break
            try:
                path.unlink(missing_ok=True)
                total_bytes -= file_size
            except OSError:
                continue

    @staticmethod
    def _configuration():
        names = (
            'GOOGLE_DRIVE_CLIENT_ID',
            'GOOGLE_DRIVE_CLIENT_SECRET',
            'GOOGLE_DRIVE_REFRESH_TOKEN',
            'GOOGLE_DRIVE_FOLDER_ID',
        )
        values = {name: getattr(settings, name, '') for name in names}
        configured_values = [bool(value) for value in values.values()]
        if any(configured_values) and not all(configured_values):
            missing = ', '.join(
                name for name, value in values.items() if not value
            )
            raise ImproperlyConfigured(
                f'Google Drive storage is partially configured; set: {missing}.'
            )
        return values if all(configured_values) else None

    @property
    def is_configured(self):
        return self._configuration() is not None

    def _get_service(self):
        if self._service is None:
            config = self._configuration()
            if config is None:
                raise ImproperlyConfigured(
                    'Google Drive storage is not configured.'
                )
            credentials = Credentials(
                token=None,
                refresh_token=config['GOOGLE_DRIVE_REFRESH_TOKEN'],
                token_uri='https://oauth2.googleapis.com/token',
                client_id=config['GOOGLE_DRIVE_CLIENT_ID'],
                client_secret=config['GOOGLE_DRIVE_CLIENT_SECRET'],
                scopes=[_DRIVE_SCOPE],
            )
            credentials.refresh(Request())
            self._service = build(
                'drive',
                'v3',
                credentials=credentials,
                cache_discovery=False,
            )
        return self._service

    @staticmethod
    def _parse_drive_name(name):
        if not name.startswith(_DRIVE_NAME_PREFIX):
            return None
        file_id, separator, display_name = name[len(_DRIVE_NAME_PREFIX):].partition('/')
        if not separator or not file_id or not display_name:
            raise ValueError('Invalid Google Drive storage name.')
        return file_id, display_name

    @classmethod
    def is_drive_name(cls, name):
        return cls._parse_drive_name(name) is not None

    def _save(self, name, content):
        config = self._configuration()
        if config is None:
            if settings.GOOGLE_DRIVE_REQUIRED:
                raise ImproperlyConfigured(
                    'Configure Google Drive credentials before uploading Pod books in production.'
                )
            return self._local_storage.save(name, content)

        display_name = Path(name.replace('\\', '/')).name
        if hasattr(content, 'seek'):
            content.seek(0)
        media = MediaIoBaseUpload(
            content,
            mimetype='application/octet-stream',
            resumable=True,
            chunksize=_UPLOAD_CHUNK_SIZE,
        )
        result = self._get_service().files().create(
            body={
                'name': display_name,
                'parents': [config['GOOGLE_DRIVE_FOLDER_ID']],
            },
            media_body=media,
            fields='id',
        ).execute()
        return f'{_DRIVE_NAME_PREFIX}{result["id"]}/{display_name}'

    def _open(self, name, mode='rb'):
        drive_name = self._parse_drive_name(name)
        if drive_name is None:
            return self._local_storage.open(name, mode)
        if mode not in ('r', 'rb'):
            raise ValueError('Google Drive files can only be opened for reading.')

        file_id, display_name = drive_name
        cache_path = self._cache_path(file_id)
        try:
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                try:
                    os.utime(cache_path, None)
                except OSError:
                    pass
                return File(open(cache_path, 'rb'), name=display_name)
        except OSError:
            pass

        request = self._get_service().files().get_media(fileId=file_id)
        cache_dir = self._cache_dir()
        tmp_path = None
        tmp_file = None
        try:
            tmp_file = tempfile.NamedTemporaryFile(
                dir=cache_dir,
                prefix='dl-',
                suffix='.tmp',
                mode='wb+',
                delete=False,
            )
            tmp_path = Path(tmp_file.name)
            downloader = MediaIoBaseDownload(
                tmp_file,
                request,
                chunksize=_UPLOAD_CHUNK_SIZE,
            )
            done = False
            while not done:
                _, done = downloader.next_chunk()
            tmp_file.flush()
            tmp_file.close()
            tmp_file = None
            os.replace(tmp_path, cache_path)
            tmp_path = None
        except Exception:
            if tmp_file is not None:
                try:
                    tmp_file.close()
                except OSError:
                    pass
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        self._evict_cache_if_needed()
        return File(open(cache_path, 'rb'), name=display_name)

    def exists(self, name):
        drive_name = self._parse_drive_name(name)
        if drive_name is None:
            return self._local_storage.exists(name)

        file_id, _ = drive_name
        cache_path = self._cache_path(file_id)
        try:
            if cache_path.is_file() and cache_path.stat().st_size > 0:
                try:
                    os.utime(cache_path, None)
                except OSError:
                    pass
                return True
        except OSError:
            pass

        try:
            self._get_service().files().get(
                fileId=file_id,
                fields='id',
            ).execute()
        except HttpError as error:
            if error.resp.status == 404:
                return False
            raise
        return True

    def delete(self, name):
        drive_name = self._parse_drive_name(name)
        if drive_name is None:
            return self._local_storage.delete(name)

        file_id, _ = drive_name
        try:
            self._get_service().files().delete(fileId=file_id).execute()
        except HttpError as error:
            if error.resp.status != 404:
                raise
        finally:
            try:
                self._cache_path(file_id).unlink(missing_ok=True)
            except OSError:
                pass

    def size(self, name):
        drive_name = self._parse_drive_name(name)
        if drive_name is None:
            return self._local_storage.size(name)

        file_id, _ = drive_name
        cache_path = self._cache_path(file_id)
        try:
            if cache_path.is_file():
                cached_size = cache_path.stat().st_size
                if cached_size > 0:
                    return cached_size
        except OSError:
            pass

        try:
            metadata = self._get_service().files().get(
                fileId=file_id,
                fields='size',
            ).execute()
        except HttpError as error:
            if error.resp.status == 404:
                raise FileNotFoundError(name) from error
            raise
        return int(metadata['size'])

    def path(self, name):
        if self._parse_drive_name(name) is not None:
            raise NotImplementedError(
                'Google Drive files do not have a local filesystem path.'
            )
        return self._local_storage.path(name)

    def url(self, name):
        if self._parse_drive_name(name) is not None:
            raise ValueError(
                'Private Google Drive files must be served through an authorized application view.'
            )
        return self._local_storage.url(name)
