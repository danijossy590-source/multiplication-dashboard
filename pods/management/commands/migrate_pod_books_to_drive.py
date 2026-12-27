from django.core.management.base import BaseCommand, CommandError

from pods.models import PodBook


_BOOK_FILE_FIELDS = ('document', 'reader_pdf')


class Command(BaseCommand):
    help = 'Move existing Pod book files from local media storage to Google Drive.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Report which local files can be moved without uploading or changing records.',
        )

    def handle(self, *args, **options):
        books = PodBook.objects.all().order_by('pk')
        storage = books.first().document.storage if books.exists() else None
        if storage is None:
            self.stdout.write('No Pod books found.')
            return
        if not storage.is_configured:
            raise CommandError(
                'Google Drive is not configured. Set its four environment variables before migrating files.'
            )

        dry_run = options['dry_run']
        seen_names = {}
        migrated_count = 0
        missing_count = 0

        for book in books:
            for field_name in _BOOK_FILE_FIELDS:
                field_file = getattr(book, field_name)
                old_name = field_file.name
                if not old_name:
                    continue
                if storage.is_drive_name(old_name):
                    continue
                if old_name in seen_names:
                    if not dry_run:
                        setattr(book, field_name, seen_names[old_name])
                        book.save(update_fields=[field_name])
                    migrated_count += 1
                    continue
                if not storage.exists(old_name):
                    self.stderr.write(
                        f'Missing local file for PodBook {book.pk} ({field_name}): {old_name}'
                    )
                    missing_count += 1
                    continue
                if dry_run:
                    self.stdout.write(
                        f'Would migrate PodBook {book.pk} ({field_name}): {old_name}'
                    )
                    migrated_count += 1
                    continue

                with field_file.open('rb') as source:
                    new_name = storage.save(old_name, source)
                setattr(book, field_name, new_name)
                book.save(update_fields=[field_name])
                storage.delete(old_name)
                seen_names[old_name] = new_name
                migrated_count += 1

        summary = (
            f'{"Would migrate" if dry_run else "Migrated"} {migrated_count} '
            f'Pod book file reference(s); {missing_count} local file(s) were missing.'
        )
        self.stdout.write(summary)
