from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.text import slugify


class Event(models.Model):
    class RegistrationMode(models.TextChoices):
        TEAM = 'TEAM', 'Team'
        INDIVIDUAL = 'INDIVIDUAL', 'Individual'

    class CapacityUnit(models.TextChoices):
        BOOKINGS = 'BOOKINGS', 'Bookings / Teams'
        PARTICIPANTS = 'PARTICIPANTS', 'Participants / Seats'

    class FestivalDay(models.TextChoices):
        DAY_1 = 'DAY_1', 'Day 01 · Jan 22, 2027'
        DAY_2 = 'DAY_2', 'Day 02 · Jan 23, 2027'
        UNSCHEDULED = 'UNSCHEDULED', 'Schedule Pending Confirmation'

    class DiscMotif(models.TextChoices):
        CINEWARS = 'cinewars', 'Crimson Darkroom'
        NALAIYA = 'nalaiya', 'Ochre Spotlight'
        SCRIPT = 'script', 'Slate Blueprint'
        LENS = 'lens', 'Anamorphic Triptych'
        MAVEN = 'maven', 'Cobalt Archive'
        SPOOF = 'spoof', 'Vermilion Stage'

    class TitleFont(models.TextChoices):
        CONDENSED = 'condensed', 'Bebas Condensed'
        BODONI = 'bodoni', 'Bodoni Editorial'
        SYNE = 'syne', 'Syne Display'
        SERIF = 'serif', 'Instrument Serif'
        GROTESQUE = 'grotesque', 'Swiss Sans'
        STENCIL = 'stencil', 'Stage Stencil'

    slug = models.SlugField(max_length=120, unique=True)
    official_name = models.CharField(max_length=160)
    short_name = models.CharField(max_length=80, blank=True, default='')
    code = models.CharField(max_length=8, blank=True, default='EV')
    category = models.CharField(max_length=120, blank=True, default='Official Event')
    edition = models.CharField(max_length=80, blank=True, default='Jan 2027 · REC')
    format_label = models.CharField(max_length=160, blank=True, default='')
    tagline = models.CharField(max_length=240, blank=True, default='')
    description = models.TextField(blank=True, default='')

    # Authoritative Registration & Commercial Rules (set dynamically by Admin)
    registration_mode = models.CharField(
        max_length=16,
        choices=RegistrationMode.choices,
        default=RegistrationMode.TEAM,
    )
    fee_paise = models.PositiveIntegerField(default=0)
    currency = models.CharField(max_length=8, default='INR')
    capacity = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text='Maximum confirmed bookings or participants according to capacity_unit; leave blank if unlimited.',
    )
    capacity_unit = models.CharField(
        max_length=16,
        choices=CapacityUnit.choices,
        default=CapacityUnit.BOOKINGS,
        help_text='Whether capacity limits total bookings/teams (BOOKINGS) or total delegate seats (PARTICIPANTS).',
    )
    min_team_size = models.PositiveIntegerField(null=True, blank=True)
    max_team_size = models.PositiveIntegerField(null=True, blank=True)
    allow_cross_college = models.BooleanField(default=True)
    requires_submission_link = models.BooleanField(default=False)
    submission_link_label = models.CharField(max_length=200, blank=True, default='')
    submission_link_placeholder = models.CharField(max_length=200, blank=True, default='')

    registration_opens_at = models.DateTimeField(null=True, blank=True)
    registration_closes_at = models.DateTimeField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    is_registration_open = models.BooleanField(default=False)

    # Schedule & Venue
    day = models.CharField(
        max_length=16,
        choices=FestivalDay.choices,
        default=FestivalDay.UNSCHEDULED,
    )
    start_at = models.TimeField(null=True, blank=True)
    end_at = models.TimeField(null=True, blank=True)
    time_slot_label = models.CharField(max_length=120, blank=True, default='')
    venue = models.CharField(max_length=160, blank=True, default='')
    is_schedule_published = models.BooleanField(default=False)

    # Editorial Metadata & Rules
    coordinators = models.JSONField(default=list, blank=True)
    assigned_coordinators = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='coordinated_events',
    )
    content_sections = models.JSONField(default=list, blank=True)
    eligibility = models.TextField(blank=True, default='')
    rules = models.JSONField(default=list, blank=True)
    judging_criteria = models.JSONField(default=list, blank=True)
    pull_quotes = models.JSONField(default=list, blank=True)
    prize_pool = models.CharField(max_length=160, blank=True, default='')
    display_order = models.PositiveIntegerField(default=0)

    # Physical Blu-ray Disc Visuals (Uploaded Disc Image + Customizable Fallback Styling)
    disc_image = models.ImageField(upload_to='disc_images/', null=True, blank=True)
    disc_image_url = models.URLField(blank=True, default='')

    # Responsive Hero / Backdrop Visuals (Uploaded independently for Desktop & Mobile)
    hero_bg_desktop = models.ImageField(upload_to='event_backgrounds/', null=True, blank=True)
    hero_bg_mobile = models.ImageField(upload_to='event_backgrounds/', null=True, blank=True)
    disc_motif = models.CharField(
        max_length=24,
        choices=DiscMotif.choices,
        default=DiscMotif.CINEWARS,
    )
    disc_bg_primary = models.CharField(max_length=20, default='#160D0E')
    disc_bg_secondary = models.CharField(max_length=20, default='#C83B28')
    disc_accent = models.CharField(max_length=20, default='#E9C68D')
    disc_title_color = models.CharField(max_length=20, default='#F3F2EE')
    disc_rim_text_color = models.CharField(max_length=20, default='#E9C68D')
    disc_title_font = models.CharField(
        max_length=20,
        choices=TitleFont.choices,
        default=TitleFont.CONDENSED,
    )
    disc_title_top = models.CharField(max_length=100, blank=True, default='FILM FEST 2027 · REC')
    disc_title_main = models.CharField(max_length=80, blank=True, default='')
    disc_title_sub = models.CharField(max_length=80, blank=True, default='')
    rim_credits = models.CharField(max_length=240, blank=True, default='')
    rim_footer = models.CharField(max_length=160, blank=True, default='FILM CLUB REC · JAN 22–23, 2027')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'id']
        indexes = [
            models.Index(fields=['slug']),
            models.Index(fields=['is_published', 'display_order']),
            models.Index(fields=['day', 'is_schedule_published']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(capacity__isnull=True) | Q(capacity__gte=1),
                name='event_capacity_positive_or_null',
            ),
            models.CheckConstraint(
                condition=Q(min_team_size__isnull=True) | Q(min_team_size__gte=1),
                name='event_min_team_size_gte_1',
            ),
            models.CheckConstraint(
                condition=Q(max_team_size__isnull=True)
                | Q(min_team_size__isnull=True)
                | Q(max_team_size__gte=F('min_team_size')),
                name='event_max_team_gte_min',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.official_name) or 'event'
            candidate = base
            counter = 2
            while Event.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f'{base}-{counter}'
                counter += 1
            self.slug = candidate

        if not self.short_name:
            self.short_name = self.official_name[:80]
        if not self.disc_title_main:
            self.disc_title_main = self.official_name.upper()[:80]
        if not self.rim_credits:
            mode_label = 'INDIVIDUAL' if self.registration_mode == self.RegistrationMode.INDIVIDUAL else 'TEAM EVENT'
            fee_label = f'₹{self.fee_paise // 100}' if self.fee_paise else 'FREE'
            self.rim_credits = (
                f'FILM FEST 2027 · FILM CLUB REC · {self.official_name.upper()} · {mode_label} · {fee_label}'
            )[:240]
        super().save(*args, **kwargs)

    @property
    def fee_rupees(self) -> int:
        return self.fee_paise // 100

    def __str__(self) -> str:
        return f'{self.official_name} ({self.registration_mode})'


class FestivalSiteSettings(models.Model):
    """Singleton site-wide configuration for organizer-managed public homepage backdrops."""

    singleton_key = models.PositiveSmallIntegerField(default=1, unique=True, editable=False)
    homepage_bg_desktop = models.ImageField(upload_to='site_backgrounds/', null=True, blank=True)
    homepage_bg_mobile = models.ImageField(upload_to='site_backgrounds/', null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_site_settings',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Festival Site Settings'
        verbose_name_plural = 'Festival Site Settings'

    @classmethod
    def get_solo(cls) -> 'FestivalSiteSettings':
        obj, _ = cls.objects.get_or_create(singleton_key=1)
        return obj

    def __str__(self) -> str:
        return 'FILM FEST 2027 · Site Settings'
