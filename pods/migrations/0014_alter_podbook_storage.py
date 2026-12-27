import pods.storage
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pods', '0013_alter_pod_book_club_enabled_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='podbook',
            name='document',
            field=models.FileField(
                max_length=512,
                storage=pods.storage.GoogleDriveStorage(),
                upload_to='pods/books/',
            ),
        ),
        migrations.AlterField(
            model_name='podbook',
            name='reader_pdf',
            field=models.FileField(
                blank=True,
                max_length=512,
                storage=pods.storage.GoogleDriveStorage(),
                upload_to='pods/books/readers/',
            ),
        ),
    ]
