// Shared modal behaviour for every role="dialog" surface in the panel:
// Escape closes the topmost dialog only, Tab is trapped inside it, focus
// moves into the dialog on open and returns to the opener on close.
// Nested dialogs (e.g. an InfoButton inside the stock Detail sheet, or a
// condition editor inside the filter sheet) form a stack; only the last
// one mounted handles keys, so one Escape never closes two layers.
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** Pure trap arithmetic (unit-tested): index Tab should move to, or null
 *  to let the browser handle it (focus already inside, not at an edge). */
export function trapTargetIndex(
  count: number,
  current: number,
  shiftKey: boolean,
): number | null {
  if (count <= 0) return null;
  if (current < 0) return shiftKey ? count - 1 : 0;
  if (shiftKey && current === 0) return count - 1;
  if (!shiftKey && current === count - 1) return 0;
  return null;
}

interface DialogEntry {
  close: () => void;
}
const stack: DialogEntry[] = [];

/**
 * Attach to the dialog container element. `onClose` is read through a ref
 * so callers may pass a fresh closure every render without re-running
 * the focus effect.
 */
export function useDialog<T extends HTMLElement>(
  onClose: () => void,
): RefObject<T | null> {
  const ref = useRef<T | null>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const entry: DialogEntry = { close: () => closeRef.current() };
    stack.push(entry);
    const previouslyFocused =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const container = ref.current;
    if (container && !container.contains(document.activeElement)) {
      const first = container.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? container).focus();
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (stack[stack.length - 1] !== entry) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        entry.close();
        return;
      }
      if (e.key !== "Tab" || !ref.current) return;
      const items = Array.from(
        ref.current.querySelectorAll<HTMLElement>(FOCUSABLE),
      ).filter((el) => el.getClientRects().length > 0);
      const current = items.indexOf(document.activeElement as HTMLElement);
      const target = trapTargetIndex(items.length, current, e.shiftKey);
      if (target !== null) {
        e.preventDefault();
        items[target]?.focus();
      } else if (items.length === 0) {
        e.preventDefault();
        ref.current.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
      // Restore focus to the opener, unless focus already moved into
      // another (still-open) dialog.
      if (
        previouslyFocused &&
        document.contains(previouslyFocused) &&
        !(document.activeElement instanceof HTMLElement &&
          document.activeElement !== document.body &&
          document.activeElement.closest('[role="dialog"]'))
      ) {
        previouslyFocused.focus();
      }
    };
  }, []);

  return ref;
}

/** Circled-i button: explanations/remarks live behind it, not on screen.
 *  Single implementation shared by App and pattern-scan. */
export function InfoButton({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-label={`說明：${title}`}
        aria-haspopup="dialog"
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
        className="relative inline-flex h-6 w-6 min-h-6 shrink-0 items-center justify-center rounded-full border border-[var(--border)] bg-white align-middle text-[13px] font-bold leading-none text-[var(--dim)] after:absolute after:-inset-2 after:content-['']"
      >
        i
      </button>
      {open && <InfoDialog title={title} onClose={() => setOpen(false)}>{children}</InfoDialog>}
    </>
  );
}

function InfoDialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useDialog<HTMLDivElement>(onClose);
  return (
    <div
      ref={ref}
      tabIndex={-1}
      className="fixed inset-0 z-50 outline-none"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div className="absolute inset-0 bg-black/35" onClick={onClose} />
      <div className="absolute inset-x-4 bottom-6 mx-auto max-w-md rounded-2xl bg-white p-4 pb-safe shadow-2xl sm:bottom-auto sm:top-1/3">
        <div className="flex items-start justify-between gap-3">
          <h3 className="font-extrabold">{title}</h3>
          <button
            type="button"
            aria-label={`關閉說明：${title}`}
            onClick={onClose}
            className="min-h-9 min-w-9 shrink-0 rounded-full border border-[var(--border)]"
          >
            ✕
          </button>
        </div>
        <div className="mt-2 max-h-[60dvh] space-y-2 overflow-y-auto text-[13.5px] leading-relaxed text-[var(--dim)]">
          {children}
        </div>
      </div>
    </div>
  );
}

/** Modal shell for inline dialogs: backdrop + Escape/focus trap via
 *  useDialog. Children render the sheet itself. */
export function Modal({
  label,
  onClose,
  className = "fixed inset-0 z-50",
  backdrop = true,
  children,
}: {
  label: string;
  onClose: () => void;
  className?: string;
  backdrop?: boolean;
  children: ReactNode;
}) {
  const ref = useDialog<HTMLDivElement>(onClose);
  return (
    <div
      ref={ref}
      tabIndex={-1}
      className={`${className} outline-none`}
      role="dialog"
      aria-modal="true"
      aria-label={label}
    >
      {backdrop && (
        <div className="absolute inset-0 bg-black/35" onClick={onClose} />
      )}
      {children}
    </div>
  );
}
