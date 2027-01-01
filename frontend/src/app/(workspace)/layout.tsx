import type { ReactNode } from "react";
import { WorkspaceProvider } from "@/lib/store";
import { AppShell } from "@/components/workspace/app-shell";

export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  return (
    <WorkspaceProvider>
      <AppShell>{children}</AppShell>
    </WorkspaceProvider>
  );
}
