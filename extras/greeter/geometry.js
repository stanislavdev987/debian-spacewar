// SPDX-License-Identifier: MIT
// Mutter's stage and the preferred sizes are in logical pixels. Measure the live
// keyboard and prompt so a different scale or a PAM message never assumes 540x1200.
export function safeArea(screen, width, height, keyboard) {
    const wide = width > height;
    const {side, edge, scale} = screen;
    const margin = Math.ceil(32 / scale);
    const top = !wide && side === 'top' ? Math.max(edge, 48) : 52;
    const left = side === 'left' ? edge + margin : margin;
    const right = width - (side === 'right' ? edge + margin : margin);
    const end = height - Math.max(keyboard, side === 'bottom' ? edge : 0) - 8;
    const middle = Math.round(width / 2);
    const gap = Math.min(42, Math.round(width * 0.035));
    return {
        wide, top, left, right, end,
        start: wide ? middle + gap : left,
        clockEnd: wide ? middle - gap : right,
        compact: wide && end - top < 360,
    };
}

// Return null for the clock when room is needed for system prompts.
export function place(area, height, keyboard, prompt, clockHeight) {
    const {left, right, top, start, end, clockEnd, wide} = area;
    const center = (a, b) => Math.round((a + b) / 2);
    const h = Math.min(prompt.h, Math.max(1, end - top));
    const w = Math.min(prompt.w, right - start);
    const room = end - top - h;
    const y = wide ? top + Math.round(room / 2)
        : Math.min(end - h, Math.max(top, Math.round(height * (keyboard ? 0.305 : 0.39))));
    const box = {x: center(start, right - w), y, w, h};
    const clockY = wide ? center(top, end - clockHeight)
        : Math.max(top + 6, Math.round(height * (keyboard ? 0.09 : 0.127)));
    const show = clockY >= top && clockY + clockHeight + 8 <= (wide ? end : y);
    const clock = show ? {x: left, y: clockY, w: clockEnd - left} : null;
    return {box, clock};
}

export function recent(items) {
    // All candidates come through GDM's visibility filters. Stable ordering
    // preserves its default choice on a fresh install.
    return items.reduce((best, item) => !best ||
        item.user.get_login_time() > best.user.get_login_time() ? item : best, null);
}
