/**
 * Text as a reader can check it. Characters that don't show, or that change
 * the order other characters are shown in, become marks such as `[U+202E]`.
 * The message itself keeps them: the card only makes them visible.
 */

// Controls, formatting characters (zero-width, direction), line and paragraph
// separators, unassigned and private ones, and anything else that is ignored
// when shown. An emoji's own style selector (U+FE0F) is not worth a mark.
const HIDDEN =
  /(?<!\p{Extended_Pictographic})\uFE0F|(?!\uFE0F)[\p{C}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}]/gu;

function mark(character: string): string {
  const code = character.codePointAt(0) ?? 0;
  return `[U+${code.toString(16).toUpperCase().padStart(4, "0")}]`;
}

export interface VisibleText {
  text: string;
  /** How many characters were replaced by a mark. */
  hidden: number;
}

/** Line breaks and tabs are marked too unless the field may have several lines. */
export function visibleText(
  value: string,
  { multiline }: { multiline: boolean },
): VisibleText {
  let hidden = 0;
  const text = (multiline ? value.replace(/\r\n/gu, "\n") : value).replace(
    HIDDEN,
    (character) => {
      if (multiline && (character === "\n" || character === "\t")) {
        return character;
      }
      hidden += 1;
      return mark(character);
    },
  );
  return { text, hidden };
}

const ALPHABETS = [
  /\p{Script=Latin}/u,
  /\p{Script=Cyrillic}/u,
  /\p{Script=Greek}/u,
  /\p{Script=Armenian}/u,
  /\p{Script=Cherokee}/u,
  /\p{Script=Devanagari}/u,
];
const ENCODED_DOMAIN = /(?:^|[@.])xn--/iu;

export type AddressWarning = "mixed" | "foreign" | "encoded";

/** Why an address may not be the one it looks like. */
export function addressWarnings(address: string): AddressWarning[] {
  const warnings: AddressWarning[] = [];
  if (/[^\u0000-\u007F]/u.test(address)) {
    const alphabets = ALPHABETS.filter((letters) => letters.test(address));
    warnings.push(alphabets.length > 1 ? "mixed" : "foreign");
  }
  if (ENCODED_DOMAIN.test(address)) warnings.push("encoded");
  return warnings;
}
