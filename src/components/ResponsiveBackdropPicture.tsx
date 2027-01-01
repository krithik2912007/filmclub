import { useEffect, useState } from 'react';
import {
  DESKTOP_BACKDROP_MEDIA_QUERY,
  MOBILE_BACKDROP_MEDIA_QUERY,
  resolveResponsiveBackdropSources,
} from '../lib/backdrop';

interface ResponsiveBackdropPictureProps {
  desktopUrl?: string | null;
  mobileUrl?: string | null;
  fallbackUrl?: string | null;
  alt?: string;
  className?: string;
  imgClassName?: string;
  loading?: 'eager' | 'lazy';
}

/**
 * Renders responsive viewport-aware background media using <picture>:
 * - Mobile portrait (< 768px) and mobile landscape (landscape & height <= 560px) select mobileUrl
 * - Desktop / tablet viewports select desktopUrl
 * - Missing variant falls back cleanly to sibling image (or optional static fallbackUrl)
 */
export function ResponsiveBackdropPicture({
  desktopUrl,
  mobileUrl,
  fallbackUrl = null,
  alt = '',
  className = '',
  imgClassName = 'h-full w-full object-cover object-center select-none',
  loading = 'eager',
}: ResponsiveBackdropPictureProps) {
  const [failed, setFailed] = useState(false);

  const sources = resolveResponsiveBackdropSources({
    desktopUrl,
    mobileUrl,
    fallbackUrl,
  });

  useEffect(() => {
    setFailed(false);
  }, [sources.desktopSrc, sources.mobileSrc, sources.defaultSrc]);

  if (!sources.hasAny || !sources.defaultSrc || failed) {
    return null;
  }

  return (
    <picture
      key={`${sources.desktopSrc ?? ''}|${sources.mobileSrc ?? ''}`}
      className={className}
    >
      {sources.mobileSrc && (
        <source media={MOBILE_BACKDROP_MEDIA_QUERY} srcSet={sources.mobileSrc} />
      )}
      {sources.desktopSrc && (
        <source media={DESKTOP_BACKDROP_MEDIA_QUERY} srcSet={sources.desktopSrc} />
      )}
      <img
        src={sources.defaultSrc}
        alt={alt}
        loading={loading}
        decoding="async"
        onError={() => setFailed(true)}
        className={imgClassName}
      />
    </picture>
  );
}
