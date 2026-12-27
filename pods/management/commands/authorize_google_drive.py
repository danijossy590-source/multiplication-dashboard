from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build


_DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
_FOLDER_NAME = 'Multiply Pod Books'


class Command(BaseCommand):
    help = 'Authorize this app to store Pod books in a private Google Drive folder.'

    def add_arguments(self, parser):
        parser.add_argument(
            'client_secrets',
            help='Path to the downloaded OAuth Desktop client JSON file.',
        )
        parser.add_argument(
            '--env-file',
            default=str(settings.BASE_DIR / '.google-drive.env'),
            help='File to write the Google Drive environment settings to.',
        )

    def handle(self, *args, **options):
        client_secrets = Path(options['client_secrets']).expanduser()
        if not client_secrets.is_file():
            raise CommandError(f'OAuth client file not found: {client_secrets}')

        flow = InstalledAppFlow.from_client_secrets_file(
            str(client_secrets),
            scopes=[_DRIVE_SCOPE],
        )
        credentials = flow.run_local_server(
            port=0,
            access_type='offline',
            prompt='consent',
        )
        if not credentials.refresh_token:
            raise CommandError(
                'Google did not return a refresh token. Revoke this app in your Google account permissions and run the command again.'
            )

        drive = build(
            'drive',
            'v3',
            credentials=credentials,
            cache_discovery=False,
        )
        folder_query = drive.files().list(
            q=(
                f"name = '{_FOLDER_NAME}' and "
                "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
            ),
            pageSize=1,
            fields='files(id)',
        ).execute()
        folders = folder_query.get('files', [])
        if folders:
            folder_id = folders[0]['id']
        else:
            folder = drive.files().create(
                body={
                    'name': _FOLDER_NAME,
                    'mimeType': 'application/vnd.google-apps.folder',
                },
                fields='id',
            ).execute()
            folder_id = folder['id']

        env_content = '\n'.join([
            f'GOOGLE_DRIVE_CLIENT_ID={flow.client_config["client_id"]}',
            f'GOOGLE_DRIVE_CLIENT_SECRET={flow.client_config["client_secret"]}',
            f'GOOGLE_DRIVE_REFRESH_TOKEN={credentials.refresh_token}',
            f'GOOGLE_DRIVE_FOLDER_ID={folder_id}',
            '',
        ])
        env_path = Path(options['env_file']).expanduser()
        env_path.write_text(env_content, encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(
            f'Google Drive is authorized. Copy the four settings from {env_path} into the web service environment, then delete that local file.'
        ))
