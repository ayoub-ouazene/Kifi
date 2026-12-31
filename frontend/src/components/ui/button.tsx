import * as React from "react";
import { cn } from "@/lib/utils";

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "ghost" | "danger" | "dark";
  size?: "sm" | "md" | "lg";
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "primary", size = "md", ...props }, ref) => {
    const base =
      "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl font-medium transition-[transform,background-color,border-color,color] duration-150 active:scale-[0.98] disabled:pointer-events-none disabled:opacity-50 cursor-pointer";

    const variants: Record<NonNullable<ButtonProps["variant"]>, string> = {
      primary:
        "bg-accent text-surface hover:bg-accent-hover shadow-[0_1px_0_rgba(255,255,255,0.22)_inset]",
      dark: "bg-ink text-paper hover:bg-[#232926]",
      secondary: "bg-surface-2 text-ink hover:bg-surface-3 border border-line",
      outline: "border border-line-strong bg-transparent text-ink hover:bg-surface-2",
      ghost: "text-ink-muted hover:bg-surface-2 hover:text-ink",
      danger: "bg-crimson text-surface hover:bg-[#842127]",
    };

    const sizes: Record<NonNullable<ButtonProps["size"]>, string> = {
      sm: "h-8 px-3 text-[12.5px]",
      md: "h-10 px-4 text-[13.5px]",
      lg: "h-12 px-6 text-[14.5px]",
    };

    return (
      <button
        ref={ref}
        className={cn(base, variants[variant], sizes[size], className)}
        {...props}
      />
    );
  },
);

Button.displayName = "Button";
