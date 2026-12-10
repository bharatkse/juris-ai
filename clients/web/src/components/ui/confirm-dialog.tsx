"use client";

import { useId } from "react";
import { TriangleAlert, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Modal } from "@/components/ui/modal";
import { ICON_SIZES, ICON_STROKE } from "@/config/navigation";

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  onConfirm,
  loading = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel: string;
  onConfirm: () => void;
  loading?: boolean;
}) {
  const descriptionId = useId();
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      describedBy={descriptionId}
      dismissible={!loading}
      className="w-[min(92vw,440px)]"
      bodyClassName="p-6"
      header={(titleId) => (
        <>
          <div className="flex items-start justify-between gap-4">
            <span className="grid size-10 shrink-0 place-items-center rounded-full bg-danger/15 text-danger">
              <TriangleAlert
                className={ICON_SIZES.empty}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="-mr-2 -mt-2"
              aria-label="Close dialog"
              disabled={loading}
              onClick={() => onOpenChange(false)}
            >
              <X
                className={ICON_SIZES.inline}
                strokeWidth={ICON_STROKE}
                aria-hidden="true"
              />
            </Button>
          </div>
          <h2
            id={titleId}
            className="mt-5 text-h2 font-semibold"
          >
            {title}
          </h2>
        </>
      )}
    >
      <p
        id={descriptionId}
        className="mt-2 text-body leading-6 text-muted-foreground"
      >
        {description}
      </p>
      <div className="mt-6 flex justify-end gap-3">
        <Button
          type="button"
          variant="outline"
          autoFocus
          disabled={loading}
          onClick={() => onOpenChange(false)}
        >
          Cancel
        </Button>
        <Button
          type="button"
          variant="destructive"
          loading={loading}
          onClick={onConfirm}
        >
          {confirmLabel}
        </Button>
      </div>
    </Modal>
  );
}
