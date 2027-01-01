export const MOBILE_BACKDROP_MEDIA_QUERY =
  '(max-width: 767px), ((orientation: landscape) and (max-height: 560px))';

export const DESKTOP_BACKDROP_MEDIA_QUERY = '(min-width: 768px)';

export interface ResponsiveBackdropInput {
  desktopUrl?: string | null;
  mobileUrl?: string | null;
  fallbackUrl?: string | null;
}

export interface ResponsiveBackdropSources {
  desktopSrc: string | null;
  mobileSrc: string | null;
  defaultSrc: string | null;
  hasAny: boolean;
  hasDistinctMobile: boolean;
}

function normalizeUrl(url: string | null | undefined): string | null {
  if (typeof url !== 'string') return null;
  const trimmed = url.trim();
  return trimmed.length > 0 ? trimmed : null;
}

/**
 * Resolves the responsive desktop/mobile background image URLs with graceful
 * sibling fallback when one orientation asset has not been uploaded.
 */
export function resolveResponsiveBackdropSources({
  desktopUrl,
  mobileUrl,
  fallbackUrl,
}: ResponsiveBackdropInput): ResponsiveBackdropSources {
  const desktop = normalizeUrl(desktopUrl);
  const mobile = normalizeUrl(mobileUrl);
  const fallback = normalizeUrl(fallbackUrl);

  const desktopSrc = desktop ?? mobile ?? fallback;
  const mobileSrc = mobile ?? desktop ?? fallback;
  const defaultSrc = desktopSrc ?? mobileSrc;

  return {
    desktopSrc,
    mobileSrc,
    defaultSrc,
    hasAny: Boolean(defaultSrc),
    hasDistinctMobile: Boolean(mobileSrc && desktopSrc && mobileSrc !== desktopSrc),
  };
}
