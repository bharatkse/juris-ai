/**
 * Runs inside the page (`page.evaluate(measureLayout, allowed)`): keep it
 * self-contained, no imports or closures.
 */
export interface LayoutMeasurement {
  url: string;
  documentOverflow: number;
  sidebarOverflow: Array<{ label: string; overflow: number }>;
  h1: string[];
  offScaleFonts: string[];
  offScaleIcons: string[];
  wrongStrokes: string[];
}

export function measureLayout(allowed: {
  fontSizes: number[];
  iconSizes: number[];
  stroke: string;
}): LayoutMeasurement {
  const root = document.documentElement;
  const visible = (element: Element) => {
    const rect = element.getBoundingClientRect();
    const style = getComputedStyle(element);
    return (
      rect.width > 0 &&
      rect.height > 0 &&
      style.visibility !== "hidden" &&
      !element.closest("[inert]")
    );
  };
  const describe = (element: Element) =>
    `${element.tagName.toLowerCase()}${element.id ? `#${element.id}` : ""} "${(element.textContent ?? "").trim().slice(0, 40)}"`;

  const offScaleFonts = new Set<string>();
  for (const element of document.body.querySelectorAll("*")) {
    // The brand wordmark is artwork with its own sizes (components/brand/logo.tsx).
    if (
      element.closest(
        "svg, script, style, noscript, option, [data-brand-wordmark]",
      )
    )
      continue;
    const ownText = [...element.childNodes].some(
      (node) => node.nodeType === Node.TEXT_NODE && node.textContent?.trim(),
    );
    const field =
      element instanceof HTMLInputElement ||
      element instanceof HTMLTextAreaElement ||
      element instanceof HTMLSelectElement;
    if (!ownText && !field) continue;
    if (!visible(element) && !element.closest(".sr-only")) continue;
    const size = Number.parseFloat(getComputedStyle(element).fontSize);
    if (!allowed.fontSizes.includes(Math.round(size * 100) / 100)) {
      offScaleFonts.add(`${size}px ${describe(element)}`);
    }
  }

  const offScaleIcons: string[] = [];
  const wrongStrokes: string[] = [];
  for (const icon of document.querySelectorAll("svg.lucide")) {
    if (icon.hasAttribute("data-brand-mark") || !visible(icon)) continue;
    const rect = icon.getBoundingClientRect();
    const label = `${[...icon.classList].find((c) => c.startsWith("lucide-") && c !== "lucide-icon") ?? "svg"} in ${describe(icon.parentElement ?? icon)}`;
    if (
      Math.abs(rect.width - rect.height) > 0.5 ||
      !allowed.iconSizes.includes(Math.round(rect.width))
    ) {
      offScaleIcons.push(`${rect.width}x${rect.height} ${label}`);
    }
    if (icon.getAttribute("stroke-width") !== allowed.stroke) {
      wrongStrokes.push(`${icon.getAttribute("stroke-width")} ${label}`);
    }
  }

  return {
    url: location.pathname,
    documentOverflow: root.scrollWidth - root.clientWidth,
    sidebarOverflow: [...document.querySelectorAll("aside")]
      .filter(visible)
      .map((aside) => ({
        label: aside.getAttribute("aria-label") ?? "aside",
        overflow: aside.scrollWidth - aside.clientWidth,
      })),
    h1: [...document.querySelectorAll("h1")]
      .filter((h) => getComputedStyle(h).display !== "none")
      .map((h) => (h.textContent ?? "").trim()),
    offScaleFonts: [...offScaleFonts].slice(0, 20),
    offScaleIcons: offScaleIcons.slice(0, 20),
    wrongStrokes: wrongStrokes.slice(0, 20),
  };
}

/**
 * Every element that scrolls vertically: overflow-y auto/scroll with more
 * content than height, plus the document itself ("DOCUMENT") when it does.
 * Runs in the page.
 */
export function verticalScrollers(): string[] {
  const found: string[] = [];
  const root = document.scrollingElement ?? document.documentElement;
  if (root.scrollHeight > root.clientHeight + 1) found.push("DOCUMENT");
  for (const el of Array.from(document.querySelectorAll<HTMLElement>("body *"))) {
    const overflowY = getComputedStyle(el).overflowY;
    if ((overflowY === "auto" || overflowY === "scroll") && el.scrollHeight > el.clientHeight + 1) {
      found.push(`${el.tagName}${el.id ? `#${el.id}` : `.${String(el.className).split(" ")[0]}`}`);
    }
  }
  return found;
}
