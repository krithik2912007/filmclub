import json
from django.core.management.base import BaseCommand
from apps.payments.services import reconcile_pending_payments


class Command(BaseCommand):
    help = 'Reconcile unfinished Razorpay payment orders and expire stale reservation holds.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--older-than-minutes',
            type=int,
            default=5,
            help='Minimum order age in minutes before polling Razorpay (default: 5).',
        )

    def handle(self, *args, **options):
        stats = reconcile_pending_payments(older_than_minutes=options['older_than_minutes'])
        self.stdout.write(json.dumps(stats))