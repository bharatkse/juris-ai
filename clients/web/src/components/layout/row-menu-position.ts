export const ROW_MENU_WIDTH_PX = 208;
export const ROW_MENU_SIDE_OFFSET_PX = 6;
export const ROW_MENU_COLLISION_PAD_PX = 8;

export interface RowMenuRect {
  top: number;
  left: number;
  right: number;
  bottom: number;
}

export interface RowMenuPlacement {
  sheet: boolean;
  top: number;
  left: number;
  maxHeight: number;
}

export function placeRowMenu({
  trigger,
  viewport,
  menuHeight,
  menuWidth = ROW_MENU_WIDTH_PX,
  sideOffset = ROW_MENU_SIDE_OFFSET_PX,
  pad = ROW_MENU_COLLISION_PAD_PX,
}: {
  trigger: RowMenuRect;
  viewport: { width: number; height: number };
  menuHeight: number;
  menuWidth?: number;
  sideOffset?: number;
  pad?: number;
}): RowMenuPlacement {
  const spaceRight = viewport.width - trigger.right - sideOffset - pad;
  const spaceLeft = trigger.left - sideOffset - pad;
  const fitsRight = spaceRight >= menuWidth;
  const fitsLeft = spaceLeft >= menuWidth;
  const maxHeight = Math.max(120, viewport.height - pad * 2);

  if (viewport.width < 768 && !fitsRight && !fitsLeft) {
    return { sheet: true, top: 0, left: 0, maxHeight };
  }

  let left =
    fitsRight || !fitsLeft
      ? trigger.right + sideOffset
      : trigger.left - sideOffset - menuWidth;
  left = Math.min(
    Math.max(pad, left),
    Math.max(pad, viewport.width - menuWidth - pad),
  );

  const height = Math.min(Math.max(menuHeight, 0), maxHeight);
  let top = trigger.top;
  if (top + height > viewport.height - pad) {
    top = Math.max(pad, viewport.height - pad - height);
  }
  if (top < pad) top = pad;

  return { sheet: false, top, left, maxHeight };
}
