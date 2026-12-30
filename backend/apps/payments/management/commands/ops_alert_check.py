import json
from django.core.management.base import BaseCommand
from apps.payments.alerts import run_ops_alert_check


class Command(BaseCommand):
    help = 'Independently check operational payment health thresholds and send PII-free ops alerts.'

    def add_arguments(self, parser):
        parser.add_argument('--cooldown-minutes', type=int, default=None)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        result = run_ops_alert_check(
            cooldown_minutes=options['cooldown_minutes'],
            dry_run=options['dry_run'],
        )
        self.stdout.write(json.dumps(result))
