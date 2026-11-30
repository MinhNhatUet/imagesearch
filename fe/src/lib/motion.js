// Motion tokens of Animate UI (skill animate-ui, references/tokens.md), copied by value: its package
// @animate-ui/react needs React 19 and this app runs React 18, so only `motion` is installed.
// Every animation in the app takes its values from here. Level chosen 29/11: "more" (feel.md § Levels):
// blur.surface on what enters, a short slide, transition.reveal for swaps.
import { useReducedMotion } from "motion/react";

export const ease = {
  out: [0.23, 1, 0.32, 1], // enters or leaves
  soft: [0.215, 0.61, 0.355, 1], // unfolds, dims the page, a menu opens
  away: [0.33, 0.17, 0.67, 0.5], // a dialog dismissed, speeding away
};

export const spring = {
  press: { type: "spring", stiffness: 550, damping: 30, restSpeed: 10 },
  pop: { type: "spring", stiffness: 400, damping: 29 },
  tooltip: { type: "spring", stiffness: 400, damping: 31 },
  dialog: { type: "spring", stiffness: 150, damping: 25 },
  toast: { type: "spring", stiffness: 280, damping: 24 },
  entrance: { type: "spring", stiffness: 200, damping: 20 },
  bounce: { type: "spring", stiffness: 200, damping: 16 },
  reflow: { type: "spring", stiffness: 500, damping: 40 },
};

export const transition = {
  menu: { duration: 0.22, ease: ease.soft },
  overlay: { duration: 0.4, ease: ease.soft },
  dialogFade: { duration: 0.4, ease: ease.soft },
  reveal: { duration: 0.3, ease: ease.out },
  swap: { duration: 0.15, ease: ease.out },
  disclosure: { duration: 0.35, ease: ease.soft },
  dismiss: { duration: 0.2, ease: ease.away },
};

export const scale = { tooltip: 0.7, press: 0.97, choice: 0.985, popover: 0.8, menu: 0.9, dialog: 0.8, icon: 0.5, toast: 0.96 };
export const blur = { icon: "blur(2px)", surface: "blur(4px)", disclosure: "blur(2px)" };

// "more" level: what enters rises this far (subtle's 8px × 1.5); a grid staggers its items this much apart
export const rise = 12;
export const staggerStep = 0.04;
export const staggerCap = 12; // items after the 12th come in together, so a long grid never waits

// The app wraps everything in <MotionConfig reducedMotion="user">: individual transforms (x, y, scale) stop
// under reduced motion, fades and blurs stay. Transform strings need this hook to start at rest.
export const useShouldReduceMotion = () => useReducedMotion() ?? false;
