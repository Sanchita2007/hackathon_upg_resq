from django.core.management.base import BaseCommand

from disasters.dispatch import dispatch_queued_deliveries


class Command(BaseCommand):
    help = 'Process queued disaster alert deliveries with atomic claim, retry backoff, and stuck-row recovery.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=100,
            help='Maximum number of queued delivery rows to claim in this run (default: 100).',
        )
        parser.add_argument(
            '--event-id',
            type=str,
            default=None,
            help='Optional DisasterEvent UUID to process only deliveries for that event.',
        )
        parser.add_argument(
            '--stuck-timeout',
            type=int,
            default=None,
            help='Optional override (seconds) for recovering rows stuck in sending.',
        )

    def handle(self, *args, **options):
        summary = dispatch_queued_deliveries(
            limit=options['limit'],
            event_id=options['event_id'],
            stuck_timeout_seconds=options['stuck_timeout'],
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Dispatch complete: recovered={summary.recovered} "
                f"claimed={summary.claimed} "
                f"provider_accepted={summary.provider_accepted} "
                f"retried={summary.retried} "
                f"failed={summary.failed} "
                f"skipped={summary.skipped}"
            )
        )
