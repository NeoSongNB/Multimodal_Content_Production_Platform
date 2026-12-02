import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export default function StudioDialog({ open, labelledBy, describedBy, wide, locked, onClose, children }: {
  open: boolean;
  labelledBy: string;
  describedBy?: string;
  wide?: boolean;
  locked?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const backdropPressed = useRef(false);

  useLayoutEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      element.showModal();
    }
    if (!open && element.open) element.close();
    return () => {
      if (!element.open) return;
      element.close();
      opener.current?.focus({ preventScroll: true });
    };
  }, [open]);

  return createPortal(
    <dialog ref={dialog} className={'studio-modal' + (wide ? ' studio-modal-wide' : '')}
      aria-labelledby={labelledBy} aria-describedby={describedBy}
      onCancel={event => { event.preventDefault(); if (!locked) onClose(); }}
      onPointerDown={event => { backdropPressed.current = event.target === event.currentTarget; }}
      onClick={event => {
        if (!locked && backdropPressed.current && event.target === event.currentTarget) onClose();
        backdropPressed.current = false;
      }}>
      <div className="studio-modal-panel">{children}</div>
    </dialog>, document.body,
  );
}
