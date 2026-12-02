import { useId } from 'react';
import StudioDialog from './StudioDialog';

export default function ConfirmDialog({ open, title, description, confirmLabel, pendingLabel, pending, error, onClose, onConfirm }: {
  open: boolean;
  title: string;
  description?: string;
  confirmLabel: string;
  pendingLabel?: string;
  pending?: boolean;
  error?: string;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const id = useId();
  return <StudioDialog open={open} labelledBy={id} describedBy={description ? id + '-description' : undefined}
    locked={pending} onClose={onClose}>
    <div className="dialog-panel">
      <h2 id={id}>{title}</h2>
      {description && <p id={id + '-description'}>{description}</p>}
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="button-row">
        <button className="btn-secondary" type="button" autoFocus disabled={pending} onClick={onClose}>取消</button>
        <button className="btn-danger" type="button" disabled={pending} onClick={onConfirm}>
          {pending ? pendingLabel ?? '正在提交…' : confirmLabel}
        </button>
      </div>
    </div>
  </StudioDialog>;
}
