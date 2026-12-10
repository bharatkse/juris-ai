import { describe, expect, it } from "vitest";

import tokens from "../../docs/design/tokens.json";
import { cn } from "@/lib/utils";
import { FONT_SIZE_TOKENS } from "./typography";

describe("typography tokens", () => {
  it("lists every type token from tokens.json", () => {
    expect([...FONT_SIZE_TOKENS].sort()).toEqual(
      Object.keys(tokens.type).sort(),
    );
  });

  it("lets cn() keep a size token next to a colour", () => {
    expect(cn("text-body", "text-muted-foreground")).toBe(
      "text-body text-muted-foreground",
    );
    expect(cn("text-caption", "text-h1")).toBe("text-h1");
  });
});
