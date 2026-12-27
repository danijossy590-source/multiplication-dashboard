from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, override_settings

from pods.storage import GoogleDriveStorage


class _FakeRequest:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class _FakeDriveFiles:
    def create(self, **kwargs):
        self.created = kwargs
        return _FakeRequest({'id': 'drive-file-id'})

    def get(self, **kwargs):
        self.requested = kwargs
        if kwargs.get('fields') == 'size':
            return _FakeRequest({'size': '42'})
        return _FakeRequest({'id': kwargs['fileId']})

    def get_media(self, **kwargs):
        self.requested = kwargs
        return _FakeRequest(None)

    def delete(self, **kwargs):
        self.deleted = kwargs['fileId']
        return _FakeRequest({})


class _FakeDriveService:
    def __init__(self):
        self.files_api = _FakeDriveFiles()

    def files(self):
        return self.files_api


class GoogleDriveStorageTests(SimpleTestCase):
    @override_settings(
        GOOGLE_DRIVE_CLIENT_ID='client-id',
        GOOGLE_DRIVE_CLIENT_SECRET='client-secret',
        GOOGLE_DRIVE_REFRESH_TOKEN='refresh-token',
        GOOGLE_DRIVE_FOLDER_ID='folder-id',
    )
    def test_saves_and_reads_private_drive_files_by_id(self):
        storage = GoogleDriveStorage()
        service = _FakeDriveService()
        storage._service = service

        saved_name = storage.save(
            'pods/books/book.pdf',
            ContentFile(b'%PDF-test'),
        )

        self.assertEqual(saved_name, 'gdrive:drive-file-id/book.pdf')
        self.assertEqual(
            service.files_api.created['body']['parents'],
            ['folder-id'],
        )
        self.assertTrue(storage.exists(saved_name))
        self.assertEqual(storage.size(saved_name), 42)
        with patch(
            'pods.storage.MediaIoBaseDownload',
            side_effect=lambda content, request, chunksize: _FakeDownloader(content),
        ):
            with storage.open(saved_name, 'rb') as stored_file:
                self.assertEqual(stored_file.read(), b'%PDF-test')

        storage.delete(saved_name)
        self.assertEqual(service.files_api.deleted, 'drive-file-id')
        with self.assertRaises(ValueError):
            storage.url(saved_name)

    @override_settings(
        GOOGLE_DRIVE_CLIENT_ID='client-id',
        GOOGLE_DRIVE_CLIENT_SECRET='',
        GOOGLE_DRIVE_REFRESH_TOKEN='',
        GOOGLE_DRIVE_FOLDER_ID='',
    )
    def test_rejects_partial_drive_configuration(self):
        with self.assertRaises(ImproperlyConfigured):
            GoogleDriveStorage().is_configured

    @override_settings(
        GOOGLE_DRIVE_REQUIRED=True,
        GOOGLE_DRIVE_CLIENT_ID='',
        GOOGLE_DRIVE_CLIENT_SECRET='',
        GOOGLE_DRIVE_REFRESH_TOKEN='',
        GOOGLE_DRIVE_FOLDER_ID='',
    )
    def test_production_does_not_silently_save_pod_books_locally(self):
        with self.assertRaises(ImproperlyConfigured):
            GoogleDriveStorage().save(
                'pods/books/book.pdf',
                ContentFile(b'%PDF-test'),
            )


class _FakeDownloader:
    def __init__(self, content):
        self.content = content

    def next_chunk(self):
        self.content.write(b'%PDF-test')
        return None, True
