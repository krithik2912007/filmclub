import React, { useEffect, useRef, useState } from 'react';
import { Loader2, RefreshCw } from 'lucide-react';
import type { AuthUser } from '../types/api';
import { loginWithGoogle } from '../lib/api-client';

interface GoogleCredentialResponse {
  credential?: string;
  select_by?: string;
}

interface GoogleIdentityAccounts {
  id: {
    initialize: (config: {
      client_id: string;
      callback: (response: GoogleCredentialResponse) => void;
      auto_select?: boolean;
      cancel_on_tap_outside?: boolean;
      ux_mode?: 'popup';
    }) => void;
    renderButton: (
      parent: HTMLElement,
      options: {
        type?: 'standard' | 'icon';
        theme?: 'outline' | 'filled_blue' | 'filled_black';
        size?: 'large' | 'medium' | 'small';
        text?: 'signin_with' | 'signup_with' | 'continue_with' | 'signin';
        shape?: 'rectangular' | 'pill' | 'circle' | 'square';
        logo_alignment?: 'left' | 'center';
        width?: number;
      }
    ) => void;
    cancel?: () => void;
  };
}

declare global {
  interface Window {
    google?: {
      accounts?: GoogleIdentityAccounts;
    };
  }
}

const GIS_SCRIPT_SRC = 'https://accounts.google.com/gsi/client';
const GOOGLE_CLIENT_ID = (import.meta.env.VITE_GOOGLE_CLIENT_ID || '').trim();

let gisScriptPromise: Promise<void> | null = null;

function loadGoogleIdentityScript(): Promise<void> {
  if (typeof window === 'undefined') {
    return Promise.reject(new Error('Google Sign-In is unavailable in this environment.'));
  }
  if (window.google?.accounts?.id) {
    return Promise.resolve();
  }
  if (gisScriptPromise) {
    return gisScriptPromise;
  }

  gisScriptPromise = new Promise<void>((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[src="${GIS_SCRIPT_SRC}"]`);
    if (existing) {
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener(
        'error',
        () => {
          gisScriptPromise = null;
          reject(new Error('Unable to load Google Sign-In script.'));
        },
        { once: true }
      );
      return;
    }

    const script = document.createElement('script');
    script.src = GIS_SCRIPT_SRC;
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = () => {
      gisScriptPromise = null;
      reject(new Error('Unable to load Google Sign-In script.'));
    };
    document.head.appendChild(script);
  });

  return gisScriptPromise;
}

interface GoogleSignInButtonProps {
  disabled?: boolean;
  onSuccess: (user: AuthUser) => void;
  onError: (message: string) => void;
  onBusyChange?: (busy: boolean) => void;
}

/**
 * Renders Google Identity Services "Continue with Google" using the server-verified
 * ID-token flow. Never stores tokens in localStorage/sessionStorage.
 */
export const GoogleSignInButton: React.FC<GoogleSignInButtonProps> = ({
  disabled = false,
  onSuccess,
  onError,
  onBusyChange,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<'idle' | 'loading' | 'ready' | 'verifying' | 'error'>('idle');
  const [scriptError, setScriptError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const isConfigured =
    Boolean(GOOGLE_CLIENT_ID) && !GOOGLE_CLIENT_ID.toLowerCase().includes('replace-with');

  const onSuccessRef = useRef(onSuccess);
  const onErrorRef = useRef(onError);
  const onBusyChangeRef = useRef(onBusyChange);

  useEffect(() => {
    onSuccessRef.current = onSuccess;
    onErrorRef.current = onError;
    onBusyChangeRef.current = onBusyChange;
  }, [onSuccess, onError, onBusyChange]);

  useEffect(() => {
    if (!isConfigured) return;

    let cancelled = false;
    setStatus('loading');
    setScriptError(null);

    loadGoogleIdentityScript()
      .then(() => {
        if (cancelled) return;
        const gsi = window.google?.accounts?.id;
        const container = containerRef.current;
        if (!gsi || !container) {
          throw new Error('Google Sign-In could not be initialized.');
        }

        container.innerHTML = '';
        gsi.initialize({
          client_id: GOOGLE_CLIENT_ID,
          ux_mode: 'popup',
          auto_select: false,
          cancel_on_tap_outside: true,
          callback: async (response: GoogleCredentialResponse) => {
            if (cancelled) return;
            const credential = (response?.credential || '').trim();
            if (!credential) {
              setStatus('ready');
              onErrorRef.current('Google sign-in was cancelled or returned no credential. Please try again.');
              return;
            }

            setStatus('verifying');
            onBusyChangeRef.current?.(true);
            try {
              const res = await loginWithGoogle(credential);
              if (!cancelled) {
                onSuccessRef.current(res.user);
              }
            } catch (err) {
              if (!cancelled) {
                setStatus('ready');
                onErrorRef.current(
                  err instanceof Error
                    ? err.message
                    : 'Google sign-in failed. Please retry or use email OTP login.'
                );
              }
            } finally {
              if (!cancelled) {
                onBusyChangeRef.current?.(false);
              }
            }
          },
        });

        const targetWidth = Math.min(368, Math.max(240, container.clientWidth || 320));
        gsi.renderButton(container, {
          type: 'standard',
          theme: 'outline',
          size: 'large',
          text: 'continue_with',
          shape: 'rectangular',
          logo_alignment: 'center',
          width: targetWidth,
        });
        setStatus('ready');
      })
      .catch((err) => {
        if (cancelled) return;
        setStatus('error');
        setScriptError(
          err instanceof Error
            ? err.message
            : 'Unable to load Google Sign-In. Please check your connection or use email OTP login.'
        );
      });

    return () => {
      cancelled = true;
    };
  }, [isConfigured, retryTick]);

  if (!isConfigured) {
    return (
      <div className="border border-[#111111]/25 bg-white/60 px-3 py-2.5 text-center space-y-1">
        <p className="font-eyebrow text-[#111111]/70">CONTINUE WITH GOOGLE</p>
        <p className="text-[11.5px] text-[#111111]/60">
          Google Sign-In is awaiting OAuth Client ID configuration. Use email sign-in or OTP below.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      {status === 'verifying' && (
        <div
          role="status"
          className="flex items-center justify-center gap-2 border border-[#111111] bg-[#111111] px-4 py-2.5 text-[12px] font-medium text-[#F3F2EE]"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <span>Verifying your Google account...</span>
        </div>
      )}

      {status === 'error' ? (
        <div className="border border-[#891A20]/50 bg-[#891A20]/5 px-3 py-2.5 text-[12px] text-[#891A20] flex flex-wrap items-center justify-between gap-2">
          <span>{scriptError}</span>
          <button
            type="button"
            onClick={() => setRetryTick((t) => t + 1)}
            className="inline-flex items-center gap-1 border border-[#891A20] px-2.5 py-1 text-[11px] font-medium hover:bg-[#891A20] hover:text-white cursor-pointer"
          >
            <RefreshCw className="h-3 w-3" />
            <span>Retry</span>
          </button>
        </div>
      ) : (
        <div
          className={`relative flex flex-col items-center justify-center min-h-[42px] border border-[#111111]/35 bg-white px-2 py-1 ${
            disabled || status === 'verifying' ? 'opacity-60 pointer-events-none' : ''
          }`}
        >
          {status === 'loading' && (
            <div className="flex items-center gap-2 py-1.5 text-[12px] text-[#111111]/65">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <span>Loading Google Sign-In...</span>
            </div>
          )}
          <div
            ref={containerRef}
            className={`w-full flex justify-center ${status === 'loading' || status === 'verifying' ? 'hidden' : ''}`}
          />
        </div>
      )}

      <p className="text-center text-[10.5px] font-mono text-[#111111]/55">
        Use your @rajalakshmi.edu.in Google account (verified server-side)
      </p>
    </div>
  );
};
