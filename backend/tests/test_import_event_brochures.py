import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event


def _seed_eleven_events():
    specs = [
        ('screening-the-marquee', 'Screening / The Marquee', 'TEAM', 50000, 'DAY_2', '12:00 PM — 05:00 PM', 'Indoor Auditorium'),
        ('60-second-cinema', '60 Second Cinema', 'TEAM', 20000, 'DAY_1', '11:00 AM — 03:00 PM', 'ANEW 201'),
        ('cine-auction', 'Cine Auction', 'TEAM', 15000, 'DAY_1', '12:00 PM — 03:00 PM', 'Seminar Hall'),
        ('living-canvas', 'Living Canvas', 'TEAM', 20000, 'DAY_1', '10:00 AM — 01:00 PM', 'ANEW 101'),
        ('theatre', 'Theatre', 'TEAM', 30000, 'DAY_1', '11:00 AM — 02:00 PM', 'Indoor Auditorium'),
        ('cine-props', 'Cine Props', 'TEAM', 15000, 'UNSCHEDULED', '', ''),
        ('genreshift', 'Genreshift', 'TEAM', 15000, 'DAY_1', '10:00 AM — 02:00 PM', 'ANEW 102'),
        ('verse-to-vision', 'Verse to Vision', 'TEAM', 20000, 'DAY_2', '09:00 AM — 12:00 PM', 'ANEW 102'),
        ('maaruvedam', 'Maaruvedam', 'INDIVIDUAL', 10000, 'DAY_2', '11:00 AM — 02:00 PM', 'Seminar Hall'),
        ('cine-quest', 'Cine Quest', 'TEAM', 15000, 'UNSCHEDULED', '', ''),
        ('crossover-chaos', 'Crossover Chaos', 'TEAM', 15000, 'DAY_1', '10:00 AM — 02:00 PM', 'ANEW 103'),
    ]
    created = {}
    for idx, (slug, name, mode, fee, day, slot, venue) in enumerate(specs, start=1):
        created[slug] = Event.objects.create(
            slug=slug,
            official_name=name,
            registration_mode=mode,
            fee_paise=fee,
            day=day,
            time_slot_label=slot,
            venue=venue,
            is_published=True,
            display_order=idx,
        )
    return created


@pytest.mark.django_db
def test_brochure_import_dry_run_makes_zero_db_changes():
    events = _seed_eleven_events()
    out = StringIO()

    call_command('import_event_brochures', stdout=out)
    text = out.getvalue()

    assert 'DRY_RUN' in text
    assert 'WOULD_UPDATE' in text
    assert 'Cine Props' in text
    assert 'Registration and payment design review' in text
    assert AuditLog.objects.filter(action='EVENT_BROCHURE_IMPORTED').count() == 0
    for ev in events.values():
        ev.refresh_from_db()
        assert ev.content_sections == []


@pytest.mark.django_db
def test_brochure_import_apply_is_idempotent_and_preserves_bookings_and_commercial_fields():
    events = _seed_eleven_events()
    coord = User.objects.create_user(
        email='coord_imp@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.EVENT_COORDINATOR,
    )
    participant = User.objects.create_user(
        email='student_imp@rec.edu',
        password='StrongPassword!27',
        role=User.Role.PARTICIPANT,
    )
    marquee = events['screening-the-marquee']
    marquee.assigned_coordinators.add(coord)
    booking = Booking.objects.create(
        leader=participant,
        event=marquee,
        team_name='Existing Crew',
        amount_paise=marquee.fee_paise,
        currency='INR',
        status=Booking.Status.CONFIRMED,
    )

    out1 = StringIO()
    call_command('import_event_brochures', '--apply', stdout=out1)
    assert 'UPDATED' in out1.getvalue()
    assert Event.objects.count() == 11
    assert AuditLog.objects.filter(action='EVENT_BROCHURE_IMPORTED').count() == 10

    # Verify Cine Props (missing PDF) remained untouched
    cine_props = Event.objects.get(slug='cine-props')
    assert cine_props.content_sections == []

    # Verify commercial config, mode, booking, and coordinator assignment untouched
    marquee.refresh_from_db()
    assert marquee.fee_paise == 50000
    assert marquee.registration_mode == 'TEAM'
    assert marquee.capacity is None
    assert list(marquee.assigned_coordinators.values_list('id', flat=True)) == [coord.id]
    assert Booking.objects.filter(pk=booking.pk, status=Booking.Status.CONFIRMED).exists()

    # Theatre fee/mode and Crossover Chaos day must NOT change without explicit approval
    theatre = Event.objects.get(slug='theatre')
    assert theatre.fee_paise == 30000
    assert theatre.registration_mode == 'TEAM'
    crossover = Event.objects.get(slug='crossover-chaos')
    assert crossover.day == 'DAY_1'

    # Public API exposes imported structured content cleanly
    pub = APIClient().get('/api/events/living-canvas/')
    assert pub.status_code == 200
    assert len(pub.json()['content_sections']) >= 5
    assert pub.json()['content_sections'][0]['cards'][0]['title'] == 'Entry Size'

    # Second --apply run must be completely idempotent (zero new audit logs, zero duplicate sections)
    snapshot = list(marquee.content_sections)
    out2 = StringIO()
    call_command('import_event_brochures', '--apply', stdout=out2)
    assert 'NO_CHANGE' in out2.getvalue()
    assert AuditLog.objects.filter(action='EVENT_BROCHURE_IMPORTED').count() == 10
    marquee.refresh_from_db()
    assert marquee.content_sections == snapshot


@pytest.mark.django_db
def test_brochure_import_rejects_invalid_criteria_weight_atomically(tmp_path):
    _seed_eleven_events()
    bad_file = tmp_path / 'bad.json'
    bad_file.write_text(
        json.dumps({
            'events': [
                {
                    'target_slug': 'living-canvas',
                    'source_pdf': 'bad.pdf',
                    'content_sections': [
                        {
                            'id': 'bad-sec',
                            'type': 'criteria',
                            'heading': 'Scoring',
                            'body': '',
                            'items': [],
                            'criteria': [{'label': 'Craft', 'weight': '150%'}],
                            'cards': [],
                        }
                    ],
                }
            ]
        }),
        encoding='utf-8',
    )

    with pytest.raises(CommandError, match='between 0 and 100%'):
        call_command('import_event_brochures', '--file', str(bad_file), '--apply')

    assert Event.objects.get(slug='living-canvas').content_sections == []
