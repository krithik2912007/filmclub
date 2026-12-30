import json
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from apps.payments.models import ReconciliationRun
from apps.payments.services import reconcile_pending_payments


class Command(BaseCommand):
    help = 'Reconcile unresolved Razorpay orders, ambiguous attempts, and expired reservations.'

    def add_arguments(self, parser):
        parser.add_argument('--older-than-minutes', type=int, default=0)
        parser.add_argument('--max-bookings', type=int, default=50)
        parser.add_argument('--deadline-seconds', type=float, default=None)

    def handle(self, *args, **options):
        try:
            stats = reconcile_pending_payments(
                older_than_minutes=options['older_than_minutes'],
                max_bookings=options['max_bookings'],
                deadline_seconds=options['deadline_seconds'],
                trigger=ReconciliationRun.Trigger.CLI,
            )
        except DatabaseError as exc:
            raise CommandError(f'Database unavailable during reconciliation ({type(exc).__name__}).') from exc
        self.stdout.write(json.dumps(stats))
