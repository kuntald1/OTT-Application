// ---------------------------------------------------------------------------
// Shared palette for the public site. Every value below is a CSS custom
// property, NOT a literal — the real colours live in ONE place, the :root
// block at the top of index.css.
//
// TO GO BACK TO THE ORIGINAL BURGUNDY/GOLD LOOK: change one attribute in
// index.html, <html data-palette="carbon"> -> data-palette="curtain".
// Nothing in this file or in any component needs editing. See index.css.
//
// The key names below are historical (burgundy, gold, cream) and are kept
// on purpose so that none of the 60+ components importing them had to
// change. Read them as roles, not as colours:
//
//   burgundy / brand   — the deep brand surface
//   gold     / accent  — the one action colour (buttons, links, active state)
//   black    / bg      — page background
//   cream    / text    — body text and hairlines
//
// The admin panel does NOT use this file's colours and is unaffected.
// ---------------------------------------------------------------------------

export const COLORS = {
  burgundy: "var(--c-brand)", // "Main burgundy" from the fabric analysis
  burgundyLight: "var(--c-brand-lt)", // "Bright crimson reflection" — lit-fold highlight
  burgundyMuted: "var(--c-nav)", // "Main deep wine" — used for the nav header
  burgundyDark: "var(--c-bg-deep)", // "Dark shadow" — deep fold/shadow tone
  shimmer: "var(--c-shimmer)", // "Silverish fabric reflection" — muted pink-red sheen
  gold: "var(--c-accent)",
  goldLight: "var(--c-accent-lt)",
  black: "var(--c-bg)", // deep-wine base background, from the gradient's starting stop
  blackSoft: "var(--c-bg-soft)",
  cream: "var(--c-text)",
};

// Multi-stop gradient reproducing the actual curtain photo's transition —
// pitch-dark base fading into deep shadow, then up through mid-tone velvet
// into the lit highlight — rather than a flat two-color blend.
export const CURTAIN_GRADIENT = `linear-gradient(105deg, ${COLORS.black} 0%, ${COLORS.black} 45%, ${COLORS.burgundyDark} 60%, ${COLORS.burgundy} 85%, ${COLORS.burgundyLight} 100%)`;

// Nav header fade — muted red at the top, sinking through shadow into full
// transparency by the bottom edge, so the nav bleeds directly into whatever
// hero content sits beneath it instead of hard-stopping as a flat bar.
// Solid, fully opaque — deliberately NOT a fade-to-transparent gradient,
// so content scrolling underneath (hero banners, ad banners) never shows
// through the nav bar.
export const NAV_GRADIENT = COLORS.burgundyMuted;

// Marquee-curtain gradient — the one recurring "premium/cinema" cue used on
// every primary button across the site. Gold, matching the reference
// palette, with dark text (CTA_TEXT_COLOR) for contrast.
export const CTA_GRADIENT = `linear-gradient(to bottom, ${COLORS.goldLight}, ${COLORS.gold})`;
export const CTA_TEXT_COLOR = "var(--c-ink)";

// Height for all three Hero sections — shrunk from full-viewport (h-screen)
// so the Browse feed underneath is visibly peeking above the fold.
export const HERO_HEIGHT_CLASS = "h-[78vh] min-h-[560px]";

// Small breathing room at the top of each Browse section — NOT nav
// clearance (Browse sits below Hero in normal document flow, well clear of
// the fixed TopNav already), just a little visual gap so cards don't touch
// the Hero edge.
export const NAV_CLEARANCE_CLASS = "pt-4 sm:pt-6";
