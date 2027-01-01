import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from rest_framework import serializers

from apps.audit.models import AuditLog
from apps.events.models import Event
from apps.events.serializers import EventAdminSerializer, sanitize_editorial_rich_text

DEFAULT_DATASET_PATH = (
    Path(__file__).resolve().parents[2] / 'data' / 'official_brochures_2027.json'
)

METADATA_ALLOWED_FIELDS = {
    'capacity',
    'capacity_unit',
    'min_team_size',
    'max_team_size',
    'day',
    'time_slot_label',
    'venue',
}


def _count_section_stats(sections: list[dict[str, Any]]) -> dict[str, int]:
    return {
        'sections': len(sections),
        'bullets': sum(len(sec.get('items') or []) for sec in sections),
        'cards': sum(len(sec.get('cards') or []) for sec in sections),
        'criteria': sum(len(sec.get('criteria') or []) for sec in sections),
    }


def _normalize_entry(entry: dict[str, Any], serializer_helper: EventAdminSerializer) -> dict[str, Any]:
    raw_sections = entry.get('content_sections')
    if not isinstance(raw_sections, list):
        raise CommandError(
            f'Event "{entry.get("target_slug")}": content_sections must be a list.'
        )

    try:
        validated_sections = serializer_helper.validate_content_sections(raw_sections)
    except serializers.ValidationError as exc:
        raise CommandError(
            f'Validation failed for "{entry.get("target_slug")}": {exc.detail}'
        ) from exc

    # Duplicate heading/id detection inside the same event
    seen_ids: set[str] = set()
    dup_ids: list[str] = []
    for sec in validated_sections:
        sec_id = sec['id']
        if sec_id in seen_ids:
            dup_ids.append(sec_id)
        seen_ids.add(sec_id)
    if dup_ids:
        raise CommandError(
            f'Duplicate section IDs detected in "{entry.get("target_slug")}": {dup_ids}'
        )

    raw_rules = entry.get('rules') or []
    cleaned_rules = [sanitize_editorial_rich_text(r) for r in raw_rules if str(r).strip()]

    raw_criteria = entry.get('judging_criteria') or []
    cleaned_criteria = [
        {
            'label': sanitize_editorial_rich_text(c.get('label')),
            'weight': sanitize_editorial_rich_text(c.get('weight')),
        }
        for c in raw_criteria
        if isinstance(c, dict) and str(c.get('label', '')).strip()
    ]

    return {
        'content_sections': validated_sections,
        'description': sanitize_editorial_rich_text(entry.get('description', '')),
        'eligibility': sanitize_editorial_rich_text(entry.get('eligibility', '')),
        'prize_pool': sanitize_editorial_rich_text(entry.get('prize_pool', ''))[:160],
        'rules': cleaned_rules,
        'judging_criteria': cleaned_criteria,
    }


def _compute_metadata_changes(
    event: Event,
    proposed: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """Compute safe, non-destructive metadata updates and flag protected commercial/mode diffs."""
    if not proposed:
        return {}, []

    changes: dict[str, Any] = {}
    warnings: list[str] = []

    if 'registration_mode' in proposed and proposed['registration_mode'] != event.registration_mode:
        warnings.append(
            f'registration_mode mismatch: DB={event.registration_mode}, brochure={proposed["registration_mode"]} (never auto-changed).'
        )

    if 'fee_paise' in proposed and proposed['fee_paise'] != event.fee_paise:
        warnings.append(
            f'fee_paise mismatch: DB={event.fee_paise}, brochure={proposed["fee_paise"]} (never auto-changed by brochure importer).'
        )

    for field in METADATA_ALLOWED_FIELDS:
        if field not in proposed:
            continue
        new_val = proposed[field]
        old_val = getattr(event, field)
        if new_val != old_val:
            changes[field] = new_val

    return changes, warnings


def _diff_fields(event: Event, payload: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    for field, new_val in payload.items():
        old_val = getattr(event, field)
        if old_val != new_val:
            changed.append(field)
    return changed


class Command(BaseCommand):
    help = (
        'Validate and idempotently import structured FILM FEST 2027 event brochure content '
        'into existing Event records. Defaults strictly to --dry-run (no database writes).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--file',
            type=str,
            default=str(DEFAULT_DATASET_PATH),
            help='Path to the structured JSON dataset.',
        )
        parser.add_argument(
            '--apply',
            action='store_true',
            default=False,
            help='Persist validated changes to PostgreSQL. Omit for dry-run only.',
        )
        parser.add_argument(
            '--include-metadata',
            action='store_true',
            default=False,
            help=(
                'When combined with --apply, also apply safe proposed metadata fields '
                '(capacity, capacity_unit, min/max_team_size, day, time_slot_label, venue). '
                'Never changes registration_mode, fee_paise, bookings, or coordinator assignments.'
            ),
        )
        parser.add_argument(
            '--slug',
            type=str,
            default='',
            help='Optional single-event slug filter.',
        )
        parser.add_argument(
            '--report-json',
            type=str,
            default='',
            help='Optional path to write a machine-readable JSON report.',
        )

    def handle(self, *args, **options):
        dataset_path = Path(options['file'])
        if not dataset_path.exists():
            raise CommandError(f'Dataset file not found: {dataset_path}')

        try:
            dataset = json.loads(dataset_path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError) as exc:
            raise CommandError(f'Failed to read JSON dataset: {exc}') from exc

        raw_events = dataset.get('events')
        if not isinstance(raw_events, list) or not raw_events:
            raise CommandError('Dataset must contain a non-empty "events" list.')

        slug_filter = (options['slug'] or '').strip()
        if slug_filter:
            raw_events = [e for e in raw_events if e.get('target_slug') == slug_filter]
            if not raw_events:
                raise CommandError(f'No event with slug "{slug_filter}" found in dataset.')

        apply_changes: bool = bool(options['apply'])
        include_metadata: bool = bool(options['include_metadata'])
        serializer_helper = EventAdminSerializer()

        # Phase 1: Validate every entry BEFORE opening any write transaction
        prepared: list[dict[str, Any]] = []
        missing_targets: list[str] = []
        for entry in raw_events:
            slug = str(entry.get('target_slug') or '').strip()
            if not slug:
                raise CommandError('Every dataset event entry must define target_slug.')

            normalized_content = _normalize_entry(entry, serializer_helper)
            event = Event.objects.filter(slug=slug).first()
            if event is None:
                missing_targets.append(slug)
                prepared.append({
                    'slug': slug,
                    'source_pdf': entry.get('source_pdf', ''),
                    'event': None,
                    'content': normalized_content,
                    'proposed_metadata': entry.get('proposed_metadata') or {},
                    'validation_notes': entry.get('validation_notes') or {},
                })
                continue

            prepared.append({
                'slug': slug,
                'source_pdf': entry.get('source_pdf', ''),
                'event': event,
                'content': normalized_content,
                'proposed_metadata': entry.get('proposed_metadata') or {},
                'validation_notes': entry.get('validation_notes') or {},
            })

        if missing_targets and apply_changes:
            raise CommandError(
                f'Cannot --apply: target event slug(s) not found in database: {missing_targets}'
            )

        rows: list[dict[str, Any]] = []

        def _process_item(item: dict[str, Any], lock_row: bool) -> dict[str, Any]:
            slug = item['slug']
            source_pdf = item['source_pdf']
            content = item['content']
            stats = _count_section_stats(content['content_sections'])
            notes = item['validation_notes']
            proposed_meta = item['proposed_metadata']

            event: Event | None = item['event']
            if event is None:
                return {
                    'slug': slug,
                    'event_id': None,
                    'official_name': slug,
                    'source_pdf': source_pdf,
                    'status': 'UNMATCHED_EVENT',
                    'changed_fields': [],
                    'proposed_metadata_diffs': {},
                    'warnings': [f'No Event row exists with slug="{slug}".'],
                    'validation_notes': notes,
                    **stats,
                }

            if lock_row:
                event = Event.objects.select_for_update().get(pk=event.pk)

            existing_sections_count = len(event.content_sections or [])
            content_changed_fields = _diff_fields(event, content)
            meta_changes, meta_warnings = _compute_metadata_changes(event, proposed_meta)

            update_payload: dict[str, Any] = {}
            for field in content_changed_fields:
                update_payload[field] = content[field]
            if include_metadata:
                for field, val in meta_changes.items():
                    update_payload[field] = val

            changed_fields = sorted(update_payload.keys())
            status_label = 'UNCHANGED'
            if not changed_fields:
                status_label = 'NO_CHANGE'
            elif apply_changes:
                for field, val in update_payload.items():
                    setattr(event, field, val)
                event.save(update_fields=[*changed_fields, 'updated_at'])
                AuditLog.objects.create(
                    actor=None,
                    action='EVENT_BROCHURE_IMPORTED',
                    target_type='Event',
                    target_id=str(event.id),
                    reason=f'Imported structured brochure content from "{source_pdf}"',
                    metadata={
                        'source_pdf': source_pdf,
                        'changed_fields': changed_fields,
                        'include_metadata': include_metadata,
                        'sections': stats['sections'],
                        'bullets': stats['bullets'],
                        'cards': stats['cards'],
                    },
                )
                status_label = 'UPDATED'
            else:
                status_label = 'WOULD_UPDATE'

            return {
                'slug': slug,
                'event_id': event.id,
                'official_name': event.official_name,
                'source_pdf': source_pdf,
                'existing_sections_count': existing_sections_count,
                'existing_bookings_count': event.bookings.count(),
                'status': status_label,
                'changed_fields': changed_fields,
                'proposed_metadata_diffs': meta_changes,
                'warnings': meta_warnings,
                'validation_notes': notes,
                **stats,
            }

        if apply_changes:
            with transaction.atomic():
                for item in prepared:
                    rows.append(_process_item(item, lock_row=True))
        else:
            for item in prepared:
                rows.append(_process_item(item, lock_row=False))

        report = {
            'mode': 'APPLY' if apply_changes else 'DRY_RUN',
            'include_metadata': include_metadata,
            'dataset': str(dataset_path),
            'total_db_events': Event.objects.count(),
            'skipped_documents': dataset.get('skipped_documents', []),
            'missing_events': dataset.get('missing_events', []),
            'results': rows,
        }

        self._print_report(report)

        if options['report_json']:
            out_path = Path(options['report_json'])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
            self.stdout.write(f'\nSaved JSON report to: {out_path}')

    def _print_report(self, report: dict[str, Any]) -> None:
        self.stdout.write(
            self.style.SUCCESS(
                f'=== FILM FEST 2027 BROCHURE IMPORT ({report["mode"]}) ==='
            )
        )
        self.stdout.write(f'Database Events Total : {report["total_db_events"]}')
        self.stdout.write(f'Include Metadata      : {report["include_metadata"]}\n')

        header = (
            f'{"ID":>3} | {"EVENT":<24} | {"SEC":>3} | {"BUL":>3} | {"CRD":>3} | {"CRT":>3} | '
            f'{"OLD":>3} | {"STATUS":<15} | SOURCE PDF'
        )
        self.stdout.write(header)
        self.stdout.write('-' * len(header))
        for r in report['results']:
            self.stdout.write(
                f'{str(r["event_id"] or "-"):>3} | {r["official_name"][:24]:<24} | '
                f'{r["sections"]:>3} | {r["bullets"]:>3} | {r["cards"]:>3} | {r["criteria"]:>3} | '
                f'{str(r.get("existing_sections_count", "-")):>3} | {r["status"]:<15} | {r["source_pdf"]}'
            )

        if report['skipped_documents']:
            self.stdout.write('\nSkipped Non-Event Documents:')
            for doc in report['skipped_documents']:
                self.stdout.write(f'  - {doc["source_pdf"]}: {doc["reason"]}')

        if report['missing_events']:
            self.stdout.write('\nDatabase Events Missing a Brochure PDF:')
            for ev in report['missing_events']:
                self.stdout.write(f'  - {ev["official_name"]} ({ev["target_slug"]}): {ev["reason"]}')

        self.stdout.write('\nValidation Flags & Proposed Metadata Diffs:')
        for r in report['results']:
            notes = r.get('validation_notes') or {}
            diffs = r.get('proposed_metadata_diffs') or {}
            warnings = r.get('warnings') or []
            conflicts = notes.get('conflicts') or []
            missing = notes.get('missing') or []
            typos = notes.get('typos_or_unreadable') or []
            if not (diffs or warnings or conflicts or missing or typos):
                continue
            self.stdout.write(f'\n[{r["official_name"]} (id={r["event_id"]})]')
            if diffs:
                self.stdout.write(f'  Proposed metadata diffs (NOT applied without --include-metadata): {diffs}')
            for w in warnings:
                self.stdout.write(f'  WARN     : {w}')
            for c in conflicts:
                self.stdout.write(f'  CONFLICT : {c}')
            for m in missing:
                self.stdout.write(f'  MISSING  : {m}')
            for t in typos:
                self.stdout.write(f'  TYPO/PDF : {t}')
