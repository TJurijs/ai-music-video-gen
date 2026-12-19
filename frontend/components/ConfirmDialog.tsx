"use client";
import {
  createContext, useContext, useState, useCallback, useEffect, useRef, type ReactNode,
} from "react";

// In-app overlay replacement for window.confirm(). Returns a Promise<boolean>
// so callsites can `if (await confirm(...)) doIt()` exactly like the native API.
//
// The provider keeps at most one dialog open at a time; resolving it
// (Confirm, Cancel or Esc) closes it.

export type ConfirmOpts = {
  title?: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
};

type Resolver = (v: boolean) => void;
type ConfirmFn = (opts: ConfirmOpts | string) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<(ConfirmOpts & { resolve: Resolver }) | null>(null);

  const confirm: ConfirmFn = useCallback((opts) => {
    const normalized: ConfirmOpts = typeof opts === "string" ? { message: opts } : opts;
    return new Promise<boolean>((resolve) => {
      setState({ ...normalized, resolve });
    });
  }, []);

  const handle = useCallback((ok: boolean) => {
    if (!state) return;
    state.resolve(ok);
    setState(null);
  }, [state]);

  // A native modal keeps keyboard focus and the confirmation above other dialogs.
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!state || !element) return;
    element.showModal();
    return () => element.close();
  }, [state]);

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {state && (
        <dialog ref={dialog}
          onCancel={e => { e.preventDefault(); handle(false); }}
          className="m-auto w-[calc(100%_-_2rem)] max-w-md rounded-xl bg-transparent p-0 text-white backdrop:bg-black/70 backdrop:backdrop-blur-sm"
          onMouseDown={(e) => { if (e.target === e.currentTarget) handle(false); }}
          role="dialog"
          aria-modal="true"
          aria-labelledby={state.title ? "confirm-dialog-title" : undefined}
          aria-describedby="confirm-dialog-message"
        >
          <div
            className="bg-surface-2 border border-white/10 rounded-xl shadow-2xl max-w-md w-full p-5 max-h-[90dvh] overflow-y-auto"
            onMouseDown={(e) => e.stopPropagation()}
          >
            {state.title && (
              <h3 id="confirm-dialog-title" className="text-sm font-semibold mb-2 text-white">{state.title}</h3>
            )}
            <p id="confirm-dialog-message" className="text-sm text-zinc-300 leading-relaxed whitespace-pre-line">
              {state.message}
            </p>
            <div className="flex justify-end gap-2 mt-5">
              <button
                type="button" autoFocus
                onClick={() => handle(false)}
                className="text-xs px-3 py-1.5 bg-surface-3 hover:bg-surface text-zinc-300 hover:text-white border border-white/10 rounded-md transition-colors"
              >
                {state.cancelLabel ?? "Cancel"}
              </button>
              <button
                type="button" onClick={() => handle(true)}
                className={`text-xs px-3 py-1.5 rounded-md font-medium transition-colors ${
                  state.destructive
                    ? "bg-red-500/30 hover:bg-red-500/50 text-red-100 border border-red-500/40"
                    : "bg-accent/30 hover:bg-accent/50 text-accent border border-accent/40"
                }`}
              >
                {state.confirmLabel ?? "Confirm"}
              </button>
            </div>
          </div>
        </dialog>
      )}
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx) {
    throw new Error("useConfirm must be used inside <ConfirmProvider>");
  }
  return ctx;
}
