import json
import re
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from .models import Event, FestivalSiteSettings

User = get_user_model()

MAX_DISC_IMAGE_BYTES = 5 * 1024 * 1024
MAX_BACKGROUND_IMAGE_BYTES = 10 * 1024 * 1024

_TAG_CANONICAL_MAP = {
    'strong': 'b',
    'b': 'b',
    'em': 'i',
    'i': 'i',
    'u': 'u',
    'mark': 'mark',
}
_SAFE_INLINE_TAG_RE = re.compile(r'<\s*(/?)\s*(b|strong|i|em|u|mark)(?:\s+[^>]*)?>', re.IGNORECASE)
_DISALLOWED_HTML_TAG_RE = re.compile(
    r'<\s*/?\s*(?:script|style|iframe|object|embed|applet|svg|math|img|video|audio|source|a|div|span|p|h[1-6]|ul|ol|li|table|tr|td|th|form|input|textarea|button|select|option|meta|link|base|body|html|head)\b[^>]*>',
    re.IGNORECASE,
)


def sanitize_editorial_rich_text(raw: object) -> str:
    """Keep plain text and canonical inline formatting tags (<b>, <i>, <u>, <mark>) while stripping unsafe HTML."""
    text = str(raw or '').strip()
    if not text:
        return ''
    text = _DISALLOWED_HTML_TAG_RE.sub('', text)
    text = re.sub(r'\s+on[a-z]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', '', text, flags=re.IGNORECASE)

    def _canon(match: re.Match) -> str:
        slash = '/' if match.group(1) else ''
        tag = _TAG_CANONICAL_MAP[match.group(2).lower()]
        return f'<{slash}{tag}>'

    return _SAFE_INLINE_TAG_RE.sub(_canon, text)


def strip_editorial_rich_text_tags(text: str) -> str:
    return _SAFE_INLINE_TAG_RE.sub('', text or '')


def _resolve_file_url(file_field, request) -> str | None:
    if not file_field:
        return None
    url = file_field.url
    return request.build_absolute_uri(url) if request else url


def _get_event_occupancy(obj: Event, context: dict | None = None) -> dict[str, int | None]:
    cached = getattr(obj, '_occupancy_snapshot_cache', None)
    if cached is not None:
        return cached
    ctx_cache = context.setdefault('_event_occupancy_cache', {}) if context is not None else None
    if ctx_cache is not None and obj.pk in ctx_cache:
        return ctx_cache[obj.pk]
    if hasattr(obj, 'annotated_occupied_bookings'):
        occupied_bookings = int(obj.annotated_occupied_bookings or 0)
        occupied_participants = int(getattr(obj, 'annotated_occupied_participants', 0) or 0)
        occupied_for_unit = (
            occupied_participants
            if obj.capacity_unit == Event.CapacityUnit.PARTICIPANTS
            else occupied_bookings
        )
        snapshot: dict[str, int | None] = {
            'occupied_bookings': occupied_bookings,
            'occupied_participants': occupied_participants,
            'pending_bookings_count': int(getattr(obj, 'annotated_pending_bookings', 0) or 0),
            'pending_participants_count': int(getattr(obj, 'annotated_pending_participants', 0) or 0),
            'remaining_capacity': (
                max(0, obj.capacity - occupied_for_unit)
                if obj.capacity is not None
                else None
            ),
        }
    else:
        from apps.bookings.services import get_event_occupancy_snapshot
        snapshot = get_event_occupancy_snapshot(obj)
    setattr(obj, '_occupancy_snapshot_cache', snapshot)
    if ctx_cache is not None and obj.pk is not None:
        ctx_cache[obj.pk] = snapshot
    return snapshot

VALID_CONTENT_SECTION_TYPES = {
    'overview',
    'format',
    'rounds',
    'rules',
    'criteria',
    'submission',
    'eligibility',
    'prizes',
    'additional',
}


class JsonFormField(serializers.JSONField):
    """Accept both parsed JSON lists/dicts and JSON-encoded strings from multipart/form-data."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            stripped = data.strip()
            if not stripped:
                return []
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise serializers.ValidationError('Must be valid JSON.') from exc
        return super().to_internal_value(data)


class EventSummarySerializer(serializers.ModelSerializer):
    """Lightweight event payload for paginated admin booking lists (avoids heavy JSON/M2M queries)."""

    fee_rupees = serializers.IntegerField(read_only=True)
    day_label = serializers.CharField(source='get_day_display', read_only=True)

    class Meta:
        model = Event
        fields = [
            'id',
            'slug',
            'official_name',
            'short_name',
            'code',
            'registration_mode',
            'fee_rupees',
            'currency',
            'capacity',
            'capacity_unit',
            'day',
            'day_label',
            'time_slot_label',
            'venue',
        ]


class EventPublicSerializer(serializers.ModelSerializer):
    fee_rupees = serializers.IntegerField(read_only=True)
    disc_image_resolved = serializers.SerializerMethodField()
    hero_bg_desktop_resolved = serializers.SerializerMethodField()
    hero_bg_mobile_resolved = serializers.SerializerMethodField()
    day_label = serializers.CharField(source='get_day_display', read_only=True)
    schedule_display = serializers.SerializerMethodField()
    team_label = serializers.SerializerMethodField()
    remaining_capacity = serializers.SerializerMethodField()

    class Meta:
        model = Event
        fields = [
            'id',
            'slug',
            'official_name',
            'short_name',
            'code',
            'category',
            'edition',
            'format_label',
            'tagline',
            'description',
            'registration_mode',
            'fee_paise',
            'fee_rupees',
            'currency',
            'capacity',
            'capacity_unit',
            'remaining_capacity',
            'min_team_size',
            'max_team_size',
            'team_label',
            'allow_cross_college',
            'requires_submission_link',
            'submission_link_label',
            'submission_link_placeholder',
            'registration_opens_at',
            'registration_closes_at',
            'is_published',
            'is_registration_open',
            'day',
            'day_label',
            'start_at',
            'end_at',
            'time_slot_label',
            'venue',
            'is_schedule_published',
            'schedule_display',
            'coordinators',
            'content_sections',
            'eligibility',
            'rules',
            'judging_criteria',
            'pull_quotes',
            'prize_pool',
            'display_order',
            'disc_image_resolved',
            'hero_bg_desktop_resolved',
            'hero_bg_mobile_resolved',
            'disc_motif',
            'disc_bg_primary',
            'disc_bg_secondary',
            'disc_accent',
            'disc_title_color',
            'disc_rim_text_color',
            'disc_title_font',
            'disc_title_top',
            'disc_title_main',
            'disc_title_sub',
            'rim_credits',
            'rim_footer',
        ]

    def get_disc_image_resolved(self, obj: Event) -> str | None:
        if obj.disc_image:
            return _resolve_file_url(obj.disc_image, self.context.get('request'))
        return obj.disc_image_url or None

    def get_hero_bg_desktop_resolved(self, obj: Event) -> str | None:
        return _resolve_file_url(obj.hero_bg_desktop, self.context.get('request'))

    def get_hero_bg_mobile_resolved(self, obj: Event) -> str | None:
        return _resolve_file_url(obj.hero_bg_mobile, self.context.get('request'))

    def get_schedule_display(self, obj: Event) -> str:
        if not obj.is_schedule_published or obj.day == Event.FestivalDay.UNSCHEDULED:
            return 'Schedule pending organizer confirmation'
        slot = obj.time_slot_label
        if not slot and obj.start_at and obj.end_at:
            slot = f"{obj.start_at.strftime('%I:%M %p').lstrip('0')} — {obj.end_at.strftime('%I:%M %p').lstrip('0')}"
        parts = [p for p in [obj.get_day_display(), slot, obj.venue] if p]
        return ' · '.join(parts)

    def to_representation(self, instance: Event):
        data = super().to_representation(instance)
        assigned = list(instance.assigned_coordinators.all())
        if assigned:
            data['coordinators'] = [u.full_name or u.email for u in assigned]
        return data

    def get_team_label(self, obj: Event) -> str:
        if obj.registration_mode == Event.RegistrationMode.INDIVIDUAL:
            return 'Individual Entry'
        if obj.min_team_size and obj.max_team_size:
            if obj.min_team_size == obj.max_team_size:
                return f'{obj.min_team_size} Members per Team'
            return f'{obj.min_team_size}–{obj.max_team_size} Members per Team'
        if obj.max_team_size:
            return f'Up to {obj.max_team_size} Members per Team'
        if obj.min_team_size:
            return f'Min {obj.min_team_size} Members per Team'
        return 'Team Entry (Size TBD by Organizers)'

    def get_remaining_capacity(self, obj: Event) -> int | None:
        return _get_event_occupancy(obj, self.context)['remaining_capacity']


DOSSIER_DETAIL_ONLY_FIELDS = frozenset({
    'description',
    'content_sections',
    'eligibility',
    'rules',
    'judging_criteria',
    'pull_quotes',
})


class EventPublicListSerializer(EventPublicSerializer):
    """Lightweight public event catalogue serializer omitting full dossier-only fields."""

    class Meta(EventPublicSerializer.Meta):
        fields = [f for f in EventPublicSerializer.Meta.fields if f not in DOSSIER_DETAIL_ONLY_FIELDS]


class EventAdminSerializer(EventPublicSerializer):
    fee_rupees = serializers.IntegerField(required=False, min_value=0)
    coordinators = JsonFormField(required=False, default=list)
    assigned_coordinator_ids = JsonFormField(required=False, write_only=True)
    assigned_coordinator_details = serializers.SerializerMethodField()
    content_sections = JsonFormField(required=False, default=list)
    rules = JsonFormField(required=False, default=list)
    judging_criteria = JsonFormField(required=False, default=list)
    pull_quotes = JsonFormField(required=False, default=list)
    clear_disc_image = serializers.BooleanField(write_only=True, required=False, default=False)
    clear_hero_bg_desktop = serializers.BooleanField(write_only=True, required=False, default=False)
    clear_hero_bg_mobile = serializers.BooleanField(write_only=True, required=False, default=False)
    occupied_bookings = serializers.SerializerMethodField()
    occupied_participants = serializers.SerializerMethodField()
    pending_bookings_count = serializers.SerializerMethodField()
    pending_participants_count = serializers.SerializerMethodField()

    class Meta(EventPublicSerializer.Meta):
        fields = EventPublicSerializer.Meta.fields + [
            'assigned_coordinator_ids',
            'assigned_coordinator_details',
            'occupied_bookings',
            'occupied_participants',
            'pending_bookings_count',
            'pending_participants_count',
            'disc_image',
            'disc_image_url',
            'clear_disc_image',
            'hero_bg_desktop',
            'hero_bg_mobile',
            'clear_hero_bg_desktop',
            'clear_hero_bg_mobile',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {
            'slug': {'required': False, 'allow_blank': True},
        }

    def get_occupied_bookings(self, obj: Event) -> int:
        return int(_get_event_occupancy(obj, self.context)['occupied_bookings'] or 0)

    def get_occupied_participants(self, obj: Event) -> int:
        return int(_get_event_occupancy(obj, self.context)['occupied_participants'] or 0)

    def get_pending_bookings_count(self, obj: Event) -> int:
        return int(_get_event_occupancy(obj, self.context)['pending_bookings_count'] or 0)

    def get_pending_participants_count(self, obj: Event) -> int:
        return int(_get_event_occupancy(obj, self.context)['pending_participants_count'] or 0)

    def get_assigned_coordinator_details(self, obj: Event) -> list[dict]:
        return [
            {
                'id': u.id,
                'full_name': u.full_name or u.email,
                'email': u.email,
            }
            for u in obj.assigned_coordinators.all()
        ]

    def to_representation(self, instance: Event):
        data = super().to_representation(instance)
        data['assigned_coordinator_ids'] = [u.id for u in instance.assigned_coordinators.all()]
        return data

    def validate_content_sections(self, value):
        if value in (None, ''):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError('content_sections must be a list of section objects.')
        normalized = []
        for idx, raw in enumerate(value):
            if not isinstance(raw, dict):
                raise serializers.ValidationError(f'Section #{idx + 1} must be an object.')
            sec_type = str(raw.get('type') or '').strip()
            if sec_type not in VALID_CONTENT_SECTION_TYPES:
                raise serializers.ValidationError(
                    f'Section #{idx + 1} has unsupported type "{sec_type}".'
                )
            heading = sanitize_editorial_rich_text(raw.get('heading'))
            if not strip_editorial_rich_text_tags(heading).strip():
                raise serializers.ValidationError(f'Section #{idx + 1} requires a heading.')
            body = sanitize_editorial_rich_text(raw.get('body'))
            raw_items = raw.get('items') or []
            if not isinstance(raw_items, list):
                raise serializers.ValidationError(f'Section "{heading}" items must be a list.')
            items = [
                cleaned
                for cleaned in (sanitize_editorial_rich_text(item) for item in raw_items)
                if strip_editorial_rich_text_tags(cleaned).strip()
            ]
            raw_criteria = raw.get('criteria') or []
            if not isinstance(raw_criteria, list):
                raise serializers.ValidationError(f'Section "{heading}" criteria must be a list.')
            criteria = []
            for c_idx, c in enumerate(raw_criteria):
                if not isinstance(c, dict):
                    raise serializers.ValidationError(
                        f'Section "{heading}" criterion #{c_idx + 1} must be an object.'
                    )
                label = sanitize_editorial_rich_text(c.get('label'))
                weight = sanitize_editorial_rich_text(c.get('weight'))
                if not strip_editorial_rich_text_tags(label).strip():
                    continue
                if weight:
                    numeric = strip_editorial_rich_text_tags(weight).rstrip('%').strip()
                    if numeric:
                        try:
                            val = float(numeric)
                        except ValueError as exc:
                            raise serializers.ValidationError(
                                f'Criterion "{label}" weight must be a percentage number.'
                            ) from exc
                        if val < 0 or val > 100:
                            raise serializers.ValidationError(
                                f'Criterion "{label}" weight must be between 0 and 100%.'
                            )
                criteria.append({'label': label, 'weight': weight})

            raw_cards = raw.get('cards') or []
            if not isinstance(raw_cards, list):
                raise serializers.ValidationError(f'Section "{heading}" cards must be a list.')
            cards = []
            for card_idx, card in enumerate(raw_cards[:24]):
                if not isinstance(card, dict):
                    raise serializers.ValidationError(
                        f'Section "{heading}" card #{card_idx + 1} must be an object.'
                    )
                title = sanitize_editorial_rich_text(card.get('title'))
                value_txt = sanitize_editorial_rich_text(card.get('value'))
                if not strip_editorial_rich_text_tags(title).strip() and not strip_editorial_rich_text_tags(value_txt).strip():
                    continue
                cards.append({
                    'id': str(card.get('id') or f'card-{idx + 1}-{card_idx + 1}').strip()[:64],
                    'title': title[:240],
                    'value': value_txt[:240],
                })

            normalized.append({
                'id': str(raw.get('id') or f'sec-{idx + 1}').strip()[:64],
                'type': sec_type,
                'heading': heading[:240],
                'body': body,
                'items': items,
                'criteria': criteria,
                'cards': cards,
            })
        return normalized

    def validate_assigned_coordinator_ids(self, value):
        if value is None:
            return None
        if not isinstance(value, list):
            raise serializers.ValidationError('assigned_coordinator_ids must be a list of user IDs.')
        try:
            ids = list(dict.fromkeys(int(v) for v in value))
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError('All coordinator IDs must be valid integers.') from exc
        if not ids:
            return []
        users = list(
            User.objects.filter(
                id__in=ids,
                is_active=True,
                role=User.Role.EVENT_COORDINATOR,
            )
        )
        found_ids = {u.id for u in users}
        invalid_ids = [uid for uid in ids if uid not in found_ids]
        if invalid_ids:
            raise serializers.ValidationError(
                f'Invalid or non-coordinator user IDs: {invalid_ids}. Only active EVENT_COORDINATOR users can be assigned.'
            )
        return ids

    def _assert_can_assign_coordinators(self):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            raise PermissionDenied('Authentication required.')
        if user.is_superuser or user.is_staff or getattr(user, 'role', '') in {'SUPER_ADMIN', 'TECH_ADMIN'}:
            return
        raise PermissionDenied('Only Super Admin or Technical Admin can modify coordinator assignments.')

    def validate_disc_image(self, image):
        if image and image.size > MAX_DISC_IMAGE_BYTES:
            raise serializers.ValidationError('Disc image must be 5 MB or smaller.')
        return image

    def validate_hero_bg_desktop(self, image):
        if image and image.size > MAX_BACKGROUND_IMAGE_BYTES:
            raise serializers.ValidationError('Desktop background image must be 10 MB or smaller.')
        return image

    def validate_hero_bg_mobile(self, image):
        if image and image.size > MAX_BACKGROUND_IMAGE_BYTES:
            raise serializers.ValidationError('Mobile background image must be 10 MB or smaller.')
        return image

    def validate_description(self, value):
        return sanitize_editorial_rich_text(value)

    def validate_tagline(self, value):
        cleaned = str(value or '').strip()
        if len(cleaned) > 240:
            raise serializers.ValidationError('Event tagline must be 240 characters or fewer.')
        return cleaned

    def validate_eligibility(self, value):
        return sanitize_editorial_rich_text(value)

    def validate_prize_pool(self, value):
        return sanitize_editorial_rich_text(value)[:240]

    def validate_rules(self, value):
        if value in (None, ''):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError('rules must be a list of strings.')
        return [
            cleaned
            for cleaned in (sanitize_editorial_rich_text(r) for r in value)
            if strip_editorial_rich_text_tags(cleaned).strip()
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        mode = attrs.get('registration_mode', getattr(self.instance, 'registration_mode', Event.RegistrationMode.TEAM))
        min_sz = attrs.get('min_team_size', getattr(self.instance, 'min_team_size', None))
        max_sz = attrs.get('max_team_size', getattr(self.instance, 'max_team_size', None))

        if mode == Event.RegistrationMode.INDIVIDUAL:
            attrs['min_team_size'] = 1
            attrs['max_team_size'] = 1
        elif min_sz is not None and max_sz is not None and max_sz < min_sz:
            raise serializers.ValidationError({'max_team_size': 'Max team size must be >= min team size.'})

        if 'fee_rupees' in attrs:
            attrs['fee_paise'] = attrs.pop('fee_rupees') * 100

        return attrs

    def create(self, validated_data):
        validated_data.pop('clear_disc_image', False)
        validated_data.pop('clear_hero_bg_desktop', False)
        validated_data.pop('clear_hero_bg_mobile', False)
        coord_ids = validated_data.pop('assigned_coordinator_ids', None)
        if coord_ids is not None:
            self._assert_can_assign_coordinators()

        upload_specs = (
            ('disc_image', validated_data.pop('disc_image', None)),
            ('hero_bg_desktop', validated_data.pop('hero_bg_desktop', None)),
            ('hero_bg_mobile', validated_data.pop('hero_bg_mobile', None)),
        )
        uploaded_files: list[tuple[str, object, str]] = []

        for field_name, file_obj in upload_specs:
            if file_obj is not None:
                field = Event._meta.get_field(field_name)
                try:
                    target_name = field.generate_filename(None, file_obj.name)
                    saved_name = field.storage.save(target_name, file_obj)
                    uploaded_files.append((field_name, field, saved_name))
                except Exception as exc:
                    for _, prev_field, prev_name in uploaded_files:
                        try:
                            prev_field.storage.delete(prev_name)
                        except Exception:
                            pass
                    raise serializers.ValidationError({field_name: f'Image upload failed: {exc}'}) from exc

        try:
            with transaction.atomic():
                for field_name, _, saved_name in uploaded_files:
                    validated_data[field_name] = saved_name
                instance = super().create(validated_data)
                if coord_ids is not None:
                    instance.assigned_coordinators.set(coord_ids)
                    instance.coordinators = [
                        u.full_name or u.email for u in instance.assigned_coordinators.all()
                    ]
                    instance.save(update_fields=['coordinators'])
                return instance
        except Exception:
            for _, field, saved_name in uploaded_files:
                try:
                    field.storage.delete(saved_name)
                except Exception:
                    pass
            raise

    def update(self, instance, validated_data):
        from apps.bookings.services import count_occupied_capacity_units

        clear_flags = {
            'disc_image': validated_data.pop('clear_disc_image', False),
            'hero_bg_desktop': validated_data.pop('clear_hero_bg_desktop', False),
            'hero_bg_mobile': validated_data.pop('clear_hero_bg_mobile', False),
        }
        new_files = {
            'disc_image': validated_data.pop('disc_image', None),
            'hero_bg_desktop': validated_data.pop('hero_bg_desktop', None),
            'hero_bg_mobile': validated_data.pop('hero_bg_mobile', None),
        }
        coord_ids = validated_data.pop('assigned_coordinator_ids', None)
        if coord_ids is not None:
            current_ids = sorted(instance.assigned_coordinators.values_list('id', flat=True))
            if sorted(coord_ids) != current_ids:
                self._assert_can_assign_coordinators()

        # Perform external media uploads strictly OUTSIDE the Event database row lock
        uploaded: dict[str, tuple[object, str]] = {}
        old_names: dict[str, tuple[object, str]] = {}
        for field_name, new_file in new_files.items():
            field = instance._meta.get_field(field_name)
            existing_file = getattr(instance, field_name)
            old_names[field_name] = (field, existing_file.name if existing_file else '')
            if new_file is not None:
                try:
                    target_name = field.generate_filename(instance, new_file.name)
                    saved_name = field.storage.save(target_name, new_file)
                    uploaded[field_name] = (field, saved_name)
                except Exception as exc:
                    for u_field, u_name in uploaded.values():
                        try:
                            u_field.storage.delete(u_name)
                        except Exception:
                            pass
                    raise serializers.ValidationError({field_name: f'Image upload failed: {exc}'}) from exc

        try:
            with transaction.atomic():
                locked_event = Event.objects.select_for_update().get(pk=instance.pk)
                target_unit = validated_data.get('capacity_unit', locked_event.capacity_unit)
                target_capacity = validated_data.get('capacity', locked_event.capacity)
                if target_capacity is not None:
                    occupied = count_occupied_capacity_units(
                        locked_event,
                        timezone.now(),
                        unit_override=target_unit,
                    )
                    if target_capacity < occupied:
                        unit_label = (
                            'participants'
                            if target_unit == Event.CapacityUnit.PARTICIPANTS
                            else 'bookings'
                        )
                        raise serializers.ValidationError({
                            'capacity': (
                                f'Cannot set capacity to {target_capacity}: {occupied} {unit_label} '
                                f'already occupy active or confirmed slots.'
                            )
                        })

                for attr, value in validated_data.items():
                    setattr(locked_event, attr, value)

                for field_name in ('disc_image', 'hero_bg_desktop', 'hero_bg_mobile'):
                    if field_name in uploaded:
                        getattr(locked_event, field_name).name = uploaded[field_name][1]
                    elif clear_flags[field_name]:
                        getattr(locked_event, field_name).name = None

                locked_event.save()
                if coord_ids is not None:
                    locked_event.assigned_coordinators.set(coord_ids)
                    locked_event.coordinators = [
                        u.full_name or u.email for u in locked_event.assigned_coordinators.all()
                    ]
                    locked_event.save(update_fields=['coordinators'])
                if hasattr(locked_event, '_occupancy_snapshot_cache'):
                    delattr(locked_event, '_occupancy_snapshot_cache')
        except Exception:
            for u_field, u_name in uploaded.values():
                try:
                    u_field.storage.delete(u_name)
                except Exception:
                    pass
            raise

        # Clean up replaced/cleared storage files only AFTER commit, outside any DB lock
        for field_name, (old_field, old_name) in old_names.items():
            new_saved_name = uploaded[field_name][1] if field_name in uploaded else None
            if old_name and (new_saved_name is not None or clear_flags[field_name]) and old_name != new_saved_name:
                try:
                    old_field.storage.delete(old_name)
                except Exception:
                    pass

        return locked_event


class FestivalSiteSettingsSerializer(serializers.ModelSerializer):
    homepage_bg_desktop_resolved = serializers.SerializerMethodField()
    homepage_bg_mobile_resolved = serializers.SerializerMethodField()
    clear_homepage_bg_desktop = serializers.BooleanField(write_only=True, required=False, default=False)
    clear_homepage_bg_mobile = serializers.BooleanField(write_only=True, required=False, default=False)
    updated_by_email = serializers.CharField(source='updated_by.email', read_only=True, default='')

    class Meta:
        model = FestivalSiteSettings
        fields = [
            'homepage_bg_desktop',
            'homepage_bg_mobile',
            'homepage_bg_desktop_resolved',
            'homepage_bg_mobile_resolved',
            'clear_homepage_bg_desktop',
            'clear_homepage_bg_mobile',
            'updated_by_email',
            'updated_at',
        ]
        read_only_fields = ['updated_by_email', 'updated_at']
        extra_kwargs = {
            'homepage_bg_desktop': {'write_only': True, 'required': False},
            'homepage_bg_mobile': {'write_only': True, 'required': False},
        }

    def get_homepage_bg_desktop_resolved(self, obj: FestivalSiteSettings) -> str | None:
        return _resolve_file_url(obj.homepage_bg_desktop, self.context.get('request'))

    def get_homepage_bg_mobile_resolved(self, obj: FestivalSiteSettings) -> str | None:
        return _resolve_file_url(obj.homepage_bg_mobile, self.context.get('request'))

    def validate_homepage_bg_desktop(self, image):
        if image and image.size > MAX_BACKGROUND_IMAGE_BYTES:
            raise serializers.ValidationError('Homepage desktop background must be 10 MB or smaller.')
        return image

    def validate_homepage_bg_mobile(self, image):
        if image and image.size > MAX_BACKGROUND_IMAGE_BYTES:
            raise serializers.ValidationError('Homepage mobile background must be 10 MB or smaller.')
        return image

    def update(self, instance, validated_data):
        clear_desktop = validated_data.pop('clear_homepage_bg_desktop', False)
        clear_mobile = validated_data.pop('clear_homepage_bg_mobile', False)
        new_desktop = validated_data.pop('homepage_bg_desktop', None)
        new_mobile = validated_data.pop('homepage_bg_mobile', None)

        uploaded: dict[str, tuple[object, str]] = {}
        old_names: dict[str, tuple[object, str]] = {}
        for field_name, new_file in (
            ('homepage_bg_desktop', new_desktop),
            ('homepage_bg_mobile', new_mobile),
        ):
            field = instance._meta.get_field(field_name)
            existing_file = getattr(instance, field_name)
            old_names[field_name] = (field, existing_file.name if existing_file else '')
            if new_file is not None:
                try:
                    target_name = field.generate_filename(instance, new_file.name)
                    saved_name = field.storage.save(target_name, new_file)
                    uploaded[field_name] = (field, saved_name)
                except Exception as exc:
                    for u_field, u_name in uploaded.values():
                        try:
                            u_field.storage.delete(u_name)
                        except Exception:
                            pass
                    raise serializers.ValidationError({field_name: f'Image upload failed: {exc}'}) from exc

        request = self.context.get('request')
        actor = getattr(request, 'user', None)

        try:
            with transaction.atomic():
                locked = FestivalSiteSettings.objects.select_for_update().get(pk=instance.pk)
                if 'homepage_bg_desktop' in uploaded:
                    locked.homepage_bg_desktop.name = uploaded['homepage_bg_desktop'][1]
                elif clear_desktop:
                    locked.homepage_bg_desktop.name = None

                if 'homepage_bg_mobile' in uploaded:
                    locked.homepage_bg_mobile.name = uploaded['homepage_bg_mobile'][1]
                elif clear_mobile:
                    locked.homepage_bg_mobile.name = None

                if actor and getattr(actor, 'is_authenticated', False):
                    locked.updated_by = actor
                locked.save()
        except Exception:
            for u_field, u_name in uploaded.values():
                try:
                    u_field.storage.delete(u_name)
                except Exception:
                    pass
            raise

        clear_map = {
            'homepage_bg_desktop': clear_desktop,
            'homepage_bg_mobile': clear_mobile,
        }
        for field_name, (old_field, old_name) in old_names.items():
            new_saved_name = uploaded[field_name][1] if field_name in uploaded else None
            if old_name and (new_saved_name is not None or clear_map[field_name]) and old_name != new_saved_name:
                try:
                    old_field.storage.delete(old_name)
                except Exception:
                    pass

        return locked
