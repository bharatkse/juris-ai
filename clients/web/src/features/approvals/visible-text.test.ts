import { describe, expect, it } from "vitest";

import {
  addressWarnings,
  visibleText,
} from "@/features/approvals/visible-text";

describe("visibleText", () => {
  it.each([
    ["zero-width space", "a\u200Bb", "a[U+200B]b"],
    ["right-to-left override", "a\u202Eb", "a[U+202E]b"],
    ["isolate", "a\u2066b", "a[U+2066]b"],
    ["word joiner", "a\u2060b", "a[U+2060]b"],
    ["byte order mark", "\uFEFFa", "[U+FEFF]a"],
    ["control character", "a\u0000b", "a[U+0000]b"],
    ["line separator", "a\u2028b", "a[U+2028]b"],
    ["Hangul filler", "a\u3164b", "a[U+3164]b"],
    ["tag character", "a\u{E0041}b", "a[U+E0041]b"],
    ["lone surrogate", "a\uD800b", "a[U+D800]b"],
    ["lone carriage return", "a\rb", "a[U+000D]b"],
    ["style selector on a letter", "a\uFE0Fb", "a[U+FE0F]b"],
  ])("marks a %s", (_name, value, shown) => {
    expect(visibleText(value, { multiline: true })).toEqual({
      text: shown,
      hidden: 1,
    });
  });

  it("leaves ordinary text alone", () => {
    const value = "Dear José,\n\tनमस्ते ❤️ <img src=x> [link](https://a.example)";
    expect(visibleText(value, { multiline: true })).toEqual({
      text: value,
      hidden: 0,
    });
    expect(visibleText("a\r\nb", { multiline: true }).hidden).toBe(0);
  });

  it("marks a line break where only one line belongs", () => {
    expect(visibleText("a@b.example\nBcc: c", { multiline: false })).toEqual({
      text: "a@b.example[U+000A]Bcc: c",
      hidden: 1,
    });
  });
});

describe("addressWarnings", () => {
  it.each([
    ["client@example.org", []],
    ["cli\u0435nt@example.org", ["mixed"]],
    ["\u0430\u0431\u0432", ["foreign"]],
    ["jos\u00E9@example.org", ["foreign"]],
    ["client\uFF20example.org", ["foreign"]],
    ["client@xn--exmple-4nf.org", ["encoded"]],
    ["client@mail.XN--exmple-4nf.org", ["encoded"]],
    ["xn--name@example.org", ["encoded"]],
  ])("%s", (address, warnings) => {
    expect(addressWarnings(address)).toEqual(warnings);
  });
});
