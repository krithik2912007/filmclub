import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  LogOut,
  Mail,
  Phone,
  RefreshCw,
  Shield,
  Ticket,
  User as UserIcon,
} from 'lucide-react';
import type { AuthUser } from '../../types/api';
import { fetchMe, logoutUser } from '../../lib/api-client';

interface ProfileViewProps {
  currentUser: AuthUser;
  onUserRefreshed: (user: AuthUser) => void;
  onOpenBookings: () => void;
  onOpenCheckIn?: () => void;
  onOpenAdmin?: () => void;
  onLogout: () => void;
  onClose: () => void;
}

const ROLE_LABELS: Record<string, string> = {
  PARTICIPANT: 'Participant',
  VOLUNTEER: 'Volunteer',
  EVENT_COORDINATOR: 'Event Coordinator',
  FINANCE_ADMIN: 'Finance Admin',
  TECH_ADMIN: 'Technical Admin',
  SUPER_ADMIN: 'Super Admin',
};

function getInitials(user: AuthUser): string {
  const name = (user.full_name || '').trim();
  if (name) {
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return parts[0].slice(0, 2).toUpperCase();
  }
  const emailPart = (user.email || '').split('@')[0] || '';
  return emailPart.slice(0, 2).toUpperCase() || 'U';
}

export const ProfileView: React.FC<ProfileViewProps> = ({
  currentUser,
  onUserRefreshed,
  onOpenBookings,
  onOpenCheckIn,
  onOpenAdmin,
  onLogout,
  onClose,
}) => {
  const [profile, setProfile] = useState<AuthUser>(currentUser);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  const onLogoutRef = useRef(onLogout);
  const onUserRefreshedRef = useRef(onUserRefreshed);
  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    onLogoutRef.current = onLogout;
    onUserRefreshedRef.current = onUserRefreshed;
  }, [onLogout, onUserRefreshed]);

  useEffect(() => {
    setProfile(currentUser);
  }, [currentUser]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadProfile = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    setRefreshing(true);
    setError('');
    try {
      const res = await fetchMe();
      if (!mountedRef.current) return;
      if (!res.authenticated || !res.user) {
        onLogoutRef.current();
        return;
      }
      setProfile(res.user);
      onUserRefreshedRef.current(res.user);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(err instanceof Error ? err.message : 'Unable to refresh profile information.');
    } finally {
      inFlightRef.current = false;
      if (mountedRef.current) {
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadProfile();
  }, [loadProfile]);

  const handleSignOut = async () => {
    await logoutUser();
    onLogout();
  };

  const roleLabel = ROLE_LABELS[profile.role] || '';
  const hasName = Boolean((profile.full_name || '').trim());
  const hasPhone = Boolean((profile.phone || '').trim());
  const staffPanelLabel =
    profile.is_superuser || profile.is_staff || profile.is_super_or_tech_admin
      ? 'Open Admin Dashboard'
      : profile.role === 'FINANCE_ADMIN'
        ? 'Open Finance Console'
        : profile.role === 'EVENT_COORDINATOR'
          ? 'Open Coordinator Workspace'
          : 'Open Admin Dashboard';

  return (
    <div className="fixed inset-0 z-40 overflow-y-auto overflow-x-hidden bg-[#F3F2EE] text-[#111111] swiss-scroll pt-10 md:pt-16 [@media(orientation:landscape)_and_(max-height:560px)]:pt-14 pb-24 px-4 sm:px-8">
      <div className="mx-auto max-w-3xl space-y-6">
        {/* Header */}
        <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[#111111] pb-4">
          <div>
            <p className="font-eyebrow text-[#891A20]">FILM FEST 2027 · ACCOUNT DOSSIER</p>
            <h1 className="font-serif-display text-[34px] sm:text-[44px] uppercase leading-none mt-1">
              MY PROFILE
            </h1>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => void loadProfile()}
              disabled={refreshing}
              className="border border-[#111111]/35 p-2 hover:border-[#111111] disabled:opacity-50 cursor-pointer"
              title="Refresh profile"
              aria-label="Refresh profile"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            </button>
            <button
              type="button"
              onClick={handleSignOut}
              className="inline-flex items-center gap-1.5 border border-[#111111]/40 px-3 py-1.5 text-[11.5px] font-medium hover:border-[#111111] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign Out</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-1.5 border border-[#111111] px-3 py-1.5 text-[11.5px] font-medium hover:bg-[#111111] hover:text-[#F3F2EE] transition-colors cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span>Back to Stage</span>
            </button>
          </div>
        </div>

        {error && (
          <div className="border border-[#891A20] bg-[#891A20]/10 px-4 py-2.5 text-[12.5px] text-[#891A20]">
            {error}
          </div>
        )}

        {/* Identity Card */}
        <section className="border border-[#111111] bg-white/75 p-5 sm:p-7 space-y-6">
          <div className="flex flex-wrap items-center gap-4 border-b border-[#111111]/20 pb-5">
            <div
              aria-hidden="true"
              className="flex h-14 w-14 sm:h-16 sm:w-16 shrink-0 items-center justify-center rounded-full border border-[#111111] bg-[#111111] font-serif-display text-[22px] sm:text-[26px] tracking-wide text-[#F3F2EE]"
            >
              {getInitials(profile)}
            </div>
            <div className="min-w-0 flex-1 space-y-1">
              <h2 className="font-serif-display text-[26px] sm:text-[32px] uppercase leading-tight break-words">
                {hasName ? profile.full_name : profile.email}
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                {profile.is_verified ? (
                  <span className="inline-flex items-center gap-1 border border-emerald-800/35 bg-emerald-50 px-2.5 py-0.5 font-mono text-[10.5px] uppercase tracking-wider text-emerald-900">
                    <CheckCircle2 className="h-3 w-3" />
                    <span>Verified Account</span>
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 border border-[#891A20]/35 bg-[#891A20]/10 px-2.5 py-0.5 font-mono text-[10.5px] uppercase tracking-wider text-[#891A20]">
                    <Clock className="h-3 w-3" />
                    <span>Verification Pending</span>
                  </span>
                )}
                {roleLabel && (
                  <span className="inline-flex items-center gap-1 border border-[#111111]/30 bg-[#F3F2EE] px-2.5 py-0.5 font-mono text-[10.5px] uppercase tracking-wider text-[#111111]">
                    <Shield className="h-3 w-3 text-[#891A20]" />
                    <span>{roleLabel}</span>
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Available Profile Fields */}
          <dl className="divide-y divide-[#111111]/15 border-b border-[#111111]/20">
            {hasName && (
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 py-3">
                <dt className="font-eyebrow text-[#111111]/65 flex items-center gap-1.5">
                  <UserIcon className="h-3.5 w-3.5 text-[#891A20]" />
                  <span>NAME</span>
                </dt>
                <dd className="text-[13.5px] font-medium break-words">{profile.full_name}</dd>
              </div>
            )}

            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 py-3">
              <dt className="font-eyebrow text-[#111111]/65 flex items-center gap-1.5">
                <Mail className="h-3.5 w-3.5 text-[#891A20]" />
                <span>EMAIL</span>
              </dt>
              <dd className="text-[13.5px] font-medium break-all">{profile.email}</dd>
            </div>

            {hasPhone && (
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 py-3">
                <dt className="font-eyebrow text-[#111111]/65 flex items-center gap-1.5">
                  <Phone className="h-3.5 w-3.5 text-[#891A20]" />
                  <span>PHONE</span>
                </dt>
                <dd className="text-[13.5px] font-mono font-medium">{profile.phone}</dd>
              </div>
            )}

            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 py-3">
              <dt className="font-eyebrow text-[#111111]/65">VERIFICATION STATUS</dt>
              <dd className="text-[13px] font-medium">
                {profile.is_verified ? 'Email verified' : 'Pending verification'}
              </dd>
            </div>

            {roleLabel && (
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1 py-3">
                <dt className="font-eyebrow text-[#111111]/65">ROLE</dt>
                <dd className="text-[13px] font-medium">{roleLabel}</dd>
              </div>
            )}
          </dl>

          {/* Navigation Links */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            <button
              type="button"
              onClick={onOpenBookings}
              className="group flex items-center justify-between gap-3 border border-[#111111] bg-[#111111] px-4 py-3 text-left text-[#F3F2EE] transition-colors hover:bg-[#891A20] hover:border-[#891A20] cursor-pointer"
            >
              <span className="inline-flex items-center gap-2 text-[12.5px] font-medium">
                <Ticket className="h-4 w-4" />
                <span>My Bookings &amp; Passes</span>
              </span>
              <ArrowUpRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
            </button>

            {onOpenAdmin && profile.is_operations_staff && (
              <button
                type="button"
                onClick={onOpenAdmin}
                className="group flex items-center justify-between gap-3 border border-[#111111] bg-[#F3F2EE] px-4 py-3 text-left text-[#111111] transition-colors hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
              >
                <span className="inline-flex items-center gap-2 text-[12.5px] font-medium">
                  <Shield className="h-4 w-4 text-[#891A20] group-hover:text-[#E9C68D]" />
                  <span>{staffPanelLabel}</span>
                </span>
                <ArrowUpRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </button>
            )}

            {onOpenCheckIn && profile.is_checkin_staff && (
              <button
                type="button"
                onClick={onOpenCheckIn}
                className="group flex items-center justify-between gap-3 border border-[#111111]/40 bg-white px-4 py-3 text-left text-[#111111] transition-colors hover:border-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
              >
                <span className="text-[12.5px] font-medium">Open Check-In Scanner</span>
                <ArrowUpRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
              </button>
            )}
          </div>
        </section>

        <p className="text-center font-mono text-[10.5px] text-[#111111]/55">
          Profile details are retrieved directly from your authenticated session.
        </p>
      </div>
    </div>
  );
};
