import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Eye,
  Image as ImageIcon,
  LogOut,
  Monitor,
  Plus,
  Search,
  Smartphone,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import type {
  AuthUser,
  CapacityUnit,
  DiscMotif,
  EventContentSection,
  EventContentSectionType,
  EventCoordinatorSummary,
  FestivalDay,
  FestivalEvent,
  FestivalSiteSettings,
  JudgingCriterion,
  RegistrationMode,
  TitleFont,
} from '../../types/api';
import {
  createAdminEvent,
  deleteAdminEvent,
  fetchAdminCoordinators,
  fetchAdminEvents,
  fetchPublicEvents,
  logoutUser,
  updateAdminEvent,
} from '../../lib/api-client';
import { BluRayDisc } from '../../components/BluRayDisc';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { ResponsiveBackdropPicture } from '../../components/ResponsiveBackdropPicture';
import { RichTextContent } from '../../components/RichTextContent';
import { RichTextEditor } from '../../components/RichTextEditor';
import { stripRichTextTags } from '../../lib/richText';
import { AdminOperationsPanel } from './AdminOperationsPanel';
import { HomepageBackgroundPanel } from './HomepageBackgroundPanel';
import {
  type AdminRouteState,
  type AdminTab,
  getDefaultAdminTab,
  isAdminTabAllowed,
} from './adminNavigation';

interface AdminEventsViewProps {
  currentUser: AuthUser | null;
  routeState: AdminRouteState;
  onRouteChange: (patch: Partial<AdminRouteState>, pushHistory?: boolean) => void;
  onOpenScanner?: (eventSlug?: string) => void;
  onOpenProfile?: () => void;
  onAuthChange: (user: AuthUser | null) => void;
  onEventsMutated: () => Promise<void>;
  onSiteSettingsMutated?: (settings: FestivalSiteSettings) => void;
  onClose: () => void;
}

interface EventDraft {
  id: number | null;
  official_name: string;
  short_name: string;
  code: string;
  category: string;
  format_label: string;
  tagline: string;
  description: string;
  registration_mode: RegistrationMode;
  fee_rupees: string;
  capacity: string;
  capacity_unit: CapacityUnit;
  occupied_bookings: number;
  occupied_participants: number;
  pending_bookings_count: number;
  pending_participants_count: number;
  min_team_size: string;
  max_team_size: string;
  allow_cross_college: boolean;
  requires_submission_link: boolean;
  submission_link_label: string;
  is_published: boolean;
  is_registration_open: boolean;
  day: FestivalDay;
  start_at: string;
  end_at: string;
  time_slot_label: string;
  venue: string;
  is_schedule_published: boolean;
  coordinatorsText: string;
  assigned_coordinator_ids: number[];
  content_sections: EventContentSection[];
  eligibility: string;
  prize_pool: string;
  rules: string[];
  judging_criteria: JudgingCriterion[];
  display_order: string;
  disc_motif: DiscMotif;
  disc_bg_primary: string;
  disc_bg_secondary: string;
  disc_accent: string;
  disc_title_color: string;
  disc_rim_text_color: string;
  disc_title_font: TitleFont;
  disc_title_top: string;
  disc_title_main: string;
  disc_title_sub: string;
  rim_credits: string;
  disc_image_url: string;
  existing_disc_image_resolved: string | null;
  existing_hero_bg_desktop_resolved: string | null;
  existing_hero_bg_mobile_resolved: string | null;
}

const EMPTY_DRAFT: EventDraft = {
  id: null,
  official_name: '',
  short_name: '',
  code: 'EV',
  category: 'Competition',
  format_label: '',
  tagline: '',
  description: '',
  registration_mode: 'TEAM',
  fee_rupees: '200',
  capacity: '',
  capacity_unit: 'BOOKINGS',
  occupied_bookings: 0,
  occupied_participants: 0,
  pending_bookings_count: 0,
  pending_participants_count: 0,
  min_team_size: '',
  max_team_size: '',
  allow_cross_college: true,
  requires_submission_link: false,
  submission_link_label: '',
  is_published: true,
  is_registration_open: true,
  day: 'DAY_1',
  start_at: '',
  end_at: '',
  time_slot_label: '',
  venue: '',
  is_schedule_published: true,
  coordinatorsText: '',
  assigned_coordinator_ids: [],
  content_sections: [
    {
      id: 'sec-overview-1',
      type: 'overview',
      heading: 'Event Overview & Brief',
      body: '',
      items: [],
      criteria: [],
      cards: [],
    },
    {
      id: 'sec-rules-2',
      type: 'rules',
      heading: 'Rules & Regulations',
      body: '',
      items: [''],
      criteria: [],
      cards: [],
    },
  ],
  eligibility: '',
  prize_pool: '',
  rules: [''],
  judging_criteria: [{ label: 'Creativity & Execution', weight: '50%' }],
  display_order: '0',
  disc_motif: 'cinewars',
  disc_bg_primary: '#160D0E',
  disc_bg_secondary: '#C83B28',
  disc_accent: '#E9C68D',
  disc_title_color: '#F3F2EE',
  disc_rim_text_color: '#E9C68D',
  disc_title_font: 'condensed',
  disc_title_top: 'FILM FEST 2027 · REC',
  disc_title_main: '',
  disc_title_sub: '',
  rim_credits: '',
  disc_image_url: '',
  existing_disc_image_resolved: null,
  existing_hero_bg_desktop_resolved: null,
  existing_hero_bg_mobile_resolved: null,
};

const CONTENT_SECTION_TYPES: {
  type: EventContentSectionType;
  label: string;
  defaultHeading: string;
}[] = [
  { type: 'overview', label: 'Event Overview / Brief', defaultHeading: 'Event Overview & Brief' },
  { type: 'format', label: 'Event Format', defaultHeading: 'Event Format' },
  { type: 'rounds', label: 'Event Rounds / Stages', defaultHeading: 'Rounds & Stages' },
  { type: 'rules', label: 'Rules & Regulations', defaultHeading: 'Rules & Regulations' },
  { type: 'criteria', label: 'Judging Criteria / Scoring', defaultHeading: 'Judging Criteria' },
  { type: 'submission', label: 'Submission Requirements', defaultHeading: 'Submission Requirements' },
  { type: 'eligibility', label: 'Eligibility Requirements', defaultHeading: 'Eligibility Requirements' },
  { type: 'prizes', label: 'Prizes & Recognition', defaultHeading: 'Prizes & Recognition' },
  { type: 'additional', label: 'Additional Information', defaultHeading: 'Additional Information' },
];

function buildInitialSections(ev: FestivalEvent): EventContentSection[] {
  if (ev.content_sections && ev.content_sections.length > 0) {
    return ev.content_sections.map((s, idx) => ({
      id: s.id || `sec-${idx + 1}`,
      type: s.type,
      heading: s.heading || 'Section',
      body: s.body || '',
      items: Array.isArray(s.items) ? s.items : [],
      criteria: Array.isArray(s.criteria) ? s.criteria : [],
      cards: Array.isArray(s.cards)
        ? s.cards.map((c, cIdx) => ({
            id: c.id || `card-${idx + 1}-${cIdx + 1}`,
            title: c.title || '',
            value: c.value || '',
          }))
        : [],
    }));
  }
  const sections: EventContentSection[] = [];
  if (ev.description) {
    sections.push({
      id: 'sec-overview-legacy',
      type: 'overview',
      heading: 'Event Brief',
      body: ev.description,
      items: [],
      criteria: [],
      cards: [],
    });
  }
  if (ev.eligibility) {
    sections.push({
      id: 'sec-eligibility-legacy',
      type: 'eligibility',
      heading: 'Eligibility',
      body: ev.eligibility,
      items: [],
      criteria: [],
      cards: [],
    });
  }
  if (ev.rules && ev.rules.length > 0) {
    sections.push({
      id: 'sec-rules-legacy',
      type: 'rules',
      heading: 'Rules & Regulations',
      body: '',
      items: ev.rules,
      criteria: [],
      cards: [],
    });
  }
  if (ev.judging_criteria && ev.judging_criteria.length > 0) {
    sections.push({
      id: 'sec-criteria-legacy',
      type: 'criteria',
      heading: 'Judging Criteria',
      body: '',
      items: [],
      criteria: ev.judging_criteria,
      cards: [],
    });
  }
  if (ev.prize_pool) {
    sections.push({
      id: 'sec-prizes-legacy',
      type: 'prizes',
      heading: 'Prizes & Recognition',
      body: ev.prize_pool,
      items: [],
      criteria: [],
      cards: [],
    });
  }
  return sections;
}

function eventToDraft(ev: FestivalEvent): EventDraft {
  return {
    id: ev.id,
    official_name: ev.official_name,
    short_name: ev.short_name,
    code: ev.code,
    category: ev.category,
    format_label: ev.format_label,
    tagline: ev.tagline,
    description: ev.description ?? '',
    registration_mode: ev.registration_mode,
    fee_rupees: String(ev.fee_rupees),
    capacity: ev.capacity !== null ? String(ev.capacity) : '',
    capacity_unit: ev.capacity_unit || 'BOOKINGS',
    occupied_bookings: ev.occupied_bookings ?? 0,
    occupied_participants: ev.occupied_participants ?? 0,
    pending_bookings_count: ev.pending_bookings_count ?? 0,
    pending_participants_count: ev.pending_participants_count ?? 0,
    min_team_size: ev.min_team_size !== null ? String(ev.min_team_size) : '',
    max_team_size: ev.max_team_size !== null ? String(ev.max_team_size) : '',
    allow_cross_college: ev.allow_cross_college,
    requires_submission_link: ev.requires_submission_link,
    submission_link_label: ev.submission_link_label,
    is_published: ev.is_published,
    is_registration_open: ev.is_registration_open,
    day: ev.day,
    start_at: ev.start_at ? ev.start_at.slice(0, 5) : '',
    end_at: ev.end_at ? ev.end_at.slice(0, 5) : '',
    time_slot_label: ev.time_slot_label,
    venue: ev.venue,
    is_schedule_published: ev.is_schedule_published,
    coordinatorsText: (ev.coordinators || []).join(', '),
    assigned_coordinator_ids: ev.assigned_coordinator_ids || [],
    content_sections: buildInitialSections(ev),
    eligibility: ev.eligibility ?? '',
    prize_pool: ev.prize_pool,
    rules: ev.rules && ev.rules.length > 0 ? ev.rules : [''],
    judging_criteria:
      ev.judging_criteria && ev.judging_criteria.length > 0 ? ev.judging_criteria : [],
    display_order: String(ev.display_order),
    disc_motif: ev.disc_motif,
    disc_bg_primary: ev.disc_bg_primary,
    disc_bg_secondary: ev.disc_bg_secondary,
    disc_accent: ev.disc_accent,
    disc_title_color: ev.disc_title_color,
    disc_rim_text_color: ev.disc_rim_text_color,
    disc_title_font: ev.disc_title_font,
    disc_title_top: ev.disc_title_top,
    disc_title_main: ev.disc_title_main,
    disc_title_sub: ev.disc_title_sub,
    rim_credits: ev.rim_credits,
    disc_image_url: ev.disc_image_url || '',
    existing_disc_image_resolved: ev.disc_image_resolved,
    existing_hero_bg_desktop_resolved: ev.hero_bg_desktop_resolved ?? null,
    existing_hero_bg_mobile_resolved: ev.hero_bg_mobile_resolved ?? null,
  };
}

export const AdminEventsView: React.FC<AdminEventsViewProps> = ({
  currentUser,
  routeState,
  onRouteChange,
  onOpenScanner,
  onOpenProfile,
  onAuthChange,
  onEventsMutated,
  onSiteSettingsMutated,
  onClose,
}) => {
  const [adminEvents, setAdminEvents] = useState<FestivalEvent[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [draft, setDraft] = useState<EventDraft>(EMPTY_DRAFT);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewBlobUrl, setPreviewBlobUrl] = useState<string | null>(null);
  const [clearDiscImage, setClearDiscImage] = useState(false);
  const [heroDesktopFile, setHeroDesktopFile] = useState<File | null>(null);
  const [heroDesktopBlobUrl, setHeroDesktopBlobUrl] = useState<string | null>(null);
  const [clearHeroDesktop, setClearHeroDesktop] = useState(false);
  const [heroMobileFile, setHeroMobileFile] = useState<File | null>(null);
  const [heroMobileBlobUrl, setHeroMobileBlobUrl] = useState<string | null>(null);
  const [clearHeroMobile, setClearHeroMobile] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<FestivalEvent | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);
  const [availableCoordinators, setAvailableCoordinators] = useState<EventCoordinatorSummary[]>([]);
  const [coordSearch, setCoordSearch] = useState('');
  const [newSectionType, setNewSectionType] = useState<EventContentSectionType>('rounds');
  const [showDossierPreview, setShowDossierPreview] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const heroDesktopInputRef = useRef<HTMLInputElement>(null);
  const heroMobileInputRef = useRef<HTMLInputElement>(null);

  const isCoordinatorOnly = Boolean(
    currentUser &&
      currentUser.role === 'EVENT_COORDINATOR' &&
      !currentUser.is_superuser &&
      !currentUser.is_staff
  );
  const canAccessOutboxAndAudit = Boolean(
    currentUser && (currentUser.is_super_or_tech_admin || currentUser.is_finance_admin)
  );

  const activeTab: AdminTab = isAdminTabAllowed(routeState.adminTab, currentUser)
    ? routeState.adminTab
    : getDefaultAdminTab(currentUser);

  const setActiveTab = (nextTab: AdminTab) => {
    onRouteChange({ adminTab: nextTab, bookingId: '', returnTo: '' }, true);
  };

  const loadAdminList = async (preferredSlug?: string) => {
    setLoadingList(true);
    try {
      const list = await fetchAdminEvents();
      setAdminEvents(list);
      const targetSlug = preferredSlug ?? routeState.eventSlug;
      if (targetSlug) {
        const matched = list.find((ev) => ev.slug === targetSlug);
        if (matched) {
          setDraft(eventToDraft(matched));
          return;
        }
      }
      if (list.length > 0 && draft.id === null) {
        setDraft(eventToDraft(list[0]));
      }
    } catch (err) {
      setFeedback({ type: 'err', msg: err instanceof Error ? err.message : 'Failed to load events.' });
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    if (currentUser?.is_operations_staff) {
      if (currentUser.is_event_admin) {
        void loadAdminList(routeState.eventSlug);
        if (currentUser.is_super_or_tech_admin) {
          fetchAdminCoordinators()
            .then((list) => setAvailableCoordinators(list))
            .catch(() => setAvailableCoordinators([]));
        } else {
          setAvailableCoordinators([]);
        }
      } else {
        fetchPublicEvents()
          .then((list) => setAdminEvents(list))
          .catch(() => setAdminEvents([]));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    currentUser?.id,
    currentUser?.is_operations_staff,
    currentUser?.is_event_admin,
    currentUser?.is_super_or_tech_admin,
  ]);

  useEffect(() => {
    if (activeTab !== 'events' || !routeState.eventSlug || adminEvents.length === 0) return;
    const matched = adminEvents.find((ev) => ev.slug === routeState.eventSlug);
    if (matched && matched.id !== draft.id) {
      setDraft(eventToDraft(matched));
    }
  }, [activeTab, routeState.eventSlug, adminEvents, draft.id]);

  useEffect(() => {
    return () => {
      if (previewBlobUrl) URL.revokeObjectURL(previewBlobUrl);
    };
  }, [previewBlobUrl]);

  useEffect(() => {
    return () => {
      if (heroDesktopBlobUrl) URL.revokeObjectURL(heroDesktopBlobUrl);
    };
  }, [heroDesktopBlobUrl]);

  useEffect(() => {
    return () => {
      if (heroMobileBlobUrl) URL.revokeObjectURL(heroMobileBlobUrl);
    };
  }, [heroMobileBlobUrl]);

  const handleLogout = async () => {
    await logoutUser();
    onAuthChange(null);
    setAdminEvents([]);
    onClose();
  };

  const handleSelectFile = (file: File | null) => {
    if (previewBlobUrl) URL.revokeObjectURL(previewBlobUrl);
    if (!file) {
      setSelectedFile(null);
      setPreviewBlobUrl(null);
      return;
    }
    const err = validateDiscImage(file);
    if (err) {
      setFeedback({ type: 'err', msg: err });
      return;
    }
    setSelectedFile(file);
    setPreviewBlobUrl(URL.createObjectURL(file));
    setClearDiscImage(false);
  };

  const validateDiscImage = (file: File): string | null => {
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      return 'Unsupported disc image format. Please choose PNG, JPEG, or WebP.';
    }
    if (file.size > 10 * 1024 * 1024) {
      return 'Disc image exceeds the 10 MB limit.';
    }
    return null;
  };

  const validateHeroImage = (file: File): string | null => {
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
      return 'Unsupported hero image format. Please choose PNG, JPEG, or WebP.';
    }
    if (file.size > 10 * 1024 * 1024) {
      return 'Hero background image exceeds the 10 MB limit.';
    }
    return null;
  };

  const handleSelectHeroDesktop = (file: File | null) => {
    if (heroDesktopBlobUrl) URL.revokeObjectURL(heroDesktopBlobUrl);
    if (!file) {
      setHeroDesktopFile(null);
      setHeroDesktopBlobUrl(null);
      return;
    }
    const err = validateHeroImage(file);
    if (err) {
      setFeedback({ type: 'err', msg: err });
      return;
    }
    setHeroDesktopFile(file);
    setHeroDesktopBlobUrl(URL.createObjectURL(file));
    setClearHeroDesktop(false);
  };

  const handleSelectHeroMobile = (file: File | null) => {
    if (heroMobileBlobUrl) URL.revokeObjectURL(heroMobileBlobUrl);
    if (!file) {
      setHeroMobileFile(null);
      setHeroMobileBlobUrl(null);
      return;
    }
    const err = validateHeroImage(file);
    if (err) {
      setFeedback({ type: 'err', msg: err });
      return;
    }
    setHeroMobileFile(file);
    setHeroMobileBlobUrl(URL.createObjectURL(file));
    setClearHeroMobile(false);
  };

  const startNewEvent = () => {
    handleSelectFile(null);
    handleSelectHeroDesktop(null);
    handleSelectHeroMobile(null);
    setClearDiscImage(false);
    setClearHeroDesktop(false);
    setClearHeroMobile(false);
    setFeedback(null);
    setDraft({
      ...EMPTY_DRAFT,
      display_order: String(adminEvents.length + 1),
    });
  };

  const selectExisting = (ev: FestivalEvent) => {
    handleSelectFile(null);
    handleSelectHeroDesktop(null);
    handleSelectHeroMobile(null);
    setClearDiscImage(false);
    setClearHeroDesktop(false);
    setClearHeroMobile(false);
    setFeedback(null);
    setDraft(eventToDraft(ev));
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedCap = draft.capacity.trim() ? Number(draft.capacity) : null;
    const activeUnitOccupied =
      draft.capacity_unit === 'PARTICIPANTS'
        ? draft.occupied_participants
        : draft.occupied_bookings;
    if (draft.id !== null && parsedCap !== null && parsedCap < activeUnitOccupied) {
      setFeedback({
        type: 'err',
        msg: `Cannot set capacity to ${parsedCap}: ${activeUnitOccupied} ${
          draft.capacity_unit === 'PARTICIPANTS' ? 'participants' : 'bookings'
        } already hold active or confirmed slots.`,
      });
      return;
    }

    setSaving(true);
    setFeedback(null);

    try {
      const fd = new FormData();
      fd.append('official_name', draft.official_name.trim());
      fd.append('short_name', (draft.short_name || draft.official_name).trim());
      fd.append('code', (draft.code || 'EV').trim().toUpperCase().slice(0, 8));
      fd.append('category', draft.category.trim());
      fd.append('format_label', draft.format_label.trim());
      fd.append('tagline', draft.tagline.trim());
      fd.append('description', draft.description.trim());
      fd.append('registration_mode', draft.registration_mode);
      fd.append('fee_rupees', String(Math.max(0, Number(draft.fee_rupees || 0))));
      if (draft.capacity.trim()) fd.append('capacity', draft.capacity.trim());
      else fd.append('capacity', '');
      fd.append('capacity_unit', draft.capacity_unit);
      if (draft.registration_mode === 'TEAM') {
        fd.append('min_team_size', draft.min_team_size.trim());
        fd.append('max_team_size', draft.max_team_size.trim());
      }
      fd.append('allow_cross_college', String(draft.allow_cross_college));
      fd.append('requires_submission_link', String(draft.requires_submission_link));
      fd.append('submission_link_label', draft.submission_link_label.trim());
      fd.append('is_published', String(draft.is_published));
      fd.append('is_registration_open', String(draft.is_registration_open));
      fd.append('day', draft.day);
      if (draft.start_at) fd.append('start_at', draft.start_at);
      if (draft.end_at) fd.append('end_at', draft.end_at);
      fd.append('time_slot_label', draft.time_slot_label.trim());
      fd.append('venue', draft.venue.trim());
      fd.append('is_schedule_published', String(draft.is_schedule_published));

      const selectedCoords = availableCoordinators.filter((c) =>
        draft.assigned_coordinator_ids.includes(c.id)
      );
      const coordNames =
        selectedCoords.length > 0
          ? selectedCoords.map((c) => c.full_name || c.email)
          : draft.coordinatorsText
              .split(',')
              .map((c) => c.trim())
              .filter(Boolean);

      const missingCardTitle = draft.content_sections.some((s) =>
        (s.cards ?? []).some(
          (c) =>
            stripRichTextTags(c.title).trim().length === 0 &&
            stripRichTextTags(c.value).trim().length > 0
        )
      );
      if (missingCardTitle) {
        setSaving(false);
        setFeedback({
          type: 'err',
          msg: 'Each highlight card with a value must also have a card title.',
        });
        return;
      }

      const cleanedSections = draft.content_sections
        .filter((s) => stripRichTextTags(s.heading).trim().length > 0)
        .map((s, idx) => ({
          id: s.id || `sec-${idx + 1}`,
          type: s.type,
          heading: s.heading.trim(),
          body: s.body.trim(),
          items: s.items
            .map((item) => item.trim())
            .filter((item) => stripRichTextTags(item).trim().length > 0),
          criteria: s.criteria
            .filter((c) => stripRichTextTags(c.label).trim().length > 0)
            .map((c) => ({ label: c.label.trim(), weight: c.weight.trim() })),
          cards: (s.cards ?? [])
            .filter((c) => stripRichTextTags(c.title).trim().length > 0)
            .map((c, cIdx) => ({
              id: c.id || `card-${idx + 1}-${cIdx + 1}`,
              title: c.title.trim(),
              value: (c.value || '').trim(),
            })),
        }));

      const overviewSec = cleanedSections.find((s) => s.type === 'overview');
      const rulesSec = cleanedSections.find((s) => s.type === 'rules');
      const eligibilitySec = cleanedSections.find((s) => s.type === 'eligibility');
      const criteriaSec = cleanedSections.find((s) => s.type === 'criteria');
      const prizesSec = cleanedSections.find((s) => s.type === 'prizes');

      fd.set('description', (overviewSec?.body || draft.description).trim());
      fd.append('coordinators', JSON.stringify(coordNames));
      if (currentUser?.is_super_or_tech_admin) {
        fd.append('assigned_coordinator_ids', JSON.stringify(draft.assigned_coordinator_ids));
      }
      fd.append('content_sections', JSON.stringify(cleanedSections));
      fd.append('eligibility', (eligibilitySec?.body || draft.eligibility).trim());
      fd.append('prize_pool', (prizesSec?.body || draft.prize_pool).trim());
      fd.append(
        'rules',
        JSON.stringify(
          rulesSec && rulesSec.items.length > 0
            ? rulesSec.items
            : draft.rules.map((r) => r.trim()).filter((r) => stripRichTextTags(r).trim().length > 0)
        )
      );
      fd.append(
        'judging_criteria',
        JSON.stringify(
          criteriaSec && criteriaSec.criteria.length > 0
            ? criteriaSec.criteria
            : draft.judging_criteria.filter((c) => stripRichTextTags(c.label).trim().length > 0)
        )
      );
      fd.append('display_order', String(Math.max(0, Number(draft.display_order || 0))));

      fd.append('disc_motif', draft.disc_motif);
      fd.append('disc_bg_primary', draft.disc_bg_primary);
      fd.append('disc_bg_secondary', draft.disc_bg_secondary);
      fd.append('disc_accent', draft.disc_accent);
      fd.append('disc_title_color', draft.disc_title_color);
      fd.append('disc_rim_text_color', draft.disc_rim_text_color);
      fd.append('disc_title_font', draft.disc_title_font);
      fd.append('disc_title_top', draft.disc_title_top.trim());
      fd.append('disc_title_main', (draft.disc_title_main || draft.official_name.toUpperCase()).trim());
      fd.append('disc_title_sub', draft.disc_title_sub.trim());
      fd.append('rim_credits', draft.rim_credits.trim());
      fd.append('disc_image_url', draft.disc_image_url.trim());

      if (selectedFile) {
        fd.append('disc_image', selectedFile);
      } else if (clearDiscImage) {
        fd.append('clear_disc_image', 'true');
      }

      if (heroDesktopFile) {
        fd.append('hero_bg_desktop', heroDesktopFile);
      } else if (clearHeroDesktop) {
        fd.append('clear_hero_bg_desktop', 'true');
      }

      if (heroMobileFile) {
        fd.append('hero_bg_mobile', heroMobileFile);
      } else if (clearHeroMobile) {
        fd.append('clear_hero_bg_mobile', 'true');
      }

      const saved = draft.id
        ? await updateAdminEvent(draft.id, fd)
        : await createAdminEvent(fd);

      handleSelectFile(null);
      handleSelectHeroDesktop(null);
      handleSelectHeroMobile(null);
      setClearDiscImage(false);
      setClearHeroDesktop(false);
      setClearHeroMobile(false);
      await loadAdminList();
      await onEventsMutated();
      setDraft(eventToDraft(saved));
      setFeedback({
        type: 'ok',
        msg: `Saved "${saved.official_name}" to PostgreSQL.`,
      });
    } catch (err) {
      setFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Could not save event.',
      });
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteRequest = (ev: FestivalEvent) => {
    setDeleteError('');
    setDeleteTarget(ev);
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setDeleteError('');
    setDeleting(true);
    try {
      await deleteAdminEvent(deleteTarget.id);
      const deletedId = deleteTarget.id;
      const deletedName = deleteTarget.official_name;
      setDeleteTarget(null);
      await loadAdminList();
      await onEventsMutated();
      if (draft.id === deletedId) startNewEvent();
      setFeedback({ type: 'ok', msg: `Deleted "${deletedName}".` });
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : 'Delete failed.');
    } finally {
      setDeleting(false);
    }
  };

  // Live preview FestivalEvent object for BluRayDisc
  const previewEvent: FestivalEvent = {
    id: draft.id ?? 0,
    slug: 'preview',
    official_name: draft.official_name || 'NEW EVENT',
    short_name: draft.short_name || draft.official_name || 'NEW EVENT',
    code: draft.code || 'EV',
    category: draft.category || 'Official Event',
    edition: 'Jan 2027 · REC',
    format_label: draft.format_label,
    tagline: draft.tagline,
    description: draft.description,
    registration_mode: draft.registration_mode,
    fee_paise: Math.max(0, Number(draft.fee_rupees || 0)) * 100,
    fee_rupees: Math.max(0, Number(draft.fee_rupees || 0)),
    currency: 'INR',
    capacity: draft.capacity ? Number(draft.capacity) : null,
    capacity_unit: draft.capacity_unit,
    min_team_size: draft.min_team_size ? Number(draft.min_team_size) : null,
    max_team_size: draft.max_team_size ? Number(draft.max_team_size) : null,
    team_label:
      draft.registration_mode === 'INDIVIDUAL' ? 'Individual Entry' : 'Team Entry',
    allow_cross_college: draft.allow_cross_college,
    requires_submission_link: draft.requires_submission_link,
    submission_link_label: draft.submission_link_label,
    submission_link_placeholder: '',
    registration_opens_at: null,
    registration_closes_at: null,
    is_published: draft.is_published,
    is_registration_open: draft.is_registration_open,
    day: draft.day,
    day_label: draft.day,
    start_at: draft.start_at || null,
    end_at: draft.end_at || null,
    time_slot_label: draft.time_slot_label,
    venue: draft.venue,
    is_schedule_published: draft.is_schedule_published,
    schedule_display: '',
    coordinators: draft.assigned_coordinator_ids.length
      ? availableCoordinators
          .filter((c) => draft.assigned_coordinator_ids.includes(c.id))
          .map((c) => c.full_name || c.email)
      : [],
    content_sections: draft.content_sections,
    eligibility: draft.eligibility,
    rules: draft.rules,
    judging_criteria: draft.judging_criteria,
    pull_quotes: [],
    prize_pool: draft.prize_pool,
    display_order: Number(draft.display_order || 0),
    disc_image_resolved: clearDiscImage
      ? null
      : previewBlobUrl || draft.disc_image_url || draft.existing_disc_image_resolved,
    hero_bg_desktop_resolved: clearHeroDesktop
      ? null
      : heroDesktopBlobUrl || draft.existing_hero_bg_desktop_resolved,
    hero_bg_mobile_resolved: clearHeroMobile
      ? null
      : heroMobileBlobUrl || draft.existing_hero_bg_mobile_resolved,
    disc_motif: draft.disc_motif,
    disc_bg_primary: draft.disc_bg_primary,
    disc_bg_secondary: draft.disc_bg_secondary,
    disc_accent: draft.disc_accent,
    disc_title_color: draft.disc_title_color,
    disc_rim_text_color: draft.disc_rim_text_color,
    disc_title_font: draft.disc_title_font,
    disc_title_top: draft.disc_title_top,
    disc_title_main: draft.disc_title_main || (draft.official_name || 'NEW EVENT').toUpperCase(),
    disc_title_sub: draft.disc_title_sub,
    rim_credits: draft.rim_credits,
    rim_footer: 'FILM CLUB REC · JAN 22–23, 2027',
  };

  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-[#F3F2EE] text-[#111111] swiss-scroll pt-10 md:pt-16 pb-24 px-4 sm:px-8">
      <div className="mx-auto max-w-7xl">
        {/* Top Bar */}
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#111111] pb-4">
          <div>
            <p className="font-eyebrow text-[#891A20]">
              {isCoordinatorOnly
                ? 'FILM FEST 2027 · COORDINATOR WORKSPACE'
                : 'FILM FEST 2027 · ORGANIZER CONTROL'}
            </p>
            <h2 className="font-serif-display text-[34px] sm:text-[42px] uppercase leading-none">
              {isCoordinatorOnly ? 'COORDINATOR EVENT WORKSPACE' : 'ADMIN EVENT STUDIO'}
            </h2>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {currentUser?.is_operations_staff && (
              <>
                {onOpenProfile && (
                  <button
                    type="button"
                    onClick={onOpenProfile}
                    className="inline-flex items-center gap-1.5 border border-[#111111]/30 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer"
                    title="Open Profile"
                  >
                    <span>{currentUser.full_name || currentUser.email}</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={handleLogout}
                  className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  <span>{onOpenProfile ? 'Sign Out' : `Sign Out (${currentUser.email})`}</span>
                </button>
              </>
            )}
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] transition-colors cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
              <span>Back to Stage</span>
            </button>
          </div>
        </div>

        {currentUser?.is_operations_staff && (
          <div className="mt-4 flex flex-wrap items-center gap-2 border-b border-[#111111]/25 pb-3">
            <button
              type="button"
              onClick={() => setActiveTab('overview')}
              className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                activeTab === 'overview'
                  ? 'bg-[#111111] text-[#F3F2EE]'
                  : 'border border-[#111111]/30 hover:border-[#111111]'
              }`}
            >
              Overview
            </button>
            {currentUser.is_event_admin && (
              <button
                type="button"
                onClick={() => setActiveTab('events')}
                className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                  activeTab === 'events'
                    ? 'bg-[#111111] text-[#F3F2EE]'
                    : 'border border-[#111111]/30 hover:border-[#111111]'
                }`}
              >
                Event Studio
              </button>
            )}
            <button
              type="button"
              onClick={() => setActiveTab('bookings')}
              className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                activeTab === 'bookings'
                  ? 'bg-[#111111] text-[#F3F2EE]'
                  : 'border border-[#111111]/30 hover:border-[#111111]'
              }`}
            >
              Bookings & CSV
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('finance')}
              className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                activeTab === 'finance'
                  ? 'bg-[#111111] text-[#F3F2EE]'
                  : 'border border-[#111111]/30 hover:border-[#111111]'
              }`}
            >
              {isCoordinatorOnly ? 'Assigned Finance' : 'Finance & Reconcile'}
            </button>
            {canAccessOutboxAndAudit && (
              <button
                type="button"
                onClick={() => setActiveTab('outbox')}
                className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                  activeTab === 'outbox'
                    ? 'bg-[#111111] text-[#F3F2EE]'
                    : 'border border-[#111111]/30 hover:border-[#111111]'
                }`}
              >
                Outbox & Audit
              </button>
            )}
            {currentUser.is_super_or_tech_admin && (
              <button
                type="button"
                onClick={() => setActiveTab('roles')}
                className={`px-3.5 py-1.5 text-[12px] font-medium cursor-pointer ${
                  activeTab === 'roles'
                    ? 'bg-[#891A20] text-[#F3F2EE]'
                    : 'border border-[#111111]/30 hover:border-[#111111]'
                }`}
              >
                Roles & Access
              </button>
            )}
          </div>
        )}

        {/* Role Gate */}
        {!currentUser?.is_operations_staff ? (
          <div className="mx-auto mt-14 max-w-md border border-[#111111] bg-white/70 p-6 sm:p-8 text-center space-y-4">
            <p className="font-eyebrow text-[#891A20]">ACCESS RESTRICTED</p>
            <h3 className="font-serif-display text-[28px] uppercase leading-none">
              ORGANIZER PERMISSIONS REQUIRED
            </h3>
            <p className="text-[13px] text-[#111111]/75">
              Use the common Sign In option from the main stage with an authorized organizer,
              finance, or technical administrator account.
            </p>
            <button
              type="button"
              onClick={onClose}
              className="bg-[#111111] px-5 py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
            >
              Return to Stage
            </button>
          </div>
        ) : activeTab !== 'events' ? (
          <AdminOperationsPanel
            tab={activeTab}
            currentUser={currentUser}
            events={adminEvents}
            routeState={routeState}
            onNavigate={onRouteChange}
            onOpenScanner={onOpenScanner}
          />
        ) : (
          <>
            {currentUser?.is_super_or_tech_admin && (
              <HomepageBackgroundPanel onUpdated={onSiteSettingsMutated} />
            )}
            <div className="mt-8 grid grid-cols-1 lg:grid-cols-12 gap-8">
            {/* Left Sidebar: Dynamic Database Events */}
            <div className="lg:col-span-4 space-y-4">
              <div className="flex items-center justify-between">
                <span className="font-eyebrow text-[#111111]/70">
                  {isCoordinatorOnly
                    ? `ASSIGNED EVENTS (${adminEvents.length})`
                    : `DATABASE EVENTS (${adminEvents.length})`}
                </span>
                {currentUser?.is_super_or_tech_admin && (
                  <button
                    type="button"
                    onClick={startNewEvent}
                    className="inline-flex items-center gap-1 bg-[#111111] px-2.5 py-1.5 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>New Event</span>
                  </button>
                )}
              </div>

              <div className="border border-[#111111]/40 divide-y divide-[#111111]/20 bg-white/50 max-h-[640px] overflow-y-auto swiss-scroll">
                {loadingList ? (
                  <p className="p-4 text-[12.5px] text-[#111111]/60">Loading PostgreSQL records...</p>
                ) : adminEvents.length === 0 ? (
                  <p className="p-4 text-[12.5px] text-[#111111]/65">
                    {isCoordinatorOnly
                      ? 'No events assigned yet.'
                      : 'No events created yet. Use the form to create your first festival Blu-ray disc.'}
                  </p>
                ) : (
                  adminEvents.map((ev) => {
                    const selected = draft.id === ev.id;
                    return (
                      <div
                        key={ev.id}
                        className={`flex items-center justify-between gap-2 p-3 transition-colors ${
                          selected ? 'bg-[#111111] text-[#F3F2EE]' : 'hover:bg-[#111111]/5'
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            selectExisting(ev);
                            onRouteChange({ eventSlug: ev.slug }, false);
                          }}
                          className="flex-1 text-left cursor-pointer min-w-0"
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[10px] opacity-65">#{ev.display_order}</span>
                            <span className="font-medium text-[13px] truncate">
                              {ev.official_name}
                            </span>
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-[10px] opacity-75">
                            <span>{ev.registration_mode}</span>
                            <span>· ₹{ev.fee_rupees}</span>
                            <span>
                              ·{' '}
                              {ev.capacity
                                ? `${ev.capacity} ${ev.capacity_unit === 'PARTICIPANTS' ? 'seats' : 'teams'}`
                                : 'No cap'}
                            </span>
                            <span>· {ev.is_published ? 'PUBLISHED' : 'DRAFT'}</span>
                          </div>
                        </button>
                        {currentUser?.is_event_admin && (() => {
                          const hasOccupiedBookings =
                            (ev.occupied_bookings ?? 0) > 0 || (ev.occupied_participants ?? 0) > 0;
                          if (isCoordinatorOnly && hasOccupiedBookings) {
                            return null;
                          }
                          return (
                            <button
                              type="button"
                              onClick={() => handleDeleteRequest(ev)}
                              title="Delete event"
                              className={`p-1.5 cursor-pointer ${
                                selected ? 'text-[#F3F2EE]/75 hover:text-white' : 'text-[#111111]/45 hover:text-[#891A20]'
                              }`}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          );
                        })()}
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            {isCoordinatorOnly && (adminEvents.length === 0 || draft.id === null) ? (
              <div className="lg:col-span-8 border border-[#111111] bg-white/60 p-8 text-center space-y-3 flex flex-col items-center justify-center min-h-[280px]">
                <p className="font-eyebrow text-[#891A20]">COORDINATOR EVENT WORKSPACE</p>
                <h3 className="font-serif-display text-[28px] uppercase leading-none">
                  NO EVENTS ASSIGNED YET
                </h3>
                <p className="text-[13px] text-[#111111]/75 max-w-md">
                  An administrator has not assigned any events to your coordinator account yet. Once assigned, your events will appear here for full editing, publishing, bookings, and scanner management.
                </p>
              </div>
            ) : (
            <form onSubmit={handleSave} className="lg:col-span-8 space-y-8 border border-[#111111] bg-white/60 p-5 sm:p-7">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#111111]/30 pb-4">
                <div>
                  <p className="font-eyebrow text-[#891A20]">
                    {draft.id ? `EDITING EVENT #${draft.id}` : 'CREATE NEW DYNAMIC EVENT'}
                  </p>
                  <h3 className="font-serif-display text-[28px] uppercase">
                    {draft.official_name || 'Untitled Event'}
                  </h3>
                  {draft.id !== null && (() => {
                    const selectedEv = adminEvents.find((e) => e.id === draft.id);
                    if (!selectedEv) return null;
                    return (
                      <div className="mt-2 flex flex-wrap gap-2 font-mono text-[10px] uppercase">
                        <button
                          type="button"
                          onClick={() =>
                            onRouteChange(
                              {
                                adminTab: 'bookings',
                                eventSlug: selectedEv.slug,
                                status: '',
                                q: '',
                                page: 1,
                                bookingId: '',
                                returnTo: 'events',
                              },
                              true
                            )
                          }
                          className="border border-[#111111]/40 bg-[#F3F2EE] px-2.5 py-1 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                        >
                          View Event Bookings →
                        </button>
                        {currentUser?.is_checkin_staff && onOpenScanner && (
                          <button
                            type="button"
                            onClick={() => onOpenScanner(selectedEv.slug)}
                            className="border border-[#111111]/40 bg-[#F3F2EE] px-2.5 py-1 hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                          >
                            Open in Scanner →
                          </button>
                        )}
                      </div>
                    );
                  })()}
                </div>
                {feedback && (
                  <span
                    className={`inline-flex items-center gap-1.5 px-3 py-1 text-[11.5px] font-medium ${
                      feedback.type === 'ok'
                        ? 'bg-[#111111] text-[#F3F2EE]'
                        : 'bg-[#891A20] text-[#F3F2EE]'
                    }`}
                  >
                    {feedback.type === 'ok' && <CheckCircle2 className="h-3.5 w-3.5" />}
                    {feedback.msg}
                  </span>
                )}
              </div>

              {/* LIVE BLU-RAY DISC PREVIEW & IMAGE UPLOADER */}
              <div className="grid grid-cols-1 md:grid-cols-12 gap-6 items-center border border-[#111111]/25 bg-[#F3F2EE] p-4">
                <div className="md:col-span-5 flex justify-center py-2" style={{ perspective: '900px' }}>
                  <div style={{ transform: 'rotateX(16deg) rotateY(-18deg) rotateZ(-8deg)' }}>
                    <BluRayDisc
                      event={previewEvent}
                      isActive={true}
                      isFlipped={false}
                      isHovered={false}
                      previewImageUrl={previewBlobUrl}
                      sizePx={220}
                    />
                  </div>
                </div>

                <div className="md:col-span-7 space-y-3">
                  <p className="font-eyebrow text-[#111111] flex items-center gap-1.5">
                    <ImageIcon className="h-3.5 w-3.5 text-[#891A20]" />
                    <span>BLU-RAY DISC IMAGE & ARTWORK</span>
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      className="hidden"
                      onChange={(e) => handleSelectFile(e.target.files?.[0] || null)}
                    />
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="inline-flex items-center gap-1.5 bg-[#111111] px-3 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                    >
                      <Upload className="h-3.5 w-3.5" />
                      <span>{selectedFile ? selectedFile.name : 'Upload Disc Image'}</span>
                    </button>
                    {(selectedFile || previewEvent.disc_image_resolved) && (
                      <button
                        type="button"
                        onClick={() => {
                          handleSelectFile(null);
                          setClearDiscImage(true);
                          setDraft({ ...draft, disc_image_url: '' });
                        }}
                        className="border border-[#111111]/40 px-2.5 py-1.5 text-[11px] hover:border-[#111111] cursor-pointer"
                      >
                        Clear Image
                      </button>
                    )}
                  </div>

                  <div className="grid grid-cols-2 gap-2.5">
                    <div>
                      <label className="block font-eyebrow text-[#111111]/65 mb-1">FALLBACK MOTIF</label>
                      <select
                        value={draft.disc_motif}
                        onChange={(e) => setDraft({ ...draft, disc_motif: e.target.value as DiscMotif })}
                        className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                      >
                        <option value="cinewars">Crimson Darkroom</option>
                        <option value="nalaiya">Ochre Spotlight</option>
                        <option value="script">Slate Blueprint</option>
                        <option value="lens">Anamorphic Triptych</option>
                        <option value="maven">Cobalt Archive</option>
                        <option value="spoof">Vermilion Stage</option>
                      </select>
                    </div>
                    <div>
                      <label className="block font-eyebrow text-[#111111]/65 mb-1">TITLE FONT</label>
                      <select
                        value={draft.disc_title_font}
                        onChange={(e) => setDraft({ ...draft, disc_title_font: e.target.value as TitleFont })}
                        className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                      >
                        <option value="condensed">Bebas Condensed</option>
                        <option value="bodoni">Bodoni Editorial</option>
                        <option value="syne">Syne Display</option>
                        <option value="serif">Instrument Serif</option>
                        <option value="grotesque">Swiss Sans</option>
                        <option value="stencil">Stage Stencil</option>
                      </select>
                    </div>
                    <div>
                      <label className="block font-eyebrow text-[#111111]/65 mb-1">DISC MAIN TITLE</label>
                      <input
                        type="text"
                        value={draft.disc_title_main}
                        onChange={(e) => setDraft({ ...draft, disc_title_main: e.target.value })}
                        placeholder="Auto from Official Name"
                        className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                      />
                    </div>
                    <div>
                      <label className="block font-eyebrow text-[#111111]/65 mb-1">DISC SUBTITLE</label>
                      <input
                        type="text"
                        value={draft.disc_title_sub}
                        onChange={(e) => setDraft({ ...draft, disc_title_sub: e.target.value })}
                        placeholder="Optional 2nd line"
                        className="w-full border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                      />
                    </div>
                  </div>
                </div>
              </div>

              {/* EVENT PAGE HERO BACKGROUNDS (DESKTOP & MOBILE) */}
              <div className="border border-[#111111]/25 bg-[#F3F2EE] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-eyebrow text-[#111111] flex items-center gap-1.5">
                      <ImageIcon className="h-3.5 w-3.5 text-[#891A20]" />
                      <span>EVENT HERO BACKGROUNDS (DESKTOP &amp; MOBILE)</span>
                    </p>
                    <p className="mt-0.5 text-[11.5px] text-[#111111]/70">
                      Optional photography rendered inside this event&apos;s torn-paper hero banner. Leave empty to keep the disc-palette radial gradient.
                    </p>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  {/* Event Hero Desktop */}
                  <div className="border border-[#111111]/20 bg-white/75 p-3 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-eyebrow text-[#111111] flex items-center gap-1.5">
                        <Monitor className="h-3.5 w-3.5 text-[#891A20]" />
                        <span>DESKTOP HERO</span>
                      </span>
                      {heroDesktopFile && (
                        <span className="font-mono text-[10px] text-[#891A20]">Pending upload</span>
                      )}
                    </div>

                    <div className="aspect-[16/9] w-full overflow-hidden border border-[#111111]/20 bg-[#EAE8E1] flex items-center justify-center">
                      {previewEvent.hero_bg_desktop_resolved ? (
                        <img
                          src={previewEvent.hero_bg_desktop_resolved}
                          alt="Event desktop hero preview"
                          className="h-full w-full object-cover object-center"
                        />
                      ) : (
                        <span className="px-3 text-center font-mono text-[10.5px] text-[#111111]/55">
                          {clearHeroDesktop
                            ? 'Desktop hero clears on save'
                            : 'No desktop hero image'}
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        ref={heroDesktopInputRef}
                        type="file"
                        accept="image/png,image/jpeg,image/webp"
                        className="hidden"
                        onChange={(e) => {
                          handleSelectHeroDesktop(e.target.files?.[0] || null);
                          e.target.value = '';
                        }}
                      />
                      <button
                        type="button"
                        onClick={() => heroDesktopInputRef.current?.click()}
                        className="inline-flex items-center gap-1.5 bg-[#111111] px-2.5 py-1.5 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                      >
                        <Upload className="h-3 w-3" />
                        <span>
                          {heroDesktopFile
                            ? heroDesktopFile.name
                            : draft.existing_hero_bg_desktop_resolved
                              ? 'Replace Desktop'
                              : 'Upload Desktop'}
                        </span>
                      </button>
                      {(heroDesktopFile || previewEvent.hero_bg_desktop_resolved) && !clearHeroDesktop && (
                        <button
                          type="button"
                          onClick={() => {
                            handleSelectHeroDesktop(null);
                            setClearHeroDesktop(true);
                          }}
                          className="inline-flex items-center gap-1 border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[11px] hover:border-[#891A20] hover:text-[#891A20] cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" />
                          <span>Remove</span>
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Event Hero Mobile */}
                  <div className="border border-[#111111]/20 bg-white/75 p-3 space-y-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-eyebrow text-[#111111] flex items-center gap-1.5">
                        <Smartphone className="h-3.5 w-3.5 text-[#891A20]" />
                        <span>MOBILE HERO (PORTRAIT &amp; LANDSCAPE)</span>
                      </span>
                      {heroMobileFile && (
                        <span className="font-mono text-[10px] text-[#891A20]">Pending upload</span>
                      )}
                    </div>

                    <div className="flex items-center gap-3">
                      <div className="h-28 w-20 shrink-0 overflow-hidden border border-[#111111]/20 bg-[#EAE8E1] flex items-center justify-center">
                        {previewEvent.hero_bg_mobile_resolved ? (
                          <img
                            src={previewEvent.hero_bg_mobile_resolved}
                            alt="Event mobile hero preview"
                            className="h-full w-full object-cover object-center"
                          />
                        ) : (
                          <span className="px-1.5 text-center font-mono text-[10px] text-[#111111]/55">
                            {clearHeroMobile ? 'Cleared' : 'None'}
                          </span>
                        )}
                      </div>
                      <div className="space-y-2">
                        <p className="text-[11px] text-[#111111]/65">
                          Used on mobile portrait and landscape phones; falls back to desktop hero if omitted.
                        </p>
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            ref={heroMobileInputRef}
                            type="file"
                            accept="image/png,image/jpeg,image/webp"
                            className="hidden"
                            onChange={(e) => {
                              handleSelectHeroMobile(e.target.files?.[0] || null);
                              e.target.value = '';
                            }}
                          />
                          <button
                            type="button"
                            onClick={() => heroMobileInputRef.current?.click()}
                            className="inline-flex items-center gap-1.5 bg-[#111111] px-2.5 py-1.5 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                          >
                            <Upload className="h-3 w-3" />
                            <span>
                              {heroMobileFile
                                ? heroMobileFile.name
                                : draft.existing_hero_bg_mobile_resolved
                                  ? 'Replace Mobile'
                                  : 'Upload Mobile'}
                            </span>
                          </button>
                          {(heroMobileFile || previewEvent.hero_bg_mobile_resolved) && !clearHeroMobile && (
                            <button
                              type="button"
                              onClick={() => {
                                handleSelectHeroMobile(null);
                                setClearHeroMobile(true);
                              }}
                              className="inline-flex items-center gap-1 border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[11px] hover:border-[#891A20] hover:text-[#891A20] cursor-pointer"
                            >
                              <Trash2 className="h-3 w-3" />
                              <span>Remove</span>
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              {/* CORE IDENTITY */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div className="sm:col-span-2">
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">OFFICIAL EVENT NAME *</label>
                  <input
                    type="text"
                    required
                    value={draft.official_name}
                    onChange={(e) => setDraft({ ...draft, official_name: e.target.value })}
                    placeholder="e.g., Screening / The Marquee"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">CODE & ORDER</label>
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      type="text"
                      maxLength={6}
                      value={draft.code}
                      onChange={(e) => setDraft({ ...draft, code: e.target.value })}
                      placeholder="TM"
                      className="w-full border border-[#111111]/40 bg-white px-2.5 py-2 font-mono text-[12px]"
                    />
                    <input
                      type="number"
                      min={0}
                      value={draft.display_order}
                      onChange={(e) => setDraft({ ...draft, display_order: e.target.value })}
                      className="w-full border border-[#111111]/40 bg-white px-2.5 py-2 font-mono text-[12px]"
                    />
                  </div>
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">CATEGORY</label>
                  <input
                    type="text"
                    value={draft.category}
                    onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">FORMAT</label>
                  <input
                    type="text"
                    value={draft.format_label}
                    onChange={(e) => setDraft({ ...draft, format_label: e.target.value })}
                    placeholder="e.g., 5 Min Cut"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">PRIZE / RECOGNITION</label>
                  <input
                    type="text"
                    value={draft.prize_pool}
                    onChange={(e) => setDraft({ ...draft, prize_pool: e.target.value })}
                    placeholder="Optional"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
              </div>

              {/* REGISTRATION MODE, FEE, SEATS, TEAM LIMITS */}
              <div className="border-t border-[#111111]/20 pt-5 grid grid-cols-1 sm:grid-cols-4 gap-4">
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">EVENT TYPE *</label>
                  <select
                    value={draft.registration_mode}
                    onChange={(e) =>
                      setDraft({ ...draft, registration_mode: e.target.value as RegistrationMode })
                    }
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  >
                    <option value="TEAM">Team Event</option>
                    <option value="INDIVIDUAL">Individual Event</option>
                  </select>
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">AMOUNT (₹) *</label>
                  <input
                    type="number"
                    min={0}
                    required
                    value={draft.fee_rupees}
                    onChange={(e) => setDraft({ ...draft, fee_rupees: e.target.value })}
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">
                    {draft.capacity_unit === 'PARTICIPANTS' ? 'CAPACITY (SEATS)' : 'CAPACITY (BOOKINGS)'}
                  </label>
                  <input
                    type="number"
                    min={1}
                    value={draft.capacity}
                    onChange={(e) => setDraft({ ...draft, capacity: e.target.value })}
                    placeholder="Unlimited"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">CAPACITY UNIT</label>
                  <select
                    value={draft.capacity_unit}
                    onChange={(e) =>
                      setDraft({ ...draft, capacity_unit: e.target.value as CapacityUnit })
                    }
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                  >
                    <option value="BOOKINGS">Bookings / Teams</option>
                    <option value="PARTICIPANTS">Participants / Seats</option>
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">TEAM MIN / MAX</label>
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      type="number"
                      min={1}
                      disabled={draft.registration_mode === 'INDIVIDUAL'}
                      value={draft.registration_mode === 'INDIVIDUAL' ? '1' : draft.min_team_size}
                      onChange={(e) => setDraft({ ...draft, min_team_size: e.target.value })}
                      placeholder="Min"
                      className="w-full border border-[#111111]/40 bg-white px-2.5 py-2 text-[12px] disabled:opacity-45"
                    />
                    <input
                      type="number"
                      min={1}
                      disabled={draft.registration_mode === 'INDIVIDUAL'}
                      value={draft.registration_mode === 'INDIVIDUAL' ? '1' : draft.max_team_size}
                      onChange={(e) => setDraft({ ...draft, max_team_size: e.target.value })}
                      placeholder="Max"
                      className="w-full border border-[#111111]/40 bg-white px-2.5 py-2 text-[12px] disabled:opacity-45"
                    />
                  </div>
                </div>
              </div>

              {draft.id !== null && (() => {
                const parsedCap = draft.capacity.trim() ? Number(draft.capacity) : null;
                const activeUnitOccupied =
                  draft.capacity_unit === 'PARTICIPANTS'
                    ? draft.occupied_participants
                    : draft.occupied_bookings;
                const remainingPreview =
                  parsedCap !== null ? parsedCap - activeUnitOccupied : null;
                const invalidCap = parsedCap !== null && parsedCap < activeUnitOccupied;
                return (
                  <div
                    className={`border p-3 text-[12px] space-y-1.5 ${
                      invalidCap
                        ? 'border-[#891A20] bg-[#891A20]/5 text-[#891A20]'
                        : 'border-[#111111]/25 bg-[#F3F2EE]/80 text-[#111111]'
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px]">
                      <span>Occupied bookings: <strong>{draft.occupied_bookings}</strong></span>
                      <span>Occupied participants: <strong>{draft.occupied_participants}</strong></span>
                      {(draft.pending_bookings_count > 0 || draft.pending_participants_count > 0) && (
                        <span className="text-[#891A20]">
                          Pending reservations: {draft.pending_bookings_count} booking(s) /{' '}
                          {draft.pending_participants_count} participant(s)
                        </span>
                      )}
                    </div>
                    <p className="text-[11.5px]">
                      {parsedCap === null ? (
                        <>
                          Under <strong>{draft.capacity_unit}</strong>: unlimited registrations (no hard limit enforced).
                        </>
                      ) : invalidCap ? (
                        <>
                          <strong>Invalid capacity:</strong> Cannot lower limit to {parsedCap} —{' '}
                          {activeUnitOccupied}{' '}
                          {draft.capacity_unit === 'PARTICIPANTS' ? 'participants' : 'bookings'} already hold active or confirmed slots.
                        </>
                      ) : (
                        <>
                          Preview under <strong>{draft.capacity_unit}</strong>: {activeUnitOccupied} / {parsedCap} occupied ({remainingPreview}{' '}
                          {draft.capacity_unit === 'PARTICIPANTS' ? 'seats' : 'bookings'} remaining).
                        </>
                      )}
                    </p>
                  </div>
                );
              })()}

              {/* SCHEDULE & VENUE */}
              <div className="border-t border-[#111111]/20 pt-5 grid grid-cols-1 sm:grid-cols-4 gap-4">
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">FESTIVAL DAY</label>
                  <select
                    value={draft.day}
                    onChange={(e) => setDraft({ ...draft, day: e.target.value as FestivalDay })}
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[12.5px]"
                  >
                    <option value="DAY_1">Day 01 · Jan 22</option>
                    <option value="DAY_2">Day 02 · Jan 23</option>
                    <option value="UNSCHEDULED">Unscheduled</option>
                  </select>
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">TIME SLOT LABEL</label>
                  <input
                    type="text"
                    value={draft.time_slot_label}
                    onChange={(e) => setDraft({ ...draft, time_slot_label: e.target.value })}
                    placeholder="11:00 AM — 02:00 PM"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[12.5px]"
                  />
                </div>
                <div>
                  <label className="block font-eyebrow text-[#111111]/70 mb-1">VENUE</label>
                  <input
                    type="text"
                    value={draft.venue}
                    onChange={(e) => setDraft({ ...draft, venue: e.target.value })}
                    placeholder="Indoor Auditorium"
                    className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[12.5px]"
                  />
                </div>
                <div className="flex items-end pb-2">
                  <label className="inline-flex items-center gap-2 text-[12px] font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.is_schedule_published}
                      onChange={(e) =>
                        setDraft({ ...draft, is_schedule_published: e.target.checked })
                      }
                    />
                    <span>Publish Schedule</span>
                  </label>
                </div>
              </div>

              {/* TAGLINE, COORDINATOR ASSIGNMENT & STRUCTURED CONTENT BUILDER */}
              <div className="border-t border-[#111111]/20 pt-5 space-y-5">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <div className="flex items-center justify-between gap-2 mb-1">
                      <label
                        htmlFor="event-tagline-input"
                        className="block font-eyebrow text-[#111111]/70"
                      >
                        EVENT TAGLINE / HERO QUOTE
                      </label>
                      <span className="font-mono text-[10px] text-[#111111]/50">
                        {draft.tagline.length} / 240
                      </span>
                    </div>
                    <input
                      id="event-tagline-input"
                      type="text"
                      maxLength={240}
                      value={draft.tagline}
                      onChange={(e) => setDraft({ ...draft, tagline: e.target.value })}
                      placeholder="e.g., Where student cinema commands the dark."
                      className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                    />
                    <p className="mt-1 text-[11px] text-[#111111]/55">
                      Displayed beneath the homepage disc and in this event&apos;s dossier hero banner. Leave blank to hide.
                    </p>
                  </div>
                  <div>
                    <label className="block font-eyebrow text-[#111111]/70 mb-1">
                      ASSIGNED EVENT COORDINATORS
                    </label>
                    <div className="border border-[#111111]/40 bg-white p-2.5 space-y-2">
                      {draft.assigned_coordinator_ids.length > 0 ? (
                        <div className="flex flex-wrap gap-1.5">
                          {draft.assigned_coordinator_ids.map((cid) => {
                            const coord = availableCoordinators.find((c) => c.id === cid);
                            const label = coord ? coord.full_name || coord.email : `Coordinator #${cid}`;
                            return (
                              <span
                                key={cid}
                                className="inline-flex items-center gap-1 bg-[#111111] px-2 py-0.5 text-[11px] text-[#F3F2EE]"
                              >
                                {currentUser?.is_super_or_tech_admin && coord?.email ? (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      onRouteChange(
                                        {
                                          adminTab: 'roles',
                                          q: coord.email,
                                          bookingId: '',
                                          returnTo: 'events',
                                        },
                                        true
                                      )
                                    }
                                    className="underline decoration-[#F3F2EE]/40 hover:text-[#E9C68D] cursor-pointer"
                                    title="Open in Roles & Access"
                                  >
                                    {label}
                                  </button>
                                ) : (
                                  <span>{label}</span>
                                )}
                                {currentUser?.is_super_or_tech_admin && (
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setDraft({
                                        ...draft,
                                        assigned_coordinator_ids: draft.assigned_coordinator_ids.filter(
                                          (id) => id !== cid
                                        ),
                                      })
                                    }
                                    className="hover:text-[#E9C68D] cursor-pointer"
                                    aria-label={`Remove ${label}`}
                                  >
                                    <X className="h-3 w-3" />
                                  </button>
                                )}
                              </span>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="text-[11.5px] text-[#111111]/55">
                          No EVENT_COORDINATOR user assigned yet.
                        </p>
                      )}

                      {currentUser?.is_super_or_tech_admin ? (
                        <div className="space-y-1.5 pt-1 border-t border-[#111111]/15">
                          <div className="relative">
                            <Search className="h-3.5 w-3.5 text-[#111111]/45 absolute left-2.5 top-2" />
                            <input
                              type="text"
                              value={coordSearch}
                              onChange={(e) => setCoordSearch(e.target.value)}
                              placeholder="Search EVENT_COORDINATOR users..."
                              className="w-full border border-[#111111]/25 bg-[#F9F8F5] pl-8 pr-2.5 py-1 text-[12px]"
                            />
                          </div>
                          <div className="max-h-28 overflow-y-auto divide-y divide-[#111111]/10 border border-[#111111]/20">
                            {availableCoordinators
                              .filter((c) => {
                                const q = coordSearch.trim().toLowerCase();
                                if (!q) return true;
                                return (
                                  c.full_name.toLowerCase().includes(q) ||
                                  c.email.toLowerCase().includes(q)
                                );
                              })
                              .map((coord) => {
                                const selected = draft.assigned_coordinator_ids.includes(coord.id);
                                return (
                                  <button
                                    key={coord.id}
                                    type="button"
                                    onClick={() =>
                                      setDraft({
                                        ...draft,
                                        assigned_coordinator_ids: selected
                                          ? draft.assigned_coordinator_ids.filter((id) => id !== coord.id)
                                          : [...draft.assigned_coordinator_ids, coord.id],
                                      })
                                    }
                                    className={`w-full flex items-center justify-between px-2.5 py-1.5 text-left text-[11.5px] cursor-pointer ${
                                      selected ? 'bg-[#891A20]/10 font-medium' : 'hover:bg-[#111111]/5'
                                    }`}
                                  >
                                    <span>
                                      {coord.full_name} <span className="text-[#111111]/55">({coord.email})</span>
                                    </span>
                                    <span className="font-mono text-[10px] text-[#891A20]">
                                      {selected ? 'ASSIGNED' : '+ ADD'}
                                    </span>
                                  </button>
                                );
                              })}
                            {availableCoordinators.length === 0 && (
                              <p className="p-2 text-[11px] text-[#111111]/60">
                                Assign EVENT_COORDINATOR role in Roles & Access first.
                              </p>
                            )}
                          </div>
                        </div>
                      ) : (
                        <p className="text-[11px] text-[#111111]/55">
                          Coordinator assignments are managed by Super Admin / Tech Admin.
                        </p>
                      )}
                    </div>
                  </div>
                </div>

                {/* STRUCTURED DYNAMIC DOSSIER CONTENT BUILDER */}
                <div className="border border-[#111111]/35 bg-[#F9F8F5] p-4 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/20 pb-3">
                    <div>
                      <p className="font-eyebrow text-[#891A20]">DYNAMIC EVENT CONTENT BUILDER</p>
                      <p className="text-[12px] text-[#111111]/70">
                        Compose structured overview, format, rounds, rules, scoring rubric, submission, eligibility, and prize blocks.
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setShowDossierPreview(true)}
                      className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      <span>Preview Dossier</span>
                    </button>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={newSectionType}
                      onChange={(e) => setNewSectionType(e.target.value as EventContentSectionType)}
                      className="border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[12px]"
                    >
                      {CONTENT_SECTION_TYPES.map((st) => (
                        <option key={st.type} value={st.type}>
                          {st.label}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => {
                        const preset =
                          CONTENT_SECTION_TYPES.find((t) => t.type === newSectionType) ||
                          CONTENT_SECTION_TYPES[0];
                        const nextSec: EventContentSection = {
                          id: `sec-${newSectionType}-${Date.now()}`,
                          type: newSectionType,
                          heading: preset.defaultHeading,
                          body: '',
                          items:
                            newSectionType === 'rules' ||
                            newSectionType === 'rounds' ||
                            newSectionType === 'submission'
                              ? ['']
                              : [],
                          criteria:
                            newSectionType === 'criteria'
                              ? [{ label: 'Criterion', weight: '25%' }]
                              : [],
                          cards: [],
                        };
                        setDraft({
                          ...draft,
                          content_sections: [...draft.content_sections, nextSec],
                        });
                      }}
                      className="inline-flex items-center gap-1 bg-[#111111] px-3 py-1.5 text-[11.5px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      <span>Add Content Block</span>
                    </button>
                  </div>

                  <div className="space-y-3">
                    {draft.content_sections.length === 0 ? (
                      <p className="border border-dashed border-[#111111]/30 p-4 text-center text-[12px] text-[#111111]/60">
                        No structured sections added yet. Add a content block above to build this event&apos;s dossier.
                      </p>
                    ) : (
                      draft.content_sections.map((section, sIdx) => (
                        <div
                          key={section.id}
                          className="border border-[#111111]/35 bg-white p-3.5 space-y-3"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#111111]/15 pb-2">
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-[10px] bg-[#EAE8E1] px-2 py-0.5 uppercase">
                                {String(sIdx + 1).padStart(2, '0')} · {section.type}
                              </span>
                            </div>
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                disabled={sIdx === 0}
                                onClick={() => {
                                  if (sIdx === 0) return;
                                  const next = [...draft.content_sections];
                                  [next[sIdx - 1], next[sIdx]] = [next[sIdx], next[sIdx - 1]];
                                  setDraft({ ...draft, content_sections: next });
                                }}
                                className="border border-[#111111]/25 p-1 hover:border-[#111111] disabled:opacity-35 cursor-pointer"
                                title="Move Up"
                              >
                                <ArrowUp className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                disabled={sIdx === draft.content_sections.length - 1}
                                onClick={() => {
                                  if (sIdx >= draft.content_sections.length - 1) return;
                                  const next = [...draft.content_sections];
                                  [next[sIdx + 1], next[sIdx]] = [next[sIdx], next[sIdx + 1]];
                                  setDraft({ ...draft, content_sections: next });
                                }}
                                className="border border-[#111111]/25 p-1 hover:border-[#111111] disabled:opacity-35 cursor-pointer"
                                title="Move Down"
                              >
                                <ArrowDown className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                onClick={() =>
                                  setDraft({
                                    ...draft,
                                    content_sections: draft.content_sections.filter(
                                      (_, i) => i !== sIdx
                                    ),
                                  })
                                }
                                className="border border-[#891A20]/35 p-1 text-[#891A20] hover:bg-[#891A20] hover:text-white cursor-pointer"
                                title="Remove Block"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </div>
                          </div>

                          <div>
                            <label className="block font-eyebrow text-[#111111]/65 mb-1">
                              SECTION HEADING
                            </label>
                            <RichTextEditor
                              compactToolbar
                              ariaLabel="Section heading"
                              value={section.heading}
                              onChange={(nextVal) => {
                                const next = [...draft.content_sections];
                                next[sIdx] = { ...section, heading: nextVal };
                                setDraft({ ...draft, content_sections: next });
                              }}
                              inputClassName="font-medium"
                              placeholder="Section heading..."
                            />
                          </div>

                          <div>
                            <label className="block font-eyebrow text-[#111111]/65 mb-1">
                              NARRATIVE TEXT / BRIEF (OPTIONAL)
                            </label>
                            <RichTextEditor
                              multiline
                              minHeightClass="min-h-[82px]"
                              ariaLabel="Section narrative text"
                              value={section.body}
                              onChange={(nextVal) => {
                                const next = [...draft.content_sections];
                                next[sIdx] = { ...section, body: nextVal };
                                setDraft({ ...draft, content_sections: next });
                              }}
                              placeholder="Editorial paragraph or summary..."
                            />
                          </div>

                          {/* Bullet Items */}
                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <span className="font-eyebrow text-[#111111]/65">BULLET POINTS / ENTRIES</span>
                              <button
                                type="button"
                                onClick={() => {
                                  const next = [...draft.content_sections];
                                  next[sIdx] = { ...section, items: [...section.items, ''] };
                                  setDraft({ ...draft, content_sections: next });
                                }}
                                className="inline-flex items-center gap-1 text-[11px] font-medium hover:text-[#891A20] cursor-pointer"
                              >
                                <Plus className="h-3 w-3" />
                                <span>Add Bullet</span>
                              </button>
                            </div>
                            {section.items.map((item, itemIdx) => (
                              <div key={itemIdx} className="flex items-start gap-2">
                                <div className="flex-1 min-w-0">
                                  <RichTextEditor
                                    compactToolbar
                                    ariaLabel={`Point ${itemIdx + 1}`}
                                    value={item}
                                    onChange={(nextVal) => {
                                      const next = [...draft.content_sections];
                                      const nextItems = [...section.items];
                                      nextItems[itemIdx] = nextVal;
                                      next[sIdx] = { ...section, items: nextItems };
                                      setDraft({ ...draft, content_sections: next });
                                    }}
                                    placeholder={`Point ${itemIdx + 1}`}
                                  />
                                </div>
                                <div className="flex items-center gap-1 pt-1">
                                  <button
                                    type="button"
                                    disabled={itemIdx === 0}
                                    onClick={() => {
                                      if (itemIdx === 0) return;
                                      const next = [...draft.content_sections];
                                      const nextItems = [...section.items];
                                      [nextItems[itemIdx - 1], nextItems[itemIdx]] = [
                                        nextItems[itemIdx],
                                        nextItems[itemIdx - 1],
                                      ];
                                      next[sIdx] = { ...section, items: nextItems };
                                      setDraft({ ...draft, content_sections: next });
                                    }}
                                    className="p-1 border border-[#111111]/20 disabled:opacity-35 cursor-pointer"
                                    title="Move point up"
                                  >
                                    <ArrowUp className="h-3 w-3" />
                                  </button>
                                  <button
                                    type="button"
                                    disabled={itemIdx === section.items.length - 1}
                                    onClick={() => {
                                      if (itemIdx >= section.items.length - 1) return;
                                      const next = [...draft.content_sections];
                                      const nextItems = [...section.items];
                                      [nextItems[itemIdx + 1], nextItems[itemIdx]] = [
                                        nextItems[itemIdx],
                                        nextItems[itemIdx + 1],
                                      ];
                                      next[sIdx] = { ...section, items: nextItems };
                                      setDraft({ ...draft, content_sections: next });
                                    }}
                                    className="p-1 border border-[#111111]/20 disabled:opacity-35 cursor-pointer"
                                    title="Move point down"
                                  >
                                    <ArrowDown className="h-3 w-3" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      const next = [...draft.content_sections];
                                      next[sIdx] = {
                                        ...section,
                                        items: section.items.filter((_, i) => i !== itemIdx),
                                      };
                                      setDraft({ ...draft, content_sections: next });
                                    }}
                                    className="p-1 text-[#111111]/45 hover:text-[#891A20] cursor-pointer"
                                    title="Remove point"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>

                          {/* Individual Highlight / Scoring Cards */}
                          <div className="space-y-2 border-t border-[#111111]/15 pt-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div>
                                <span className="font-eyebrow text-[#891A20]">
                                  HIGHLIGHT / METRIC CARDS
                                </span>
                                <span className="ml-2 text-[11px] text-[#111111]/60">
                                  2-column boxed cards inside this section (title + any value)
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() => {
                                  const next = [...draft.content_sections];
                                  const existingCards = section.cards ?? [];
                                  next[sIdx] = {
                                    ...section,
                                    cards: [
                                      ...existingCards,
                                      {
                                        id: `card-${Date.now()}-${existingCards.length + 1}`,
                                        title: '',
                                        value: '',
                                      },
                                    ],
                                  };
                                  setDraft({ ...draft, content_sections: next });
                                }}
                                className="inline-flex items-center gap-1 text-[11px] font-medium hover:text-[#891A20] cursor-pointer"
                              >
                                <Plus className="h-3 w-3" />
                                <span>Add Card</span>
                              </button>
                            </div>
                            {(section.cards ?? []).map((card, cardIdx) => {
                              const sectionCards = section.cards ?? [];
                              return (
                                <div
                                  key={card.id || `card-${cardIdx}`}
                                  className="border border-[#111111]/20 bg-[#F9F8F5] p-2.5 space-y-2"
                                >
                                  <div className="flex items-center justify-between gap-2">
                                    <span className="font-mono text-[10px] text-[#111111]/60 uppercase">
                                      Card #{cardIdx + 1}
                                    </span>
                                    <div className="flex items-center gap-1">
                                      <button
                                        type="button"
                                        disabled={cardIdx === 0}
                                        onClick={() => {
                                          if (cardIdx === 0) return;
                                          const next = [...draft.content_sections];
                                          const nextCards = [...sectionCards];
                                          [nextCards[cardIdx - 1], nextCards[cardIdx]] = [
                                            nextCards[cardIdx],
                                            nextCards[cardIdx - 1],
                                          ];
                                          next[sIdx] = { ...section, cards: nextCards };
                                          setDraft({ ...draft, content_sections: next });
                                        }}
                                        className="border border-[#111111]/20 bg-white p-1 disabled:opacity-35 cursor-pointer"
                                        title="Move card up"
                                      >
                                        <ArrowUp className="h-3 w-3" />
                                      </button>
                                      <button
                                        type="button"
                                        disabled={cardIdx === sectionCards.length - 1}
                                        onClick={() => {
                                          if (cardIdx >= sectionCards.length - 1) return;
                                          const next = [...draft.content_sections];
                                          const nextCards = [...sectionCards];
                                          [nextCards[cardIdx + 1], nextCards[cardIdx]] = [
                                            nextCards[cardIdx],
                                            nextCards[cardIdx + 1],
                                          ];
                                          next[sIdx] = { ...section, cards: nextCards };
                                          setDraft({ ...draft, content_sections: next });
                                        }}
                                        className="border border-[#111111]/20 bg-white p-1 disabled:opacity-35 cursor-pointer"
                                        title="Move card down"
                                      >
                                        <ArrowDown className="h-3 w-3" />
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => {
                                          const next = [...draft.content_sections];
                                          next[sIdx] = {
                                            ...section,
                                            cards: sectionCards.filter((_, i) => i !== cardIdx),
                                          };
                                          setDraft({ ...draft, content_sections: next });
                                        }}
                                        className="p-1 text-[#111111]/45 hover:text-[#891A20] cursor-pointer"
                                        title="Delete card"
                                      >
                                        <Trash2 className="h-3.5 w-3.5" />
                                      </button>
                                    </div>
                                  </div>
                                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                                    <div>
                                      <label className="block font-mono text-[10px] text-[#111111]/60 mb-1">
                                        CARD TITLE
                                      </label>
                                      <RichTextEditor
                                        compactToolbar
                                        ariaLabel={`Card ${cardIdx + 1} title`}
                                        value={card.title}
                                        onChange={(nextVal) => {
                                          const next = [...draft.content_sections];
                                          const nextCards = [...sectionCards];
                                          nextCards[cardIdx] = { ...card, title: nextVal };
                                          next[sIdx] = { ...section, cards: nextCards };
                                          setDraft({ ...draft, content_sections: next });
                                        }}
                                        placeholder="e.g., Runtime Limit / Direction"
                                      />
                                    </div>
                                    <div>
                                      <label className="block font-mono text-[10px] text-[#111111]/60 mb-1">
                                        SUPPORTING VALUE
                                      </label>
                                      <RichTextEditor
                                        compactToolbar
                                        ariaLabel={`Card ${cardIdx + 1} value`}
                                        value={card.value}
                                        onChange={(nextVal) => {
                                          const next = [...draft.content_sections];
                                          const nextCards = [...sectionCards];
                                          nextCards[cardIdx] = { ...card, value: nextVal };
                                          next[sIdx] = { ...section, cards: nextCards };
                                          setDraft({ ...draft, content_sections: next });
                                        }}
                                        placeholder="e.g., 12 mins max / 30% / Prize"
                                        inputClassName="font-mono text-[#891A20]"
                                      />
                                    </div>
                                  </div>
                                </div>
                              );
                            })}
                          </div>

                          {/* Judging Criteria Rows */}
                          {(section.type === 'criteria' || section.criteria.length > 0) && (
                            <div className="space-y-2 border-t border-[#111111]/15 pt-2.5">
                              <div className="flex items-center justify-between">
                                <span className="font-eyebrow text-[#891A20]">
                                  SCORING CRITERIA &amp; WEIGHTAGES (%)
                                </span>
                                <button
                                  type="button"
                                  onClick={() => {
                                    const next = [...draft.content_sections];
                                    next[sIdx] = {
                                      ...section,
                                      criteria: [...section.criteria, { label: '', weight: '25%' }],
                                    };
                                    setDraft({ ...draft, content_sections: next });
                                  }}
                                  className="inline-flex items-center gap-1 text-[11px] font-medium hover:text-[#891A20] cursor-pointer"
                                >
                                  <Plus className="h-3 w-3" />
                                  <span>Add Criterion</span>
                                </button>
                              </div>
                              {section.criteria.map((c, cIdx) => (
                                <div key={cIdx} className="grid grid-cols-12 gap-2 items-start">
                                  <div className="col-span-12 sm:col-span-7">
                                    <RichTextEditor
                                      compactToolbar
                                      ariaLabel={`Criterion ${cIdx + 1} label`}
                                      value={c.label}
                                      onChange={(nextVal) => {
                                        const next = [...draft.content_sections];
                                        const nextCrit = [...section.criteria];
                                        nextCrit[cIdx] = { ...c, label: nextVal };
                                        next[sIdx] = { ...section, criteria: nextCrit };
                                        setDraft({ ...draft, content_sections: next });
                                      }}
                                      placeholder="Criterion name"
                                    />
                                  </div>
                                  <input
                                    type="text"
                                    value={c.weight}
                                    onChange={(e) => {
                                      const next = [...draft.content_sections];
                                      const nextCrit = [...section.criteria];
                                      nextCrit[cIdx] = { ...c, weight: e.target.value };
                                      next[sIdx] = { ...section, criteria: nextCrit };
                                      setDraft({ ...draft, content_sections: next });
                                    }}
                                    placeholder="e.g., 40%"
                                    className="col-span-8 sm:col-span-3 border border-[#111111]/30 bg-[#F9F8F5] px-2.5 py-2 font-mono text-[12px]"
                                  />
                                  <div className="col-span-4 sm:col-span-2 flex items-center justify-end gap-1 pt-1">
                                    <button
                                      type="button"
                                      disabled={cIdx === 0}
                                      onClick={() => {
                                        if (cIdx === 0) return;
                                        const next = [...draft.content_sections];
                                        const nextCrit = [...section.criteria];
                                        [nextCrit[cIdx - 1], nextCrit[cIdx]] = [
                                          nextCrit[cIdx],
                                          nextCrit[cIdx - 1],
                                        ];
                                        next[sIdx] = { ...section, criteria: nextCrit };
                                        setDraft({ ...draft, content_sections: next });
                                      }}
                                      className="border border-[#111111]/20 p-1 disabled:opacity-35 cursor-pointer"
                                      title="Move criterion up"
                                    >
                                      <ArrowUp className="h-3 w-3" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={cIdx === section.criteria.length - 1}
                                      onClick={() => {
                                        if (cIdx >= section.criteria.length - 1) return;
                                        const next = [...draft.content_sections];
                                        const nextCrit = [...section.criteria];
                                        [nextCrit[cIdx + 1], nextCrit[cIdx]] = [
                                          nextCrit[cIdx],
                                          nextCrit[cIdx + 1],
                                        ];
                                        next[sIdx] = { ...section, criteria: nextCrit };
                                        setDraft({ ...draft, content_sections: next });
                                      }}
                                      className="border border-[#111111]/20 p-1 disabled:opacity-35 cursor-pointer"
                                      title="Move criterion down"
                                    >
                                      <ArrowDown className="h-3 w-3" />
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => {
                                        const next = [...draft.content_sections];
                                        next[sIdx] = {
                                          ...section,
                                          criteria: section.criteria.filter((_, i) => i !== cIdx),
                                        };
                                        setDraft({ ...draft, content_sections: next });
                                      }}
                                      className="p-1 text-[#111111]/45 hover:text-[#891A20] cursor-pointer"
                                      title="Delete criterion"
                                    >
                                      <Trash2 className="h-3.5 w-3.5" />
                                    </button>
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>

              {/* VISIBILITY & SUBMIT */}
              <div className="border-t border-[#111111]/25 pt-5 flex flex-wrap items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-5 text-[12.5px] font-medium">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.is_published}
                      onChange={(e) => setDraft({ ...draft, is_published: e.target.checked })}
                    />
                    <span>Published on Carousel</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.is_registration_open}
                      onChange={(e) =>
                        setDraft({ ...draft, is_registration_open: e.target.checked })
                      }
                    />
                    <span>Registrations Open</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.allow_cross_college}
                      onChange={(e) =>
                        setDraft({ ...draft, allow_cross_college: e.target.checked })
                      }
                    />
                    <span>Cross-College Allowed</span>
                  </label>
                </div>

                {feedback && (
                  <p
                    className={`w-full text-[12px] px-3 py-2 border ${
                      feedback.type === 'ok'
                        ? 'border-[#111111]/40 bg-[#EAE8E1] text-[#111111]'
                        : 'border-[#891A20] bg-[#891A20]/10 text-[#891A20]'
                    }`}
                  >
                    {feedback.msg}
                  </p>
                )}

                <button
                  type="submit"
                  disabled={
                    saving ||
                    (draft.id !== null &&
                      Boolean(draft.capacity.trim()) &&
                      Number(draft.capacity) <
                        (draft.capacity_unit === 'PARTICIPANTS'
                          ? draft.occupied_participants
                          : draft.occupied_bookings))
                  }
                  className="bg-[#111111] px-6 py-3 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] transition-colors cursor-pointer disabled:opacity-50"
                >
                  {saving ? 'Saving to PostgreSQL...' : draft.id ? 'Update Event' : 'Create Event'}
                </button>
              </div>
            </form>
            )}
          </div>
          </>
        )}
      </div>

      <ConfirmDialog
        isOpen={Boolean(deleteTarget)}
        title="Delete Event Permanently?"
        description={
          deleteTarget
            ? `Deleting "${deleteTarget.official_name}" removes it from the public carousel and database. Events with existing bookings cannot be deleted.`
            : ''
        }
        confirmLabel="Delete Event"
        variant="danger"
        loading={deleting}
        error={deleteError}
        onConfirm={handleConfirmDelete}
        onCancel={() => {
          if (!deleting) {
            setDeleteTarget(null);
            setDeleteError('');
          }
        }}
      />

      {showDossierPreview && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#111111]/70 px-4 py-6"
          role="dialog"
          aria-modal="true"
          aria-label="Event Dossier Preview"
        >
          <div className="max-h-[90vh] w-full max-w-3xl overflow-y-auto border border-[#111111] bg-[#F3F2EE] p-6 sm:p-8 text-[#111111] swiss-scroll">
            <div className="flex items-start justify-between gap-4 border-b border-[#111111] pb-4">
              <div>
                <p className="font-eyebrow text-[#891A20]">DOSSIER PREVIEW · {previewEvent.category}</p>
                <h3 className="font-serif-display text-[34px] uppercase leading-none mt-1">
                  {previewEvent.official_name}
                </h3>
                <p className="mt-2 text-[12px] text-[#111111]/70">
                  Coordinators:{' '}
                  {previewEvent.coordinators.length ? previewEvent.coordinators.join(' · ') : 'Unassigned'}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowDossierPreview(false)}
                className="border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
              >
                Close Preview
              </button>
            </div>

            <div className="mt-6 space-y-6">
              {(previewEvent.hero_bg_desktop_resolved || previewEvent.hero_bg_mobile_resolved) && (
                <div className="relative h-36 overflow-hidden border border-[#111111]/25">
                  <ResponsiveBackdropPicture
                    desktopUrl={previewEvent.hero_bg_desktop_resolved}
                    mobileUrl={previewEvent.hero_bg_mobile_resolved}
                    className="block h-full w-full"
                    imgClassName="h-full w-full object-cover object-center"
                  />
                  <div className="absolute inset-0 bg-black/35 flex items-end p-3">
                    <span className="font-mono text-[10px] uppercase tracking-wider text-white/90">
                      Responsive Hero Backdrop Preview
                    </span>
                  </div>
                </div>
              )}

              {draft.content_sections.map((section, idx) => {
                const validCards = (section.cards ?? []).filter((c) =>
                  stripRichTextTags(c.title).trim()
                );
                const validCriteria = section.criteria.filter((c) =>
                  stripRichTextTags(c.label).trim()
                );
                const validItems = section.items.filter((item) =>
                  stripRichTextTags(item).trim()
                );
                return (
                  <div key={section.id} className="border-b border-[#111111]/20 pb-5 space-y-2.5">
                    <p className="font-eyebrow uppercase text-[#891A20]">
                      {String(idx + 1).padStart(2, '0')} / <RichTextContent text={section.heading} />
                    </p>
                    {stripRichTextTags(section.body).trim() && (
                      <p className="max-w-[68ch] text-[14px] leading-relaxed text-[#111111]/90 whitespace-pre-line break-words">
                        <RichTextContent text={section.body} preserveLineBreaks />
                      </p>
                    )}
                    {validItems.length > 0 && (
                      <ol className="divide-y divide-[#111111]/15 border-y border-[#111111]/30">
                        {validItems.map((item, iIdx) => (
                          <li key={iIdx} className="flex items-start gap-3 py-2 text-[13px]">
                            <span className="font-mono text-[11px] text-[#891A20] shrink-0">
                              {String(iIdx + 1).padStart(2, '0')}
                            </span>
                            <span className="break-words">
                              <RichTextContent text={item} preserveLineBreaks />
                            </span>
                          </li>
                        ))}
                      </ol>
                    )}
                    {(validCards.length > 0 || validCriteria.length > 0) && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                        {validCards.map((card, cardIdx) => (
                          <div
                            key={card.id || cardIdx}
                            className="border border-[#111111]/25 bg-white/55 px-4 py-3 flex flex-col justify-between gap-1 min-w-0"
                          >
                            <span className="text-[13px] font-medium break-words">
                              <RichTextContent text={card.title} />
                            </span>
                            {card.value && (
                              <span className="font-mono text-[11.5px] text-[#891A20] break-words">
                                <RichTextContent text={card.value} />
                              </span>
                            )}
                          </div>
                        ))}
                        {validCriteria.map((c, cIdx) => (
                          <div
                            key={cIdx}
                            className="border border-[#111111]/25 bg-white/55 px-4 py-3 flex flex-col justify-between gap-1 min-w-0"
                          >
                            <span className="text-[13px] font-medium break-words">
                              <RichTextContent text={c.label} />
                            </span>
                            <span className="font-mono text-[11.5px] text-[#891A20] break-words">
                              <RichTextContent text={c.weight} />
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
