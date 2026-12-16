import React, { useEffect } from 'react';
import { X } from 'lucide-react';

interface ConfirmDialogProps {
  isOpen: boolean;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  variant?: 'primary' | 'danger';
  loading?: boolean;
  error?: string;
  reasonLabel?: string;
  reasonPlaceholder?: string;
  reasonValue?: string;
  reasonRequired?: boolean;
  onReasonChange?: (val: string) => void;
  onConfirm: () => void;
  onCancel: () => void;
}

export const ConfirmDialog: React.FC<ConfirmDialogProps> = ({
  isOpen,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  variant = 'danger',
  loading = false,
  error = '',
  reasonLabel,
  reasonPlaceholder = 'Enter reason...',
  reasonValue = '',
  reasonRequired = false,
  onReasonChange,
  onConfirm,
  onCancel,
}) => {
  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !loading) {
        onCancel();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, loading, onCancel]);

  if (!isOpen) return null;

  const confirmDisabled =
    loading || (Boolean(reasonLabel) && reasonRequired && reasonValue.trim().length < 3);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-[2px] p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
    >
      <div className="relative w-full max-w-md border border-[#111111] bg-[#F3F2EE] p-6 text-[#111111] shadow-2xl space-y-4">
        <button
          type="button"
          disabled={loading}
          onClick={onCancel}
          aria-label="Close confirmation dialog"
          className="absolute right-4 top-4 border border-[#111111]/30 p-1 hover:border-[#111111] hover:bg-[#111111] hover:text-[#F3F2EE] cursor-pointer disabled:opacity-40"
        >
          <X className="h-3.5 w-3.5" />
        </button>

        <div className="pr-6">
          <p className="font-eyebrow text-[#891A20]">CONFIRMATION REQUIRED</p>
          <h3
            id="confirm-dialog-title"
            className="mt-1 font-serif-display text-[26px] uppercase leading-tight"
          >
            {title}
          </h3>
        </div>

        <p className="text-[13px] leading-relaxed text-[#111111]/85 whitespace-pre-line">
          {description}
        </p>

        {reasonLabel && onReasonChange && (
          <div>
            <label className="block font-eyebrow text-[#111111]/70 mb-1">
              {reasonLabel} {reasonRequired ? '*' : ''}
            </label>
            <textarea
              rows={2}
              value={reasonValue}
              disabled={loading}
              onChange={(e) => onReasonChange(e.target.value)}
              placeholder={reasonPlaceholder}
              className="w-full border border-[#111111]/40 bg-white px-3 py-2 text-[12.5px] focus:border-[#111111] focus:outline-none disabled:opacity-60"
            />
          </div>
        )}

        {error && (
          <p className="border border-[#891A20] bg-[#891A20]/10 px-3 py-2 text-[12px] text-[#891A20]">
            {error}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-[#111111]/20 pt-4">
          <button
            type="button"
            disabled={loading}
            onClick={onCancel}
            className="border border-[#111111]/45 px-4 py-2 text-[12px] font-medium hover:border-[#111111] cursor-pointer disabled:opacity-50"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            disabled={confirmDisabled}
            onClick={onConfirm}
            className={`px-4 py-2 text-[12px] font-medium uppercase tracking-wider text-[#F3F2EE] cursor-pointer disabled:opacity-50 transition-colors ${
              variant === 'danger'
                ? 'bg-[#891A20] hover:bg-[#111111]'
                : 'bg-[#111111] hover:bg-[#891A20]'
            }`}
          >
            {loading ? 'Processing...' : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};