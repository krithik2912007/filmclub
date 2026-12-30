from django.core.management import call_command
from django.db import migrations


def create_cache_table_if_missing(apps, schema_editor):
    """Create Django DatabaseCache table idempotently using Django's built-in command."""
    call_command(
        'createcachetable',
        database=schema_editor.connection.alias,
        verbosity=0,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0003_event_capacity_unit_alter_event_capacity'),
    ]

    operations = [
        migrations.RunPython(
            create_cache_table_if_missing,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
