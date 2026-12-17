/** Motion settings that do not depend on React, so their rules can be tested.
 *  Rules: a page change never goes fully dark (no exit fade, entering content starts visible) so it cannot flicker;
 *  Subtle is Full made smaller and quicker; Off is instant. */
export type MotionLevel = "full" | "subtle" | "off";

export interface PageEnter { initial: { opacity: number; y: number }; transition: { duration: number } }

export function pageEnter(level: MotionLevel): PageEnter {
  if (level === "off") return { initial: { opacity: 1, y: 0 }, transition: { duration: 0 } };
  if (level === "subtle") return { initial: { opacity: 0.55, y: 4 }, transition: { duration: 0.16 } };
  return { initial: { opacity: 0.35, y: 10 }, transition: { duration: 0.24 } };
}

/** Ember density/brightness multiplier for the chat area, the welcome screen and every open conversation (0 = none). */
export function welcomeEmberIntensity(level: MotionLevel): number {
  return level === "full" ? 0.8 : level === "subtle" ? 0.5 : 0;
}

/** Minimum time the loading screen stays up, in milliseconds. */
export function loadingMinMs(level: MotionLevel): number {
  return level === "full" ? 1700 : level === "subtle" ? 900 : 0;
}
