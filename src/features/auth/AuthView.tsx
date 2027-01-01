import React, { useEffect, useMemo, useState } from 'react';
import { Check, Circle, Eye, EyeOff, MailCheck, X } from 'lucide-react';
import type { AuthUser } from '../../types/api';
import {
  confirmPasswordResetToken,
  loginUser,
  requestPasswordResetLink,
  resetPassword,
  sendOtp,
  signupUser,
  verifyOtp,
} from '../../lib/api-client';
import { GoogleSignInButton } from '../../components/GoogleSignInButton';

interface AuthViewProps {
  initialResetToken?: string | null;
  onResetTokenCleared?: () => void;
  onSuccess: (user: AuthUser) => void;
  onClose: () => void;
}

type AuthMode = 'login' | 'signup' | 'verify-otp' | 'forgot' | 'reset-confirm' | 'reset-token';

function evaluatePassword(pw: string) {
  const checks = [
    { id: 'len', label: 'At least 8 characters', ok: pw.length >= 8 },
    { id: 'upper', label: 'One uppercase letter (A–Z)', ok: /[A-Z]/.test(pw) },
    { id: 'lower', label: 'One lowercase letter (a–z)', ok: /[a-z]/.test(pw) },
    { id: 'digit', label: 'One number (0–9)', ok: /\d/.test(pw) },
    { id: 'special', label: 'One special character (!@#$...)', ok: /[^A-Za-z0-9]/.test(pw) },
  ];
  const score = checks.filter((c) => c.ok).length;
  let strength: 'Weak' | 'Fair' | 'Good' | 'Strong' = 'Weak';
  if (score === 5 && pw.length >= 10) strength = 'Strong';
  else if (score >= 4) strength = 'Good';
  else if (score >= 2) strength = 'Fair';
  return { checks, score, strength, allValid: score === 5 };
}

function formatMMSS(totalSeconds: number): string {
  const safe = Math.max(0, totalSeconds);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export const AuthView: React.FC<AuthViewProps> = ({
  initialResetToken,
  onResetTokenCleared,
  onSuccess,
  onClose,
}) => {
  const [mode, setMode] = useState<AuthMode>(initialResetToken ? 'reset-token' : 'login');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [otpCode, setOtpCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [resetToken, setResetToken] = useState(initialResetToken || '');
  const [otpSecondsLeft, setOtpSecondsLeft] = useState(0);
  const [resendCooldownLeft, setResendCooldownLeft] = useState(0);
  const [otpSent, setOtpSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    if (initialResetToken) {
      setResetToken(initialResetToken);
      setMode('reset-token');
      setNotice('Enter a new strong password to complete your reset.');
    }
  }, [initialResetToken]);

  useEffect(() => {
    if (!otpSent || (mode !== 'verify-otp' && mode !== 'reset-confirm')) return;
    const id = window.setInterval(() => {
      setOtpSecondsLeft((prev) => (prev > 0 ? prev - 1 : 0));
      setResendCooldownLeft((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(id);
  }, [mode, otpSent]);

  const activePasswordValue = mode === 'signup' ? password : newPassword;
  const pwEval = useMemo(() => evaluatePassword(activePasswordValue), [activePasswordValue]);
  const passwordsMatch =
    confirmPassword.length > 0 && activePasswordValue === confirmPassword;

  const clearMessages = () => {
    setNotice('');
    setError('');
  };

  const startOtpTimers = (expiresIn = 300, cooldown = 45) => {
    setOtpSent(true);
    setOtpSecondsLeft(expiresIn);
    setResendCooldownLeft(cooldown);
  };

  const clearOtpTimers = () => {
    setOtpSent(false);
    setOtpSecondsLeft(0);
    setResendCooldownLeft(0);
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();
    setBusy(true);
    try {
      const res = await loginUser(email, password);
      onSuccess(res.user);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Sign in failed.';
      setError(msg);
      if (msg.toLowerCase().includes('verify your email')) {
        clearOtpTimers();
        setMode('verify-otp');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSignup = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();
    if (!pwEval.allValid) {
      setError('Please satisfy all password security requirements below.');
      return;
    }
    if (password !== confirmPassword) {
      setError('Password and Confirm Password do not match.');
      return;
    }
    setBusy(true);
    try {
      const res = await signupUser({ full_name: fullName, email, phone, password });
      setNotice(res.detail);
      setOtpCode('');
      startOtpTimers(res.expires_in_seconds ?? 300, res.resend_cooldown_seconds ?? 45);
      setMode('verify-otp');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not sign up.');
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (otpSent && otpSecondsLeft <= 0) {
      setError('OTP EXPIRED. Please request a fresh verification code.');
      return;
    }
    clearMessages();
    setBusy(true);
    try {
      const res = await verifyOtp(email, otpCode, 'SIGNUP_VERIFY');
      onSuccess(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid or expired OTP.');
    } finally {
      setBusy(false);
    }
  };

  const handleResendOtp = async (purpose: 'SIGNUP_VERIFY' | 'PASSWORD_RESET') => {
    clearMessages();
    setBusy(true);
    try {
      const res = await sendOtp(email, purpose);
      setNotice(res.detail);
      setOtpCode('');
      startOtpTimers(res.expires_in_seconds ?? 300, res.resend_cooldown_seconds ?? 45);
      if (purpose === 'PASSWORD_RESET') setMode('reset-confirm');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send OTP.');
    } finally {
      setBusy(false);
    }
  };

  const handleRequestResetLink = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();
    setBusy(true);
    try {
      const res = await requestPasswordResetLink(email);
      setNotice(res.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not initiate password reset.');
    } finally {
      setBusy(false);
    }
  };

  const handleResetConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();
    if (otpSent && otpSecondsLeft <= 0) {
      setError('OTP EXPIRED. Request a new reset code before continuing.');
      return;
    }
    if (!pwEval.allValid) {
      setError('Please satisfy all password security requirements.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const res = await resetPassword(email, otpCode, newPassword);
      setNotice(res.detail);
      clearOtpTimers();
      setMode('login');
      setOtpCode('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Password reset failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleResetTokenSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    clearMessages();
    if (!pwEval.allValid) {
      setError('Please satisfy all password security requirements.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const res = await confirmPasswordResetToken(resetToken, newPassword, confirmPassword);
      setNotice(res.detail);
      setResetToken('');
      setNewPassword('');
      setConfirmPassword('');
      onResetTokenCleared?.();
      setMode('login');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid or expired password reset link.');
    } finally {
      setBusy(false);
    }
  };

  const renderStrengthChecklist = () => (
    <div id="auth-password-strength" className="border border-[#111111]/25 bg-white/80 p-3 space-y-2 text-[11.5px]">
      <div className="flex items-center justify-between">
        <span className="font-eyebrow text-[#111111]/65">PASSWORD STRENGTH</span>
        <span
          className={`font-mono font-semibold uppercase ${
            pwEval.strength === 'Strong'
              ? 'text-emerald-700'
              : pwEval.strength === 'Good'
                ? 'text-[#111111]'
                : pwEval.strength === 'Fair'
                  ? 'text-amber-700'
                  : 'text-[#891A20]'
          }`}
        >
          {pwEval.strength}
        </span>
      </div>
      <div className="grid grid-cols-4 gap-1 h-1.5">
        {[1, 2, 3, 4].map((step) => {
          const filled =
            (pwEval.strength === 'Weak' && step === 1 && activePasswordValue.length > 0) ||
            (pwEval.strength === 'Fair' && step <= 2) ||
            (pwEval.strength === 'Good' && step <= 3) ||
            pwEval.strength === 'Strong';
          return (
            <div
              key={step}
              className={
                filled
                  ? pwEval.strength === 'Strong'
                    ? 'bg-emerald-700'
                    : pwEval.strength === 'Good'
                      ? 'bg-[#111111]'
                      : pwEval.strength === 'Fair'
                        ? 'bg-amber-600'
                        : 'bg-[#891A20]'
                  : 'bg-[#111111]/15'
              }
            />
          );
        })}
      </div>
      <ul className="space-y-1 pt-1">
        {pwEval.checks.map((c) => (
          <li
            key={c.id}
            className={`flex items-center gap-1.5 ${
              c.ok ? 'text-emerald-800 font-medium' : 'text-[#111111]/60'
            }`}
          >
            {c.ok ? <Check className="h-3 w-3 shrink-0" /> : <Circle className="h-2.5 w-2.5 shrink-0" />}
            <span>{c.label}</span>
          </li>
        ))}
      </ul>
    </div>
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 backdrop-blur-[2px] p-4 overflow-y-auto">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-modal-heading"
        className="relative my-auto w-full max-w-md border border-[#111111] bg-[#F3F2EE] p-6 sm:p-8 text-[#111111] shadow-2xl"
      >
        <button
          type="button"
          onClick={() => {
            onResetTokenCleared?.();
            onClose();
          }}
          aria-label="Close authentication modal"
          className="absolute right-4 top-4 border border-[#111111]/30 p-1.5 hover:border-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>

        <p className="font-eyebrow text-[#891A20]">FILM FEST 2027 · ACCOUNT ACCESS</p>
        <h2 id="auth-modal-heading" className="mt-1 font-serif-display text-[32px] uppercase leading-none">
          {mode === 'login' && 'SIGN IN'}
          {mode === 'signup' && 'CREATE ACCOUNT'}
          {mode === 'verify-otp' && 'VERIFY EMAIL OTP'}
          {mode === 'forgot' && 'RESET PASSWORD'}
          {mode === 'reset-confirm' && 'ENTER RESET CODE'}
          {mode === 'reset-token' && 'SET NEW PASSWORD'}
        </h2>

        {(mode === 'login' || mode === 'signup') && (
          <div className="mt-4 grid grid-cols-2 border border-[#111111]">
            <button
              type="button"
              onClick={() => {
                clearMessages();
                setMode('login');
              }}
              className={`py-2 font-eyebrow cursor-pointer ${
                mode === 'login' ? 'bg-[#111111] text-[#F3F2EE]' : 'hover:bg-[#111111]/5'
              }`}
            >
              SIGN IN
            </button>
            <button
              type="button"
              onClick={() => {
                clearMessages();
                setMode('signup');
              }}
              className={`border-l border-[#111111] py-2 font-eyebrow cursor-pointer ${
                mode === 'signup' ? 'bg-[#111111] text-[#F3F2EE]' : 'hover:bg-[#111111]/5'
              }`}
            >
              SIGN UP
            </button>
          </div>
        )}

        {notice && (
          <p className="mt-4 flex items-start gap-2 border border-[#111111]/35 bg-white/70 px-3 py-2 text-[12px]">
            <MailCheck className="h-4 w-4 text-[#891A20] shrink-0 mt-0.5" />
            <span>{notice}</span>
          </p>
        )}

        {error && (
          <p
            id="auth-form-error"
            role="alert"
            className="mt-4 border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]"
          >
            {error}
          </p>
        )}

        {mode === 'login' && (
          <div className="mt-5 space-y-4">
            <GoogleSignInButton
              disabled={busy}
              onBusyChange={setBusy}
              onSuccess={(user) => {
                clearMessages();
                onSuccess(user);
              }}
              onError={(message) => {
                setNotice('');
                setError(message);
              }}
            />

            <div className="relative flex items-center py-0.5">
              <div className="flex-grow border-t border-[#111111]/20" />
              <span className="mx-3 shrink-0 font-eyebrow text-[10px] text-[#111111]/50">
                OR CONTINUE WITH EMAIL
              </span>
              <div className="flex-grow border-t border-[#111111]/20" />
            </div>

            <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label htmlFor="auth-login-email" className="block font-eyebrow text-[#111111]/70 mb-1">EMAIL</label>
              <input
                id="auth-login-email"
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-describedby={error ? 'auth-form-error' : undefined}
                placeholder="you@college.edu"
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
              />
            </div>
            <div>
              <label htmlFor="auth-login-password" className="block font-eyebrow text-[#111111]/70 mb-1">PASSWORD</label>
              <div className="relative">
                <input
                  id="auth-login-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-describedby={error ? 'auth-form-error' : undefined}
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
            <div className="flex items-center justify-between text-[11.5px]">
              <button
                type="button"
                onClick={() => {
                  clearMessages();
                  setMode('forgot');
                }}
                className="underline underline-offset-4 text-[#111111]/70 hover:text-[#111111] cursor-pointer"
              >
                Forgot password?
              </button>
              <button
                type="button"
                onClick={() => {
                  clearMessages();
                  clearOtpTimers();
                  setMode('verify-otp');
                }}
                className="underline underline-offset-4 text-[#111111]/70 hover:text-[#111111] cursor-pointer"
              >
                Have an OTP code?
              </button>
            </div>
            <button
              type="submit"
              disabled={busy}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {busy ? 'Signing in...' : 'Sign In'}
            </button>
          </form>
          </div>
        )}

        {mode === 'signup' && (
          <form onSubmit={handleSignup} className="mt-5 space-y-3.5">
            <div>
              <label htmlFor="auth-signup-name" className="block font-eyebrow text-[#111111]/70 mb-1">FULL NAME *</label>
              <input
                id="auth-signup-name"
                name="full_name"
                type="text"
                autoComplete="name"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
              />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label htmlFor="auth-signup-email" className="block font-eyebrow text-[#111111]/70 mb-1">EMAIL *</label>
                <input
                  id="auth-signup-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                />
              </div>
              <div>
                <label htmlFor="auth-signup-phone" className="block font-eyebrow text-[#111111]/70 mb-1">PHONE</label>
                <input
                  id="auth-signup-phone"
                  name="phone"
                  type="tel"
                  autoComplete="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="98XXXXXXXX"
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
                />
              </div>
            </div>
            <div>
              <label htmlFor="auth-signup-password" className="block font-eyebrow text-[#111111]/70 mb-1">PASSWORD *</label>
              <div className="relative">
                <input
                  id="auth-signup-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-describedby="auth-password-strength"
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
            {renderStrengthChecklist()}
            <div>
              <label htmlFor="auth-signup-confirm-password" className="block font-eyebrow text-[#111111]/70 mb-1">CONFIRM PASSWORD *</label>
              <div className="relative">
                <input
                  id="auth-signup-confirm-password"
                  name="confirm_password"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  aria-invalid={confirmPassword.length > 0 && !passwordsMatch}
                  aria-describedby={confirmPassword.length > 0 ? 'auth-signup-confirm-msg' : undefined}
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label={showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showConfirmPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {confirmPassword.length > 0 && (
                <p
                  id="auth-signup-confirm-msg"
                  className={`mt-1 text-[11px] font-medium ${
                    passwordsMatch ? 'text-emerald-800' : 'text-[#891A20]'
                  }`}
                >
                  {passwordsMatch ? 'Passwords match.' : 'Passwords do not match.'}
                </p>
              )}
            </div>
            <button
              type="submit"
              disabled={busy}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {busy ? 'Creating Account...' : 'Create Account & Send OTP'}
            </button>
          </form>
        )}

        {mode === 'verify-otp' && (
          <form onSubmit={handleVerifyOtp} className="mt-5 space-y-4">
            <div className="flex items-center justify-between border border-[#111111]/30 bg-white px-3 py-2">
              <span className="font-eyebrow text-[#111111]/65">CODE EXPIRY</span>
              {!otpSent ? (
                <span className="font-mono text-[11px] font-medium text-[#111111]/60">
                  NOT SENT YET
                </span>
              ) : otpSecondsLeft > 0 ? (
                <span className="font-mono text-[13px] font-semibold text-[#111111]">
                  {formatMMSS(otpSecondsLeft)}
                </span>
              ) : (
                <span className="font-mono text-[12px] font-semibold text-[#891A20]">
                  OTP EXPIRED
                </span>
              )}
            </div>
            <div>
              <label htmlFor="auth-verify-email" className="block font-eyebrow text-[#111111]/70 mb-1">EMAIL</label>
              <input
                id="auth-verify-email"
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-describedby={error ? 'auth-form-error' : undefined}
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
              />
            </div>
            <div>
              <label htmlFor="auth-verify-otp" className="block font-eyebrow text-[#111111]/70 mb-1">6-DIGIT OTP CODE</label>
              <input
                id="auth-verify-otp"
                name="otp"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                maxLength={6}
                minLength={6}
                disabled={otpSent && otpSecondsLeft <= 0}
                value={otpCode}
                onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ''))}
                aria-describedby={error ? 'auth-form-error' : undefined}
                placeholder="000000"
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 font-mono text-[16px] tracking-[0.35em] text-center disabled:opacity-50"
              />
            </div>
            <div className="flex items-center justify-between text-[11.5px]">
              <button
                type="button"
                disabled={busy || !email || (otpSent && resendCooldownLeft > 0)}
                onClick={() => handleResendOtp('SIGNUP_VERIFY')}
                className="underline underline-offset-4 text-[#111111]/75 hover:text-[#111111] cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
              >
                {otpSent && resendCooldownLeft > 0
                  ? `Resend OTP (${resendCooldownLeft}s)`
                  : otpSent
                    ? 'Resend OTP'
                    : 'Send OTP'}
              </button>
              <button
                type="button"
                onClick={() => {
                  clearMessages();
                  clearOtpTimers();
                  setMode('login');
                }}
                className="underline underline-offset-4 text-[#111111]/75 hover:text-[#111111] cursor-pointer"
              >
                Back to Sign In
              </button>
            </div>
            <button
              type="submit"
              disabled={busy || (otpSent && otpSecondsLeft <= 0)}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {otpSent && otpSecondsLeft <= 0
                ? 'OTP EXPIRED — Resend Required'
                : busy
                  ? 'Verifying...'
                  : 'Verify Email & Continue'}
            </button>
          </form>
        )}

        {mode === 'forgot' && (
          <form onSubmit={handleRequestResetLink} className="mt-5 space-y-4">
            <p className="text-[12.5px] text-[#111111]/75 leading-relaxed">
              Enter your registered email address and we will send a single-use password reset link
              via Brevo.
            </p>
            <div>
              <label htmlFor="auth-forgot-email" className="block font-eyebrow text-[#111111]/70 mb-1">REGISTERED EMAIL</label>
              <input
                id="auth-forgot-email"
                name="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-describedby={error ? 'auth-form-error' : undefined}
                placeholder="you@college.edu"
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[13px]"
              />
            </div>
            <button
              type="submit"
              disabled={busy || !email}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {busy ? 'Sending Reset Link...' : 'Send Password Reset Link'}
            </button>
            <div className="flex items-center justify-between text-[11.5px] pt-1">
              <button
                type="button"
                disabled={busy || !email}
                onClick={() => handleResendOtp('PASSWORD_RESET')}
                className="underline underline-offset-4 text-[#111111]/70 hover:text-[#111111] cursor-pointer disabled:opacity-45"
              >
                Use 6-digit reset OTP instead
              </button>
              <button
                type="button"
                onClick={() => {
                  clearMessages();
                  setMode('login');
                }}
                className="underline underline-offset-4 text-[#111111]/70 hover:text-[#111111] cursor-pointer"
              >
                Back to Sign In
              </button>
            </div>
          </form>
        )}

        {mode === 'reset-confirm' && (
          <form onSubmit={handleResetConfirm} className="mt-5 space-y-4">
            <div className="flex items-center justify-between border border-[#111111]/30 bg-white px-3 py-2">
              <span className="font-eyebrow text-[#111111]/65">RESET OTP EXPIRY</span>
              {!otpSent ? (
                <span className="font-mono text-[11px] font-medium text-[#111111]/60">
                  NOT SENT YET
                </span>
              ) : otpSecondsLeft > 0 ? (
                <span className="font-mono text-[13px] font-semibold text-[#111111]">
                  {formatMMSS(otpSecondsLeft)}
                </span>
              ) : (
                <span className="font-mono text-[12px] font-semibold text-[#891A20]">
                  OTP EXPIRED
                </span>
              )}
            </div>
            <div>
              <label htmlFor="auth-reset-otp" className="block font-eyebrow text-[#111111]/70 mb-1">6-DIGIT RESET OTP</label>
              <input
                id="auth-reset-otp"
                name="otp"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                maxLength={6}
                minLength={6}
                disabled={otpSent && otpSecondsLeft <= 0}
                value={otpCode}
                onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ''))}
                aria-describedby={error ? 'auth-form-error' : undefined}
                className="w-full border border-[#111111]/40 bg-white px-3 py-2 font-mono text-[15px] tracking-[0.3em] text-center disabled:opacity-50"
              />
            </div>
            <div>
              <label htmlFor="auth-reset-password" className="block font-eyebrow text-[#111111]/70 mb-1">NEW PASSWORD</label>
              <div className="relative">
                <input
                  id="auth-reset-password"
                  name="new_password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  aria-describedby="auth-password-strength"
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide new password' : 'Show new password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
            {renderStrengthChecklist()}
            <div>
              <label htmlFor="auth-reset-confirm-password" className="block font-eyebrow text-[#111111]/70 mb-1">CONFIRM NEW PASSWORD</label>
              <div className="relative">
                <input
                  id="auth-reset-confirm-password"
                  name="confirm_password"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  aria-invalid={confirmPassword.length > 0 && !passwordsMatch}
                  aria-describedby={confirmPassword.length > 0 ? 'auth-reset-confirm-msg' : undefined}
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label={showConfirmPassword ? 'Hide confirm new password' : 'Show confirm new password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showConfirmPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {confirmPassword.length > 0 && (
                <p
                  id="auth-reset-confirm-msg"
                  className={`mt-1 text-[11px] font-medium ${
                    passwordsMatch ? 'text-emerald-800' : 'text-[#891A20]'
                  }`}
                >
                  {passwordsMatch ? 'Passwords match.' : 'Passwords do not match.'}
                </p>
              )}
            </div>
            <div className="flex items-center justify-between text-[11.5px]">
              <button
                type="button"
                disabled={busy || !email || (otpSent && resendCooldownLeft > 0)}
                onClick={() => handleResendOtp('PASSWORD_RESET')}
                className="underline underline-offset-4 text-[#111111]/75 hover:text-[#111111] cursor-pointer disabled:opacity-45"
              >
                {otpSent && resendCooldownLeft > 0
                  ? `Resend OTP (${resendCooldownLeft}s)`
                  : 'Resend Reset OTP'}
              </button>
              <button
                type="button"
                onClick={() => {
                  clearMessages();
                  clearOtpTimers();
                  setMode('login');
                }}
                className="underline underline-offset-4 text-[#111111]/75 hover:text-[#111111] cursor-pointer"
              >
                Back to Sign In
              </button>
            </div>
            <button
              type="submit"
              disabled={busy || (otpSent && otpSecondsLeft <= 0)}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {busy ? 'Updating...' : 'Reset Password'}
            </button>
          </form>
        )}

        {mode === 'reset-token' && (
          <form onSubmit={handleResetTokenSubmit} className="mt-5 space-y-4">
            <div>
              <label htmlFor="auth-token-password" className="block font-eyebrow text-[#111111]/70 mb-1">NEW PASSWORD</label>
              <div className="relative">
                <input
                  id="auth-token-password"
                  name="new_password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  minLength={8}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  aria-describedby="auth-password-strength"
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((v) => !v)}
                  aria-label={showPassword ? 'Hide new password' : 'Show new password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>
            {renderStrengthChecklist()}
            <div>
              <label htmlFor="auth-token-confirm-password" className="block font-eyebrow text-[#111111]/70 mb-1">CONFIRM NEW PASSWORD</label>
              <div className="relative">
                <input
                  id="auth-token-confirm-password"
                  name="confirm_password"
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  required
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  aria-invalid={confirmPassword.length > 0 && !passwordsMatch}
                  aria-describedby={confirmPassword.length > 0 ? 'auth-token-confirm-msg' : undefined}
                  className="w-full border border-[#111111]/40 bg-white px-3 py-2 pr-10 text-[13px]"
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label={showConfirmPassword ? 'Hide confirm new password' : 'Show confirm new password'}
                  className="absolute right-2.5 top-2.5 text-[#111111]/55 hover:text-[#111111] cursor-pointer"
                >
                  {showConfirmPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {confirmPassword.length > 0 && (
                <p
                  id="auth-token-confirm-msg"
                  className={`mt-1 text-[11px] font-medium ${
                    passwordsMatch ? 'text-emerald-800' : 'text-[#891A20]'
                  }`}
                >
                  {passwordsMatch ? 'Passwords match.' : 'Passwords do not match.'}
                </p>
              )}
            </div>
            <button
              type="submit"
              disabled={busy}
              className="w-full bg-[#111111] py-2.5 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] hover:bg-[#891A20] cursor-pointer disabled:opacity-50"
            >
              {busy ? 'Updating Password...' : 'Update Password'}
            </button>
          </form>
        )}
      </div>
    </div>
  );
};
