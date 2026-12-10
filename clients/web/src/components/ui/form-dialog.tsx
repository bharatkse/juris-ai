"use client";

import type { ReactNode } from "react";

import { Modal } from "@/components/ui/modal";

/**
 * Modal dialog for small forms (rename, move, new project): the shared
 * `Modal` shell with a visible title.
 */
export function FormDialog({
  open,
  onOpenChange,
  title,
  className,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** Width override, e.g. `w-[min(92vw,480px)]`. */
  className?: string;
  children: ReactNode;
}) {
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      className={className}
    >
      {children}
    </Modal>
  );
}
