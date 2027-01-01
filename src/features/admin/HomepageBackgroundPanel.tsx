import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Image as ImageIcon,
  Monitor,
  Smartphone,
  Trash2,
  Upload,
} from 'lucide-react';
import type { FestivalSiteSettings } from '../../types/api';
import {
  fetchAdminSiteSettings,
  updateAdminSiteSettings,
} from '../../lib/api-client';

interface HomepageBackgroundPanelProps {
  onUpdated?: (settings: FestivalSiteSettings) => void;
}

const MAX_BG_BYTES = 10 * 1024 * 1024;
const ALLOWED_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);

function validateBgFile(file: File): string | null {
  if (!ALLOWED_TYPES.has(file.type)) {
    return 'Unsupported format. Please upload a PNG, JPEG, or WebP image.';
  }
  if (file.size > MAX_BG_BYTES) {
    return 'Image exceeds the 10 MB upload limit.';
  }
  return null;
}

export const HomepageBackgroundPanel: React.FC<HomepageBackgroundPanelProps> = ({
  onUpdated,
}) => {
  const [settings, setSettings] = useState<FestivalSiteSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; msg: string } | null>(null);

  const [desktopFile, setDesktopFile] = useState<File | null>(null);
  const [desktopBlobUrl, setDesktopBlobUrl] = useState<string | null>(null);
  const [clearDesktop, setClearDesktop] = useState(false);

  const [mobileFile, setMobileFile] = useState<File | null>(null);
  const [mobileBlobUrl, setMobileBlobUrl] = useState<string | null>(null);
  const [clearMobile, setClearMobile] = useState(false);

  const desktopInputRef = useRef<HTMLInputElement>(null);
  const mobileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchAdminSiteSettings()
      .then((res) => {
        if (!cancelled) setSettings(res);
      })
      .catch((err) => {
        if (!cancelled) {
          setFeedback({
            type: 'err',
            msg: err instanceof Error ? err.message : 'Unable to load homepage background settings.',
          });
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    return () => {
      if (desktopBlobUrl) URL.revokeObjectURL(desktopBlobUrl);
    };
  }, [desktopBlobUrl]);

  useEffect(() => {
    return () => {
      if (mobileBlobUrl) URL.revokeObjectURL(mobileBlobUrl);
    };
  }, [mobileBlobUrl]);

  const handleSelectDesktop = (file: File | null) => {
    if (desktopBlobUrl) URL.revokeObjectURL(desktopBlobUrl);
    if (!file) {
      setDesktopFile(null);
      setDesktopBlobUrl(null);
      return;
    }
    const err = validateBgFile(file);
    if (err) {
      setFeedback({ type: 'err', msg: `Desktop background: ${err}` });
      return;
    }
    setFeedback(null);
    setDesktopFile(file);
    setDesktopBlobUrl(URL.createObjectURL(file));
    setClearDesktop(false);
  };

  const handleSelectMobile = (file: File | null) => {
    if (mobileBlobUrl) URL.revokeObjectURL(mobileBlobUrl);
    if (!file) {
      setMobileFile(null);
      setMobileBlobUrl(null);
      return;
    }
    const err = validateBgFile(file);
    if (err) {
      setFeedback({ type: 'err', msg: `Mobile background: ${err}` });
      return;
    }
    setFeedback(null);
    setMobileFile(file);
    setMobileBlobUrl(URL.createObjectURL(file));
    setClearMobile(false);
  };

  const desktopPreviewSrc = clearDesktop
    ? null
    : desktopBlobUrl || settings?.homepage_bg_desktop_resolved || null;
  const mobilePreviewSrc = clearMobile
    ? null
    : mobileBlobUrl || settings?.homepage_bg_mobile_resolved || null;

  const hasPendingChanges = Boolean(
    desktopFile || clearDesktop || mobileFile || clearMobile
  );

  const handleSave = async () => {
    if (!hasPendingChanges) return;
    setSaving(true);
    setFeedback(null);
    try {
      const fd = new FormData();
      if (desktopFile) fd.append('homepage_bg_desktop', desktopFile);
      else if (clearDesktop) fd.append('clear_homepage_bg_desktop', 'true');

      if (mobileFile) fd.append('homepage_bg_mobile', mobileFile);
      else if (clearMobile) fd.append('clear_homepage_bg_mobile', 'true');

      const updated = await updateAdminSiteSettings(fd);
      setSettings(updated);
      handleSelectDesktop(null);
      handleSelectMobile(null);
      setClearDesktop(false);
      setClearMobile(false);
      onUpdated?.(updated);
      setFeedback({
        type: 'ok',
        msg: 'Homepage backgrounds saved and published to the public stage.',
      });
    } catch (err) {
      setFeedback({
        type: 'err',
        msg: err instanceof Error ? err.message : 'Failed to save homepage backgrounds.',
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <section
      aria-label="Homepage Background Management"
      className="mt-6 border border-[#111111] bg-white/70 p-4 sm:p-6 space-y-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#111111]/20 pb-3">
        <div>
          <p className="font-eyebrow text-[#891A20] flex items-center gap-1.5">
            <ImageIcon className="h-3.5 w-3.5" />
            <span>HOMEPAGE STAGE BACKGROUNDS (ADMIN ONLY)</span>
          </p>
          <p className="mt-1 text-[12px] text-[#111111]/75">
            Upload separate widescreen desktop and portrait/landscape mobile backgrounds for the public homepage.
            {settings?.updated_by_email && (
              <span className="ml-2 font-mono text-[10.5px] text-[#111111]/55">
                Last updated by {settings.updated_by_email}
              </span>
            )}
          </p>
        </div>

        <div className="flex items-center gap-2">
          {feedback && (
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-[11px] font-medium ${
                feedback.type === 'ok'
                  ? 'bg-[#111111] text-[#F3F2EE]'
                  : 'bg-[#891A20] text-[#F3F2EE]'
              }`}
            >
              {feedback.type === 'ok' && <CheckCircle2 className="h-3 w-3" />}
              {feedback.msg}
            </span>
          )}
          <button
            type="button"
            disabled={saving || !hasPendingChanges || loading}
            onClick={handleSave}
            className="bg-[#111111] px-4 py-2 text-[11.5px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] disabled:opacity-40 cursor-pointer"
          >
            {saving ? 'Saving...' : 'Save Backgrounds'}
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-start">
        {/* Desktop Homepage Backdrop */}
        <div className="md:col-span-7 border border-[#111111]/25 bg-[#F3F2EE] p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-eyebrow text-[#111111] flex items-center gap-1.5">
              <Monitor className="h-3.5 w-3.5 text-[#891A20]" />
              <span>DESKTOP HOMEPAGE BACKGROUND (16:9 / WIDESCREEN)</span>
            </span>
            {desktopFile && (
              <span className="font-mono text-[10px] text-[#891A20]">Pending upload</span>
            )}
          </div>

          <div className="relative aspect-[16/9] w-full overflow-hidden border border-[#111111]/20 bg-[#EAE8E1] flex items-center justify-center">
            {loading ? (
              <span className="font-mono text-[11px] text-[#111111]/55">Loading...</span>
            ) : desktopPreviewSrc ? (
              <img
                src={desktopPreviewSrc}
                alt="Desktop homepage background preview"
                className="h-full w-full object-cover object-center"
              />
            ) : (
              <span className="px-4 text-center font-mono text-[11px] text-[#111111]/55">
                {clearDesktop
                  ? 'Desktop image will be cleared on Save (reverts to default / sibling)'
                  : 'Default static stage backdrop active'}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={desktopInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="hidden"
              onChange={(e) => {
                handleSelectDesktop(e.target.files?.[0] || null);
                e.target.value = '';
              }}
            />
            <button
              type="button"
              onClick={() => desktopInputRef.current?.click()}
              className="inline-flex items-center gap-1.5 bg-[#111111] px-3 py-1.5 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
            >
              <Upload className="h-3 w-3" />
              <span>
                {desktopFile
                  ? desktopFile.name
                  : settings?.homepage_bg_desktop_resolved
                    ? 'Replace Desktop Image'
                    : 'Upload Desktop Image'}
              </span>
            </button>
            {(desktopFile || settings?.homepage_bg_desktop_resolved) && !clearDesktop && (
              <button
                type="button"
                onClick={() => {
                  handleSelectDesktop(null);
                  setClearDesktop(true);
                }}
                className="inline-flex items-center gap-1 border border-[#111111]/35 bg-white px-2.5 py-1.5 text-[11px] hover:border-[#891A20] hover:text-[#891A20] cursor-pointer"
              >
                <Trash2 className="h-3 w-3" />
                <span>Remove</span>
              </button>
            )}
          </div>
        </div>

        {/* Mobile Homepage Backdrop */}
        <div className="md:col-span-5 border border-[#111111]/25 bg-[#F3F2EE] p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-eyebrow text-[#111111] flex items-center gap-1.5">
              <Smartphone className="h-3.5 w-3.5 text-[#891A20]" />
              <span>MOBILE BACKGROUND (PORTRAIT &amp; LANDSCAPE)</span>
            </span>
            {mobileFile && (
              <span className="font-mono text-[10px] text-[#891A20]">Pending upload</span>
            )}
          </div>

          <div className="flex items-center gap-4">
            <div className="relative h-36 w-24 shrink-0 overflow-hidden border border-[#111111]/20 bg-[#EAE8E1] flex items-center justify-center">
              {loading ? (
                <span className="font-mono text-[10px] text-[#111111]/55">...</span>
              ) : mobilePreviewSrc ? (
                <img
                  src={mobilePreviewSrc}
                  alt="Mobile homepage background preview"
                  className="h-full w-full object-cover object-center"
                />
              ) : (
                <span className="px-2 text-center font-mono text-[10px] text-[#111111]/55">
                  {clearMobile ? 'Cleared on save' : 'Uses desktop / default'}
                </span>
              )}
            </div>

            <div className="space-y-2.5 text-[11.5px] text-[#111111]/75">
              <p>
                Automatically selected on mobile portrait viewports and short mobile landscape screens.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  ref={mobileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    handleSelectMobile(e.target.files?.[0] || null);
                    e.target.value = '';
                  }}
                />
                <button
                  type="button"
                  onClick={() => mobileInputRef.current?.click()}
                  className="inline-flex items-center gap-1.5 bg-[#111111] px-3 py-1.5 text-[11px] font-medium text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer"
                >
                  <Upload className="h-3 w-3" />
                  <span>
                    {mobileFile
                      ? mobileFile.name
                      : settings?.homepage_bg_mobile_resolved
                        ? 'Replace Mobile Image'
                        : 'Upload Mobile Image'}
                  </span>
                </button>
                {(mobileFile || settings?.homepage_bg_mobile_resolved) && !clearMobile && (
                  <button
                    type="button"
                    onClick={() => {
                      handleSelectMobile(null);
                      setClearMobile(true);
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
    </section>
  );
};
