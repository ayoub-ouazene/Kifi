"use client";

import { createContext, useContext, useState, useCallback, type ReactNode } from "react";
import { MotionConfig, AnimatePresence, motion } from "framer-motion";
import { CheckCircle2, AlertTriangle, Info, X } from "lucide-react";

type ToastVariant = "success" | "warning" | "info" | "error";

interface ToastItem {
  id: string;
  title: string;
  description?: string;
  variant: ToastVariant;
}

interface ToastContextValue {
  notify: (toast: Omit<ToastItem, "id">) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error("useToast must be used within Providers");
  }
  return ctx;
}

export function Providers({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const notify = useCallback((toast: Omit<ToastItem, "id">) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((prev) => [...prev.slice(-3), { ...toast, id }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 3800);
  }, []);

  return (
    <MotionConfig reducedMotion="user">
      <ToastContext.Provider value={{ notify }}>
        {children}
        <div
          aria-live="polite"
          className="fixed bottom-4 right-4 z-[80] flex w-[calc(100vw-2rem)] max-w-sm flex-col gap-2 pointer-events-none"
        >
          <AnimatePresence initial={false}>
            {toasts.map((toast) => (
              <motion.div
                key={toast.id}
                layout
                initial={{ opacity: 0, y: 14, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: 8, scale: 0.96 }}
                transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                className="pointer-events-auto flex items-start gap-3 rounded-xl border border-line-strong bg-surface px-3.5 py-3 shadow-[0_8px_30px_rgba(20,24,22,0.08)]"
              >
                {toast.variant === "success" && (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-sage" />
                )}
                {toast.variant === "warning" && (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-brass" />
                )}
                {toast.variant === "error" && (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-crimson" />
                )}
                {toast.variant === "info" && (
                  <Info className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
                )}
                <div className="min-w-0 flex-1">
                  <p dir="auto" className="text-[13px] font-semibold text-ink">{toast.title}</p>
                  {toast.description && (
                    <p className="mt-0.5 text-[12px] leading-relaxed text-ink-muted" dir="auto">
                      {toast.description}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => dismiss(toast.id)}
                  className="rounded-md p-0.5 text-ink-subtle transition-colors hover:bg-surface-2 hover:text-ink"
                  aria-label="Dismiss notification"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      </ToastContext.Provider>
    </MotionConfig>
  );
}
