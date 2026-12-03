"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { useCreateProject } from "@/features/projects/queries";

export function ProjectCreateDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const create = useCreateProject();
  const router = useRouter();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [instructions, setInstructions] = useState("");

  if (!open) return null;

  return (
    <dialog
      open
      className="z-[60] m-auto w-[min(92vw,480px)] rounded-lg border border-border bg-surface p-5 text-foreground backdrop:bg-foreground/55"
      onClose={() => onOpenChange(false)}
    >
      <h2 className="text-lg font-semibold">New project</h2>
      <form
        className="mt-4 space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void create
            .mutateAsync({ name, description, instructions })
            .then((project) => {
              onOpenChange(false);
              setName("");
              setDescription("");
              setInstructions("");
              router.push(`/projects/${project.id}`);
            })
            .catch((error: unknown) =>
              toast.error(
                error instanceof Error
                  ? error.message
                  : "Could not create project.",
              ),
            );
        }}
      >
        <Input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Name"
          aria-label="Project name"
          required
        />
        <Textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          placeholder="Description"
          aria-label="Project description"
          rows={3}
        />
        <Textarea
          value={instructions}
          onChange={(event) => setInstructions(event.target.value)}
          placeholder="Instructions for chats in this project"
          aria-label="Project instructions"
          rows={4}
        />
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            onClick={() => onOpenChange(false)}
          >
            Cancel
          </Button>
          <Button type="submit" loading={create.isPending}>
            Create
          </Button>
        </div>
      </form>
    </dialog>
  );
}
