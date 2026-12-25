"use client";

import { useEffect } from "react";

/** Less than this covered is browser chrome, not an on-screen keyboard. */
const KEYBOARD_MIN_PX = 80;

/**
 * Keeps the composer on top of the on-screen keyboard. Chrome on Android
 * resizes the layout for it (`interactiveWidget: "resizes-content"` in the
 * root viewport), so `100dvh` already fits. iOS Safari doesn't: it shrinks
 * only the visual viewport and pans the page. While a keyboard covers part
 * of the window this sets `--app-height` (the shell's height) to the visible
 * part and undoes the pan; otherwise it leaves `100dvh` alone. Pinch zoom
 * (scale > 1) also shrinks the visual viewport, and is left alone.
 */
export function useKeyboardViewport(): void {
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const visual = viewport;
    const root = document.documentElement;

    function update() {
      const covered = window.innerHeight - visual.height;
      if (visual.scale <= 1.01 && covered > KEYBOARD_MIN_PX) {
        root.style.setProperty("--app-height", `${Math.round(visual.height)}px`);
        if (window.scrollY !== 0) window.scrollTo(0, 0);
      } else {
        root.style.removeProperty("--app-height");
      }
    }

    visual.addEventListener("resize", update);
    visual.addEventListener("scroll", update);
    update();
    return () => {
      visual.removeEventListener("resize", update);
      visual.removeEventListener("scroll", update);
      root.style.removeProperty("--app-height");
    };
  }, []);
}
