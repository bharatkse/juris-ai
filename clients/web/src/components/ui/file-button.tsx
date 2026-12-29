"use client";

import { useRef, type ReactNode } from "react";

import { Button, type ButtonProps } from "@/components/ui/button";

/**
 * A Button that opens the file picker: one look for every upload action.
 * The input stays in the DOM (hidden, out of the tab order) and carries
 * `inputLabel` so tests and assistive tech can still address it.
 */
export function FileButton({
  onFile,
  inputLabel,
  accept,
  children,
  ...button
}: Omit<ButtonProps, "onClick" | "type"> & {
  onFile: (file: File) => void;
  inputLabel: string;
  accept?: string;
  children: ReactNode;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <Button type="button" {...button} onClick={() => input.current?.click()}>
        {children}
      </Button>
      <input
        ref={input}
        type="file"
        hidden
        tabIndex={-1}
        aria-label={inputLabel}
        accept={accept}
        disabled={button.disabled || button.loading}
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) onFile(file);
        }}
      />
    </>
  );
}
