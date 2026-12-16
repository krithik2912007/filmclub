import json
from django.core.management.base import BaseCommand
from apps.notifications.services import flush_email_outbox


class Command(BaseCommand):
    help = 'Flush pending and failed transactional emails from the EmailOutbox.'

    def handle(self, *args, **options):
        stats = flush_email_outbox()
        self.stdout.write(json.dumps(stats))