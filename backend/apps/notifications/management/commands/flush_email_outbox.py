import json
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from apps.notifications.services import flush_email_outbox


class Command(BaseCommand):
    help = 'Flush due pending, failed, and expired-lease transactional emails from the EmailOutbox.'

    def add_arguments(self, parser):
        parser.add_argument('--max-items', type=int, default=100)
        parser.add_argument('--ignore-backoff', action='store_true')
        parser.add_argument('--deadline-seconds', type=float, default=None)

    def handle(self, *args, **options):
        try:
            stats = flush_email_outbox(
                max_items=options['max_items'],
                ignore_backoff=options['ignore_backoff'],
                deadline_seconds=options['deadline_seconds'],
            )
        except DatabaseError as exc:
            raise CommandError(f'Database unavailable during outbox flush ({type(exc).__name__}).') from exc
        self.stdout.write(json.dumps(stats))