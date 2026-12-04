import { useEffect, useState, useRef } from "react";
import { Menu, X, Search, ChevronDown } from "lucide-react";
import { COLORS, CTA_GRADIENT, CTA_TEXT_COLOR, NAV_GRADIENT } from "../theme";
import { useApp } from "../context/AppContext";
import { redirectToGoogleLogin, redirectToFacebookLogin, requestPasswordReset, fetchMenus, sendOtp, sendRegistrationEmailOtp, fetchMyOrganiserRequestStatus, fetchBranding } from "../api";
import { COUNTRIES } from "../shared/countries";
import CityDropdown from "../shared/CityDropdown";
import {
  clearPendingReferralCode, getPendingReferralCode, setPendingReferralCode,
} from "../shared/referralCode";
import OrganiserRequestModal from "./OrganiserRequestModal";

// ---------------------------------------------------------------------------
// Login backdrop video — its own dedicated folder, completely independent
// of src/assets/HeroVideo/ (the Play section's hero video folder). Drop any
// video file in here and it plays behind the login modal automatically; if
// the folder is empty, the modal just falls back to a plain dark backdrop.
// ---------------------------------------------------------------------------
const loginVideoModules = import.meta.glob("../assets/LoginVideo/*.{mp4,webm,mov,MP4,WEBM,MOV}", {
  eager: true,
  query: "?url",
  import: "default",
});
const LOGIN_VIDEOS = Object.keys(loginVideoModules).sort().map((key) => loginVideoModules[key]);

// ---------------------------------------------------------------------------
// TopNav — the ONE nav bar for the whole site.
//
// Rendered once at the App level, fixed to the top of the viewport, so it:
//   - sits over every Hero (Video Streaming / Movies / Theater)
//   - stays visible while scrolling into the Browse feed below
//   - carries the always-visible search box
//
// Navigation is loaded from GET /api/menus (a flat list) rather than
// hardcoded — a menu item with view === null (e.g. "Category") is treated
// as a dropdown trigger, and its children are whichever other menu items
// have parent_menu_id pointing at it. This is driven entirely by the
// `menus` database table, editable from the future admin panel at
// theomy.com/admin.
//
// onNavigate(view, params) — params lets links carry extra context, e.g.
// { category: "Drama" } for a Category dropdown item.
// ---------------------------------------------------------------------------

export default function TopNav({ query, onQueryChange, onNavigate, activeView, currentSection }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [localQuery, setLocalQuery] = useState(query ?? "");
  const [searchOpen, setSearchOpen] = useState(false);
  const searchInputRef = useRef(null);
  const [showProfileMenu, setShowProfileMenu] = useState(false);
  const [categoryMenuOpen, setCategoryMenuOpen] = useState(false);
  const [mobileCategoryOpen, setMobileCategoryOpen] = useState(false);
  const [menuItems, setMenuItems] = useState([]);
  // The logo set in Admin > Site Content. null = the built-in mark,
  // which is also what a failed request leaves behind — the header must
  // draw on the first paint whether or not this ever answers.
  const [logoUrl, setLogoUrl] = useState(null);

  const {
    isLoggedIn, isSubscribed, profile, showLoginModal,
    requestLogin, closeLoginModal, login, logout, changePhoto,
    hasFamily, openFamilyPicker,
  } = useApp();

  const [showOrganiserRequestLink, setShowOrganiserRequestLink] = useState(false);
  const [showOrganiserModal, setShowOrganiserModal] = useState(false);
  const [organiserRequestSubmitted, setOrganiserRequestSubmitted] = useState(false);

  useEffect(() => {
    if (!isLoggedIn || !profile || profile.role !== "user") {
      setShowOrganiserRequestLink(false);
      return;
    }
    fetchMyOrganiserRequestStatus()
      .then((res) => setShowOrganiserRequestLink(!res.has_pending_or_approved))
      .catch(() => setShowOrganiserRequestLink(false));
  }, [isLoggedIn, profile?.role]);

  // Menus are public (no auth needed) and rarely change, so one fetch on
  // mount is enough — no need to refetch on every login/logout.
  useEffect(() => {
    fetchMenus()
      .then(setMenuItems)
      .catch(() => setMenuItems([])); // nav just shows nothing extra if this fails
  }, []);

  // Same shape, same reason: once on mount, and a failure leaves the
  // built-in mark rather than an empty space in the header.
  useEffect(() => {
    fetchBranding()
      .then((b) => setLogoUrl(b?.logo_url || null))
      .catch(() => setLogoUrl(null));
  }, []);

  const topMenus = [...menuItems]
    .filter((m) => !m.parent_menu_id)
    .sort((a, b) => a.display_order - b.display_order);

  const childrenOf = (parentId) =>
    menuItems
      .filter((m) => m.parent_menu_id === parentId)
      .sort((a, b) => a.display_order - b.display_order);

  const handleMenuClick = (menu) => {
    if (menu.requires_auth && !isLoggedIn) {
      requestLogin();
      setMenuOpen(false);
      return;
    }
    if (menu.view === "category" && menu.category_param) {
      onNavigate?.("category", { category: menu.category_param });
    } else if (menu.view) {
      onNavigate?.(menu.view);
    }
    setCategoryMenuOpen(false);
    setMobileCategoryOpen(false);
    setMenuOpen(false);
  };

  useEffect(() => {
    document.body.style.overflow = menuOpen ? "hidden" : "";
    return () => {
      document.body.style.overflow = "";
    };
  }, [menuOpen]);

  const updateQuery = (v) => {
    setLocalQuery(v);
    onQueryChange?.(v);
  };

  return (
    <>
      <nav
        className="fixed left-0 right-0 top-0 z-50 flex h-[64px] items-center justify-between gap-3 px-5 py-4 sm:h-[76px] sm:px-8 lg:px-12"
        style={{
          background: NAV_GRADIENT,
          backdropFilter: "blur(14px)",
          WebkitBackdropFilter: "blur(14px)",
          borderBottom: `1px solid rgba(var(--c-accent-rgb),0.18)`,
        }}
      >
        {/* Logo — the uploaded one when Admin > Site Content has set
            it, the built-in mark otherwise. The fallback also covers an
            uploaded file that has gone missing (onError below), because
            a broken image in the header is worse than the original
            icon. Sized by height so any aspect ratio fits the bar. */}
        <div className="flex flex-shrink-0 items-center gap-2" style={{ color: COLORS.cream }}>
          {logoUrl ? (
            <img
              src={logoUrl}
              alt="theomy"
              className="h-7 w-auto max-w-[140px] object-contain sm:h-8"
              onError={() => setLogoUrl(null)}
            />
          ) : (
            <MovixMark className="h-6 w-6" style={{ fill: COLORS.gold }} />
          )}
          <span className="text-lg font-semibold tracking-wide">THEOMY</span>
        </div>

        {/* Desktop menu */}
        <div
          className="hidden items-center gap-0.5 rounded-full px-1.5 py-1.5 lg:flex"
          style={{ background: "rgba(var(--c-text-rgb),0.06)" }}
        >
          {topMenus.map((menu) => {
            // A menu with no `view` of its own (e.g. "Category") is a
            // dropdown trigger — its destinations live in its children.
            if (!menu.view) {
              const children = childrenOf(menu.id);
              return (
                <div
                  key={menu.id}
                  className="relative"
                  onMouseEnter={() => setCategoryMenuOpen(true)}
                  onMouseLeave={() => setCategoryMenuOpen(false)}
                >
                  <button
                    className="flex items-center gap-1 rounded-full px-3.5 py-1.5 text-base font-medium transition-colors hover:bg-white/10"
                    style={{
                      color: activeView === "category" ? COLORS.gold : "rgba(var(--c-text-rgb),0.82)",
                      background: activeView === "category" ? "rgba(var(--c-accent-rgb),0.14)" : "transparent",
                    }}
                  >
                    {menu.label} <ChevronDown className="h-3.5 w-3.5" />
                  </button>
                  {categoryMenuOpen && children.length > 0 && (
                    <div className="absolute left-0 top-full w-56 overflow-hidden rounded-xl pt-1">
                      <div style={{ background: COLORS.blackSoft, border: `1px solid rgba(var(--c-accent-rgb),0.2)`, borderRadius: 12 }}>
                        {children.map((child) => (
                          <button
                            key={child.id}
                            onClick={() => handleMenuClick(child)}
                            className="block w-full px-4 py-2.5 text-left text-sm font-medium transition-colors hover:bg-white/10"
                            style={{ color: "rgba(var(--c-text-rgb),0.85)" }}
                          >
                            {child.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            }

            const isActive = menu.view === activeView;
            return (
              <button
                key={menu.id}
                onClick={() => handleMenuClick(menu)}
                className="rounded-full px-3.5 py-1.5 text-base font-medium transition-colors hover:bg-white/10"
                style={{
                  color: isActive ? COLORS.gold : "rgba(var(--c-text-rgb),0.82)",
                  background: isActive ? "rgba(var(--c-accent-rgb),0.14)" : "transparent",
                }}
              >
                {menu.label}
              </button>
            );
          })}
        </div>

        {/* Search — a pill that smoothly morphs from a plain icon into
            the full input+submit box on click, on every tab (Plays/
            Archive/My List/Community/Ticketing). The input/button stay
            mounted throughout (never swapped in/out) so the width and
            opacity transitions run smoothly instead of popping. Submit
            logic itself is untouched from before. */}
        <div className="flex flex-shrink-0 items-center gap-2 sm:gap-3">
          <div
            className="flex items-center overflow-hidden rounded-full transition-all duration-300 ease-out"
            style={{
              border: `1px solid rgba(var(--c-accent-rgb),0.4)`,
              width: searchOpen ? 224 : 36,
              boxShadow: searchOpen ? "0 8px 24px -8px rgba(0,0,0,0.5)" : "none",
            }}
          >
            <button
              type="button"
              onClick={() => {
                // The search icon now opens the "All Videos" page (every
                // published video, newest first) instead of expanding the
                // inline search box below.
                onNavigate?.("allVideos");
              }}
              className="flex h-9 w-9 flex-shrink-0 items-center justify-center"
              style={{ color: searchOpen ? "rgba(var(--c-text-rgb),0.5)" : COLORS.cream, cursor: searchOpen ? "default" : "pointer" }}
              aria-label="Search"
              tabIndex={searchOpen ? -1 : 0}
            >
              <Search className="h-4 w-4" />
            </button>
            <input
              ref={searchInputRef}
              type="text"
              value={localQuery}
              onChange={(e) => updateQuery(e.target.value)}
              onBlur={() => { if (!localQuery.trim()) setSearchOpen(false); }}
              onKeyDown={(e) => {
                if (e.key === "Escape") { setSearchOpen(false); searchInputRef.current?.blur(); return; }
                if (e.key !== "Enter") return;
                const trimmed = localQuery.trim();
                if (currentSection === "ticketing") {
                  onNavigate?.("theater", { q: trimmed || undefined });
                  return;
                }
                if (trimmed) {
                  onNavigate?.("search", { q: trimmed, section: currentSection || "play" });
                } else {
                  onNavigate?.(currentSection === "archive" ? "accordion" : "hero");
                }
              }}
              placeholder="Search"
              tabIndex={searchOpen ? 0 : -1}
              className="min-w-0 flex-1 bg-transparent py-1.5 text-sm outline-none placeholder-white/40 transition-opacity duration-200"
              style={{ color: COLORS.cream, opacity: searchOpen ? 1 : 0 }}
            />
            <button
              type="button"
              onClick={() => {
                if (!searchOpen) return;
                const trimmed = localQuery.trim();
                if (currentSection === "ticketing") {
                  onNavigate?.("theater", { q: trimmed || undefined });
                  return;
                }
                if (trimmed) {
                  onNavigate?.("search", { q: trimmed, section: currentSection || "play" });
                } else {
                  onNavigate?.(currentSection === "archive" ? "accordion" : "hero");
                }
              }}
              tabIndex={searchOpen ? 0 : -1}
              className="flex h-9 w-11 flex-shrink-0 items-center justify-center text-white transition-opacity duration-200"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR, opacity: searchOpen ? 1 : 0 }}
            >
              <Search className="h-3.5 w-3.5" />
            </button>
          </div>

          {isLoggedIn && !isSubscribed && !profile.isSubAccount && (
            <button
              type="button"
              onClick={() => onNavigate?.("subscription")}
              className="hidden flex-shrink-0 rounded-full px-4 py-1.5 text-sm font-semibold transition-opacity hover:opacity-90 sm:block"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              Subscribe
            </button>
          )}

          {isLoggedIn ? (
            <div className="relative hidden sm:block">
              <button
                onClick={() => setShowProfileMenu((v) => !v)}
                className="flex h-9 w-9 items-center justify-center overflow-hidden rounded-full border text-sm font-semibold"
                style={{ borderColor: "rgba(var(--c-accent-rgb),0.4)", background: "rgba(var(--c-text-rgb),0.08)", color: COLORS.cream }}
              >
                {profile.photo ? (
                  <img src={profile.photo} alt="" className="h-full w-full object-cover" />
                ) : (
                  (profile.name || "?")[0].toUpperCase()
                )}
              </button>
              {showProfileMenu && (
                <ProfileMenu
                  profile={profile}
                  onPhotoChange={changePhoto}
                  onClose={() => setShowProfileMenu(false)}
                  onNavigate={onNavigate}
                  onLogout={logout}
                  hasFamily={hasFamily}
                  onSwitchAccount={openFamilyPicker}
                  showOrganiserRequestLink={showOrganiserRequestLink}
                  onRequestOrganiser={() => { setShowOrganiserModal(true); setShowProfileMenu(false); }}
                />
              )}
            </div>
          ) : (
            <button
              onClick={requestLogin}
              className="hidden rounded-full px-5 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 sm:block"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              Login
            </button>
          )}

          {/* Mobile hamburger */}
          <button
            aria-label={menuOpen ? "Close menu" : "Open menu"}
            onClick={() => setMenuOpen((v) => !v)}
            className="relative flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full lg:hidden"
            style={{ background: "rgba(var(--c-text-rgb),0.08)" }}
          >
            <Menu
              className={`absolute h-5 w-5 transition-all duration-300 ${
                menuOpen ? "rotate-90 scale-0 opacity-0" : "rotate-0 scale-100 opacity-100"
              }`}
              style={{ color: COLORS.cream }}
            />
            <X
              className={`absolute h-5 w-5 transition-all duration-300 ${
                menuOpen ? "rotate-0 scale-100 opacity-100" : "-rotate-90 scale-0 opacity-0"
              }`}
              style={{ color: COLORS.cream }}
            />
          </button>
        </div>
      </nav>

      {/* Mobile overlay + drawer */}
      <div
        className={`fixed inset-0 z-40 bg-black/80 backdrop-blur-md transition-opacity duration-300 lg:hidden ${
          menuOpen ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
        onClick={() => setMenuOpen(false)}
      />
      <div
        className={`fixed right-0 top-0 z-40 flex h-full w-72 flex-col overflow-y-auto transition-transform duration-500 lg:hidden ${
          menuOpen ? "translate-x-0" : "translate-x-full"
        }`}
        style={{
          transitionTimingFunction: "cubic-bezier(0.16,1,0.3,1)",
          background: NAV_GRADIENT,
          backdropFilter: "blur(20px)",
        }}
      >
        <div className="flex flex-col gap-2 px-6 pt-24">
          {topMenus.map((menu, i) => {
            if (!menu.view) {
              const children = childrenOf(menu.id);
              return (
                <div key={menu.id}>
                  <button
                    onClick={() => setMobileCategoryOpen((v) => !v)}
                    className="flex w-full items-center justify-between rounded-xl px-4 py-3.5 text-base font-medium transition-colors hover:bg-white/10"
                    style={{
                      color: "rgba(var(--c-text-rgb),0.85)",
                      opacity: menuOpen ? 1 : 0,
                      transform: menuOpen ? "translateX(0)" : "translateX(24px)",
                      transitionProperty: "opacity, transform, background-color, color",
                      transitionDuration: "300ms",
                      transitionDelay: `${(i + 1) * 60}ms`,
                    }}
                  >
                    {menu.label}
                    <ChevronDown className={`h-4 w-4 transition-transform duration-200 ${mobileCategoryOpen ? "rotate-180" : ""}`} />
                  </button>
                  {mobileCategoryOpen && children.length > 0 && (
                    <div className="ml-3 flex flex-col gap-1 border-l pl-3" style={{ borderColor: "rgba(var(--c-accent-rgb),0.25)" }}>
                      {children.map((child) => (
                        <button
                          key={child.id}
                          onClick={() => handleMenuClick(child)}
                          className="rounded-lg px-3 py-2 text-left text-sm hover:bg-white/10"
                          style={{ color: "rgba(var(--c-text-rgb),0.75)" }}
                        >
                          {child.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            }

            const isActive = menu.view === activeView;
            return (
              <button
                key={menu.id}
                onClick={() => handleMenuClick(menu)}
                className="flex items-center justify-between rounded-xl px-4 py-3.5 text-base font-medium transition-colors hover:bg-white/10"
                style={{
                  color: isActive ? COLORS.gold : "rgba(var(--c-text-rgb),0.85)",
                  background: isActive ? "rgba(var(--c-accent-rgb),0.12)" : "transparent",
                  opacity: menuOpen ? 1 : 0,
                  transform: menuOpen ? "translateX(0)" : "translateX(24px)",
                  transitionProperty: "opacity, transform, background-color, color",
                  transitionDuration: "300ms",
                  transitionDelay: `${(i + 1) * 60}ms`,
                }}
              >
                {menu.label}
              </button>
            );
          })}
        </div>

        <div
          className="mt-auto px-6 pb-10 transition-all duration-400"
          style={{
            opacity: menuOpen ? 1 : 0,
            transform: menuOpen ? "translateY(0)" : "translateY(16px)",
            transitionDelay: "300ms",
          }}
        >
          {isLoggedIn ? (
            <div className="flex flex-col gap-2">
              <div className="flex items-center gap-3 rounded-xl px-4 py-3" style={{ background: "rgba(var(--c-text-rgb),0.08)" }}>
                <div
                  className="flex h-10 w-10 flex-shrink-0 items-center justify-center overflow-hidden rounded-full border text-sm font-semibold"
                  style={{ borderColor: "rgba(var(--c-accent-rgb),0.4)", color: COLORS.cream }}
                >
                  {profile.photo ? (
                    <img src={profile.photo} alt="" className="h-full w-full object-cover" />
                  ) : (
                    (profile.name || "?")[0].toUpperCase()
                  )}
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium" style={{ color: COLORS.cream }}>{profile.name || "Signed in"}</p>
                  <p className="truncate text-xs" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>{profile.email}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => { onNavigate?.("manageProfile"); setMenuOpen(false); }}
                className="rounded-full px-4 py-2.5 text-sm font-medium"
                style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
              >
                Manage Profile
              </button>
              {hasFamily && (
                <button
                  type="button"
                  onClick={() => { openFamilyPicker(); setMenuOpen(false); }}
                  className="rounded-full px-4 py-2.5 text-sm font-medium"
                  style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                >
                  Switch account
                </button>
              )}
              <button
                type="button"
                onClick={() => { onNavigate?.("history"); setMenuOpen(false); }}
                className="rounded-full px-4 py-2.5 text-sm font-medium"
                style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
              >
                Watch History
              </button>
              {!profile.isSubAccount && (
                <button
                  type="button"
                  onClick={() => { onNavigate?.("subscription"); setMenuOpen(false); }}
                  className="rounded-full px-4 py-2.5 text-sm font-medium"
                  style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                >
                  Subscription Plans
                </button>
              )}
              {!profile.isSubAccount && (
                <button
                  type="button"
                  onClick={() => { onNavigate?.("referEarn"); setMenuOpen(false); }}
                  className="rounded-full px-4 py-2.5 text-sm font-medium"
                  style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                >
                  Refer &amp; Earn
                </button>
              )}
              <button
                type="button"
                onClick={() => { onNavigate?.("help"); setMenuOpen(false); }}
                className="rounded-full px-4 py-2.5 text-sm font-medium"
                style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
              >
                Help Center
              </button>
              {(profile.role === "content_creator" || profile.role === "plays_organiser") && (
                <>
                  {/* Plays Organiser now runs these three from the /admin portal (Organiser Add Video / Revenue / Organiser Event Listing), so the links are hidden for that role only. Content Creators still see them. Delete the role condition on a button to show it again. */}
                  {profile.role !== "plays_organiser" && (
                  <button
                    type="button"
                    onClick={() => { onNavigate?.("myVideos"); setMenuOpen(false); }}
                    className="rounded-full px-4 py-2.5 text-sm font-medium"
                    style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                  >
                    My Video List
                  </button>
                  )}
                  <button
                    type="button"
                    onClick={() => { onNavigate?.("myBookings"); setMenuOpen(false); }}
                    className="rounded-full px-4 py-2.5 text-sm font-medium"
                    style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                  >
                    My Bookings
                  </button>
                  {profile.can_live_stream && (
                    <button
                      type="button"
                      onClick={() => { onNavigate?.("myLiveStreams"); setMenuOpen(false); }}
                      className="rounded-full px-4 py-2.5 text-sm font-medium"
                      style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                    >
                      My Live Events
                    </button>
                  )}
                  {profile.role !== "plays_organiser" && (
                  <button
                    type="button"
                    onClick={() => { onNavigate?.("revenue"); setMenuOpen(false); }}
                    className="rounded-full px-4 py-2.5 text-sm font-medium"
                    style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                  >
                    Revenue
                  </button>
                  )}
                  {profile.role !== "plays_organiser" && (
                  <button
                    type="button"
                    onClick={() => { onNavigate?.("eventEnquiry"); setMenuOpen(false); }}
                    className="rounded-full px-4 py-2.5 text-sm font-medium"
                    style={{ border: "1px solid rgba(var(--c-accent-rgb),0.4)", color: COLORS.gold }}
                  >
                    Event Listing Enquiry
                  </button>
                  )}
                </>
              )}
              <button
                type="button"
                onClick={() => {
                  logout();
                  setMenuOpen(false);
                }}
                className="rounded-full px-4 py-2.5 text-sm font-medium"
                style={{ border: "1px solid rgba(var(--c-text-rgb),0.2)", color: "rgba(var(--c-text-rgb),0.7)" }}
              >
                Log out
              </button>
            </div>
          ) : (
            <button
              onClick={requestLogin}
              className="w-full rounded-full px-6 py-3 text-sm font-medium text-white transition-opacity hover:opacity-90"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              Login
            </button>
          )}
        </div>
      </div>

      {showLoginModal && (
        <LoginModal onClose={closeLoginModal} />
      )}

      {showOrganiserModal && (
        <OrganiserRequestModal
          profile={profile}
          onClose={() => setShowOrganiserModal(false)}
          onSubmitted={() => {
            setShowOrganiserModal(false);
            setShowOrganiserRequestLink(false);
            setOrganiserRequestSubmitted(true);
            setTimeout(() => setOrganiserRequestSubmitted(false), 4000);
          }}
        />
      )}
      {organiserRequestSubmitted && (
        <div
          className="fixed bottom-6 left-1/2 z-[80] -translate-x-1/2 rounded-full px-5 py-2.5 text-sm font-medium"
          style={{ background: COLORS.gold, color: "var(--c-panel-deep)" }}
        >
          Request submitted — we'll be in touch soon.
        </div>
      )}
    </>
  );
}

// Real auth — talks to the theomy backend (register/login with
// bcrypt+JWT), plus working Google/Facebook OAuth redirects.
// Real auth — talks to the theomy backend (register/login with
// bcrypt+JWT), plus working Google/Facebook OAuth redirects, a
// forgot-password flow, and phone+WhatsApp-OTP flows: mandatory OTP
// verification during registration when Country is India (phone stays
// optional and unverified for every other country), and a separate
// OTP-based login option for returning users who'd rather not type a
// password.
function LoginModal({ onClose }) {
  const { login, loginWithOtp, register, authError, authModalMode } = useApp();
  // Opens on registration when the visitor arrived from a referral
  // link (see AppContext's authModalMode), on login otherwise.
  const [mode, setMode] = useState(authModalMode === "register" ? "register" : "login"); // "login" | "register" | "forgot" | "otpLogin"
  const [inviteCode, setInviteCode] = useState(() => getPendingReferralCode() || "");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [phone, setPhone] = useState("");
  const [country, setCountry] = useState("India");
  const [countryOpen, setCountryOpen] = useState(false);
  // Required at registration (Admin decision, Sept 2026) — see
  // auth.MIN_REGISTRATION_AGE for the under-18 rule enforced server-side.
  const [dob, setDob] = useState("");
  const [city, setCity] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState("");
  const [forgotSent, setForgotSent] = useState(false);

  // Registration OTP step (India only) — otpSent gates the form from
  // "fill details" to "enter the code we just sent"
  const [regOtpSent, setRegOtpSent] = useState(false);
  const [regOtpCode, setRegOtpCode] = useState("");
  const [sendingOtp, setSendingOtp] = useState(false);

  // OTP login (separate mode) — its own phone/code state, independent of
  // the registration form above
  const [otpLoginPhone, setOtpLoginPhone] = useState("");
  const [otpLoginSent, setOtpLoginSent] = useState(false);
  const [otpLoginCode, setOtpLoginCode] = useState("");

  const isIndia = country === "India";

  const resetRegOtp = () => { setRegOtpSent(false); setRegOtpCode(""); };

  const canSubmit =
    mode === "login"
      ? email.trim() && password
      : mode === "forgot"
      ? email.trim()
      : mode === "otpLogin"
      ? otpLoginSent ? otpLoginCode.trim() : otpLoginPhone.trim()
      : // register
        isIndia && regOtpSent
        ? regOtpCode.trim()
        : name.trim() && email.trim() && password.length >= 8 && (!isIndia || phone.trim())
          && dob && (!isIndia || city.trim());

  const handleSubmit = async () => {
    if (!canSubmit || submitting) return;
    setFormError("");

    if (mode === "otpLogin") {
      if (!otpLoginSent) {
        setSendingOtp(true);
        try {
          await sendOtp(otpLoginPhone.trim(), "login");
          setOtpLoginSent(true);
        } catch (err) {
          setFormError(err.message || "Couldn't send code. Please try again.");
        } finally {
          setSendingOtp(false);
        }
        return;
      }
      setSubmitting(true);
      try {
        await loginWithOtp(otpLoginPhone.trim(), otpLoginCode.trim());
      } catch (err) {
        setFormError(err.message || "Invalid code. Please try again.");
      } finally {
        setSubmitting(false);
      }
      return;
    }

    if (mode === "register" && isIndia && !regOtpSent) {
      setSendingOtp(true);
      try {
        // Email OTP now (Admin decision, Sept 2026) — phone is still a
        // required field for India but is no longer itself verified.
        // dob is also sent so the under-18 rule is caught here, before a
        // code goes out, instead of only after it's been typed back in.
        await sendRegistrationEmailOtp(email.trim(), isIndia ? phone.trim() : undefined, dob);
        setRegOtpSent(true);
      } catch (err) {
        setFormError(err.message || "Couldn't send code. Please try again.");
      } finally {
        setSendingOtp(false);
      }
      return;
    }

    setSubmitting(true);
    try {
      if (mode === "login") {
        await login(email.trim(), password);
      } else if (mode === "forgot") {
        await requestPasswordReset({ email: email.trim() });
        setForgotSent(true);
      } else {
        await register({
          name: name.trim(),
          email: email.trim(),
          password,
          phone: phone.trim(),
          country,
          otp: isIndia ? regOtpCode.trim() : null,
          role: "user",
          dateOfBirth: dob,
          city: isIndia ? city.trim() : undefined,
        });
      }
    } catch (err) {
      setFormError(err.message || "Something went wrong. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    // Scrollable, and the card is centred only while it fits. The
    // register form is tall — country, phone, date of birth, city,
    // invite code — and on a laptop screen it used to be clipped top and
    // bottom by a dead-centred card inside a non-scrolling overlay: the
    // heading was cut off above and the city list ran off below with no
    // way to reach it. min-h-full + items-center keeps the short login
    // form exactly where it was and lets the long one scroll.
    <div className="fixed inset-0 z-[60] overflow-y-auto">
      {LOGIN_VIDEOS.length > 0 && (
        <video
          className="fixed inset-0 h-full w-full object-cover"
          src={LOGIN_VIDEOS[0]}
          autoPlay
          muted
          loop
          playsInline
        />
      )}
      {/* Solid, not a translucent scrim: the login screen sits on the site's
          own background colour, with nothing showing through — no video, no
          dimmed page behind it. It follows the palette, so it changes with
          the rest of the site and reverts with it.

          TO PUT A BACKDROP VIDEO BACK: drop a file in src/assets/LoginVideo/
          AND make this translucent again, e.g.
          background: "rgba(var(--c-panel-deep-rgb),0.72)". While this is
          solid, any video in that folder is loaded but never seen. */}
      <div className="fixed inset-0" style={{ background: COLORS.black }} />

      <div className="relative z-10 flex min-h-full items-center justify-center p-4">
      <div
        // Wider while registering: at max-w-sm the labelled fields and
        // the city dropdown's "city — state" rows were cramped into
        // 384px. Login and the OTP/forgot forms are short and stay put.
        className={`w-full rounded-2xl p-6 ${mode === "register" ? "max-w-md sm:p-7" : "max-w-sm"}`}
        style={{ background: COLORS.blackSoft, border: `1px solid rgba(var(--c-accent-rgb),0.2)` }}
      >
        <h2 className="mb-1 text-xl font-semibold" style={{ color: COLORS.cream }}>
          {mode === "login" ? "Log in to THEOMY"
            : mode === "forgot" ? "Reset your password"
            : mode === "otpLogin" ? "Log in with OTP"
            : "Create your account"}
        </h2>
        <p className="mb-4 text-xs" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>
          {mode === "login" ? "Log in to continue browsing theomy."
            : mode === "forgot" ? "Enter your email and we'll send you a reset link."
            : mode === "otpLogin" ? "We'll send a verification code to your WhatsApp."
            : "Login is required to browse theomy."}
        </p>

        {(mode === "login" || mode === "register") && (
          <>
            <div className="mb-4 flex flex-col gap-2">
              <button
                type="button"
                onClick={redirectToGoogleLogin}
                className="flex items-center justify-center gap-2 rounded-full border px-4 py-2.5 text-sm font-medium hover:bg-white/5"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.2)", color: COLORS.cream }}
              >
                <GoogleMark className="h-4 w-4" /> Continue with Google
              </button>
              <button
                type="button"
                onClick={redirectToFacebookLogin}
                className="flex items-center justify-center gap-2 rounded-full border px-4 py-2.5 text-sm font-medium hover:bg-white/5"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.2)", color: COLORS.cream }}
              >
                <FacebookMark className="h-4 w-4" /> Continue with Facebook
              </button>
            </div>

            <div className="mb-4 flex items-center gap-3">
              <div className="h-px flex-1" style={{ background: "rgba(var(--c-text-rgb),0.12)" }} />
              <span className="text-xs" style={{ color: "rgba(var(--c-text-rgb),0.4)" }}>or</span>
              <div className="h-px flex-1" style={{ background: "rgba(var(--c-text-rgb),0.12)" }} />
            </div>
          </>
        )}

        {/* ---------------- OTP LOGIN MODE ---------------- */}
        {mode === "otpLogin" ? (
          <div className="flex flex-col gap-3">
            <input
              type="tel"
              placeholder="Phone number"
              value={otpLoginPhone}
              disabled={otpLoginSent}
              onChange={(e) => setOtpLoginPhone(e.target.value)}
              className="rounded-lg border px-4 py-2.5 text-sm outline-none disabled:opacity-60"
              style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
            />
            {otpLoginSent && (
              <input
                type="text"
                placeholder="Enter verification code"
                value={otpLoginCode}
                onChange={(e) => setOtpLoginCode(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
                className="rounded-lg border px-4 py-2.5 text-sm outline-none"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
              />
            )}

            {(formError || authError) && (
              <p className="text-xs font-medium" style={{ color: "#f87171" }}>{formError || authError}</p>
            )}

            <button
              disabled={!canSubmit || submitting || sendingOtp}
              onClick={handleSubmit}
              className="mt-1 rounded-full px-6 py-2.5 text-sm font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              {sendingOtp ? "Sending code…" : submitting ? "Verifying…" : otpLoginSent ? "Verify & log in" : "Send code"}
            </button>

            <div className="mt-1 flex items-center justify-end">
              <button
                onClick={() => { setFormError(""); setOtpLoginSent(false); setOtpLoginCode(""); setMode("login"); }}
                className="text-xs font-medium hover:opacity-90"
                style={{ color: COLORS.gold }}
              >
                Use email & password instead
              </button>
            </div>
          </div>
        ) : mode === "forgot" && forgotSent ? (
          <div className="flex flex-col gap-3">
            <p className="text-sm" style={{ color: "rgba(var(--c-text-rgb),0.75)" }}>
              If an account exists for that email, a reset link has been sent. Check your inbox (and spam folder).
            </p>
            <button
              onClick={() => { setMode("login"); setForgotSent(false); }}
              className="mt-1 rounded-full px-6 py-2.5 text-sm font-semibold text-white transition-opacity hover:opacity-90"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              Back to login
            </button>
          </div>
        ) : (
        /* ---------------- LOGIN / REGISTER / FORGOT MODE ---------------- */
        <div className="flex flex-col gap-3">
          {/* Registering shows a label above each field; logging in does
              not. Placeholders alone are fine for two familiar boxes,
              but this form has seven, and a placeholder disappears the
              moment you type into it — so halfway down the form there
              is no longer anything on screen saying which box is which.
              FieldLabel renders nothing outside register mode, so the
              login form is untouched. */}
          {mode === "register" && !(isIndia && regOtpSent) && (
            <label className="block">
              <FieldLabel show={mode === "register"}>Full name</FieldLabel>
              <input
                type="text"
                placeholder="Name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full rounded-lg border px-4 py-2.5 text-sm outline-none"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
              />
            </label>
          )}

          {!(mode === "register" && isIndia && regOtpSent) && (
            <label className="block">
              <FieldLabel show={mode === "register"}>Email</FieldLabel>
              <input
                type="email"
                placeholder="Email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
                className="w-full rounded-lg border px-4 py-2.5 text-sm outline-none"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
              />
            </label>
          )}

          {mode !== "forgot" && !(mode === "register" && isIndia && regOtpSent) && (
            <label className="block">
              <FieldLabel show={mode === "register"}>Password</FieldLabel>
              <input
                type="password"
                placeholder={mode === "register" ? "Password (min. 8 characters)" : "Password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
                className="w-full rounded-lg border px-4 py-2.5 text-sm outline-none"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
              />
            </label>
          )}

          {mode === "login" && (
            <div className="-mt-1 flex justify-between">
              <button
                type="button"
                onClick={() => { setFormError(""); setOtpLoginPhone(""); setOtpLoginSent(false); setOtpLoginCode(""); setMode("otpLogin"); }}
                className="text-xs font-medium hover:opacity-90"
                style={{ color: "rgba(var(--c-text-rgb),0.55)" }}
              >
                Log in with OTP instead
              </button>
              <button
                type="button"
                onClick={() => { setFormError(""); setMode("forgot"); }}
                className="text-xs font-medium hover:opacity-90"
                style={{ color: "rgba(var(--c-text-rgb),0.55)" }}
              >
                Forgot password?
              </button>
            </div>
          )}

          {mode === "register" && !regOtpSent && (
            <>
              {/* Country — custom dropdown, native <select> options render
                  with an unstyleable white background in most browsers */}
              <div className="relative">
                <FieldLabel show>Country</FieldLabel>
                <button
                  type="button"
                  onClick={() => setCountryOpen((v) => !v)}
                  className="flex w-full items-center justify-between rounded-lg border px-4 py-2.5 text-left text-sm"
                  style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
                >
                  {country}
                  <ChevronDown className={`h-4 w-4 transition-transform ${countryOpen ? "rotate-180" : ""}`} />
                </button>
                {countryOpen && (
                  <>
                    <div className="fixed inset-0 z-10" onClick={() => setCountryOpen(false)} />
                    <div
                      className="absolute left-0 top-full z-20 mt-1 max-h-52 w-full overflow-y-auto rounded-xl"
                      style={{ background: COLORS.blackSoft, border: `1px solid rgba(var(--c-accent-rgb),0.25)` }}
                    >
                      {COUNTRIES.map((c) => (
                        <button
                          key={c}
                          type="button"
                          onClick={() => { setCountry(c); setCountryOpen(false); resetRegOtp(); }}
                          className="block w-full px-4 py-2 text-left text-sm hover:bg-white/10"
                          style={{ color: country === c ? COLORS.gold : "rgba(var(--c-text-rgb),0.85)" }}
                        >
                          {c}
                        </button>
                      ))}
                    </div>
                  </>
                )}
              </div>

              <label className="block">
                <FieldLabel show>
                  Phone number{" "}
                  <span style={{ color: "rgba(var(--c-text-rgb),0.35)" }}>
                    {isIndia ? "(we send your OTP here)" : "(optional)"}
                  </span>
                </FieldLabel>
                <input
                  type="tel"
                  placeholder={isIndia ? "Phone number (required)" : "Phone number (optional)"}
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="w-full rounded-lg border px-4 py-2.5 text-sm outline-none"
                  style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
                />
              </label>

              <label className="block">
                <FieldLabel show>
                  Date of birth{" "}
                  <span style={{ color: "rgba(var(--c-text-rgb),0.35)" }}>(used only for age-rated content)</span>
                </FieldLabel>
                <input
                  type="date"
                  aria-label="Date of birth"
                  max={new Date().toISOString().slice(0, 10)}
                  value={dob}
                  onChange={(e) => setDob(e.target.value)}
                  className="w-full rounded-lg border px-4 py-2.5 text-sm outline-none"
                  style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: dob ? COLORS.cream : "rgba(var(--c-text-rgb),0.4)", colorScheme: "dark" }}
                />
              </label>

              {isIndia && (
                <div>
                  <FieldLabel show>City</FieldLabel>
                  <CityDropdown value={city} onChange={setCity} />
                </div>
              )}

              {/* An invite code, for someone who was sent the code itself
                  rather than the link. A code arriving by link is picked
                  up from the URL and never shown here (see
                  shared/referralCode.js), so this starts filled in when
                  they came that way. Writing it straight to the pending
                  slot means registration itself needs no new field: the
                  claim runs on its own once the account exists. */}
              <label className="block">
                <span className="mb-1 block text-[11px] font-medium" style={{ color: "rgba(var(--c-text-rgb),0.55)" }}>
                  Invite code <span style={{ color: "rgba(var(--c-text-rgb),0.35)" }}>(optional)</span>
                </span>
                <input
                  type="text"
                  placeholder="Got a code from a friend?"
                  maxLength={16}
                  value={inviteCode}
                  onChange={(e) => {
                    const next = e.target.value.toUpperCase();
                    setInviteCode(next);
                    if (next.trim()) setPendingReferralCode(next.trim());
                    else clearPendingReferralCode();
                  }}
                  className="w-full rounded-lg border px-4 py-2.5 text-sm uppercase outline-none"
                  style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream, letterSpacing: "0.1em" }}
                />
              </label>
            </>
          )}

          {mode === "register" && isIndia && regOtpSent && (
            <>
              <p className="text-xs" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>
                We sent a verification code to {email}.
              </p>
              <input
                type="text"
                placeholder="Enter verification code"
                value={regOtpCode}
                onChange={(e) => setRegOtpCode(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
                className="rounded-lg border px-4 py-2.5 text-sm outline-none"
                style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: COLORS.cream }}
              />
              <button
                type="button"
                onClick={() => resetRegOtp()}
                className="self-start text-xs hover:opacity-80"
                style={{ color: "rgba(var(--c-text-rgb),0.5)" }}
              >
                Change details
              </button>
            </>
          )}

          {(formError || authError) && (
            <p className="text-xs font-medium" style={{ color: "#f87171" }}>{formError || authError}</p>
          )}

          <button
            disabled={!canSubmit || submitting || sendingOtp}
            onClick={handleSubmit}
            className="mt-1 rounded-full px-6 py-2.5 text-sm font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
            style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
          >
            {sendingOtp
              ? "Sending code…"
              : submitting
              ? mode === "login" ? "Logging in…" : mode === "forgot" ? "Sending…" : "Creating account…"
              : mode === "login" ? "Log in"
              : mode === "forgot" ? "Send reset link"
              : mode === "register" && isIndia && regOtpSent ? "Verify & Create account"
              : mode === "register" && isIndia ? "Send verification code"
              : "Create account"}
          </button>

          <div className="mt-1 flex items-center justify-end">
            {mode === "forgot" ? (
              <button
                onClick={() => { setFormError(""); setMode("login"); }}
                className="text-xs font-medium hover:opacity-90"
                style={{ color: COLORS.gold }}
              >
                Back to login
              </button>
            ) : (
              <button
                onClick={() => { setFormError(""); resetRegOtp(); setMode((m) => (m === "login" ? "register" : "login")); }}
                className="text-xs font-medium hover:opacity-90"
                style={{ color: COLORS.gold }}
              >
                {mode === "login" ? "New Registration" : "Already have an account? Log in"}
              </button>
            )
            }
          </div>
        </div>
        )}
      </div>
      </div>
    </div>
  );
}
// The caption above a form field. `show` is false on the login form,
// where two familiar boxes need no labelling, and true while
// registering, where seven do.
function FieldLabel({ show, children }) {
  if (!show) return null;
  return (
    <span className="mb-1 block text-[11px] font-medium" style={{ color: "rgba(var(--c-text-rgb),0.55)" }}>
      {children}
    </span>
  );
}

function GoogleMark({ className }) {
  return (
    <svg className={className} viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.3 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.1 8 3l5.7-5.7C34.5 6.1 29.5 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.7-.4-3.5z"/>
      <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.6 15.9 18.9 13 24 13c3.1 0 5.8 1.1 8 3l5.7-5.7C34.5 6.1 29.5 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/>
      <path fill="#4CAF50" d="M24 44c5.4 0 10.3-2.1 13.9-5.4l-6.4-5.4C29.4 34.7 26.8 36 24 36c-5.3 0-9.7-3.3-11.3-8l-6.5 5C9.6 39.6 16.3 44 24 44z"/>
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.3 4.1-4.2 5.4l6.4 5.4C40.9 36 44 30.8 44 24c0-1.3-.1-2.7-.4-3.5z"/>
    </svg>
  );
}

function FacebookMark({ className }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="#1877F2" xmlns="http://www.w3.org/2000/svg">
      <path d="M22 12a10 10 0 1 0-11.6 9.9v-7H7.9V12h2.5V9.8c0-2.5 1.5-3.9 3.8-3.9 1.1 0 2.2.2 2.2.2v2.4h-1.2c-1.2 0-1.6.8-1.6 1.6V12h2.8l-.4 2.9h-2.3v7A10 10 0 0 0 22 12z"/>
    </svg>
  );
}

const ROLE_DISPLAY_LABELS = { user: "User", content_creator: "Content Creator", plays_organiser: "Plays Organiser" };

function ProfileMenu({ profile, onPhotoChange, onClose, onNavigate, onLogout, hasFamily, onSwitchAccount, showOrganiserRequestLink, onRequestOrganiser }) {
  return (
    <>
      <div className="fixed inset-0 z-40" onClick={onClose} />
      <div
        className="absolute right-0 top-11 z-50 w-56 rounded-xl p-4 shadow-xl"
        style={{ background: COLORS.blackSoft, border: `1px solid rgba(var(--c-accent-rgb),0.2)` }}
      >
        <button
          type="button"
          onClick={() => { onNavigate?.("manageProfile"); onClose(); }}
          className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
          style={{ color: COLORS.gold }}
        >
          Manage Profile
        </button>
        {hasFamily && (
          <button
            type="button"
            onClick={() => { onSwitchAccount?.(); onClose(); }}
            className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
            style={{ color: COLORS.gold }}
          >
            Switch account
          </button>
        )}
        <button
          type="button"
          onClick={() => { onNavigate?.("history"); onClose(); }}
          className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
          style={{ color: COLORS.gold }}
        >
          Watch History
        </button>
        {!profile.isSubAccount && (
          <button
            type="button"
            onClick={() => { onNavigate?.("subscription"); onClose(); }}
            className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
            style={{ color: COLORS.gold }}
          >
            Subscription Plans
          </button>
        )}
        {!profile.isSubAccount && (
          <button
            type="button"
            onClick={() => { onNavigate?.("referEarn"); onClose(); }}
            className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
            style={{ color: COLORS.gold }}
          >
            Refer &amp; Earn
          </button>
        )}
        <button
          type="button"
          onClick={() => { onNavigate?.("help"); onClose(); }}
          className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
          style={{ color: COLORS.gold }}
        >
          Help Center
        </button>
        {(profile.role === "content_creator" || profile.role === "plays_organiser") && (
          <>
            {/* Plays Organiser now runs these three from the /admin portal (Organiser Add Video / Revenue / Organiser Event Listing), so the links are hidden for that role only. Content Creators still see them. Delete the role condition on a button to show it again. */}
            {profile.role !== "plays_organiser" && (
            <button
              type="button"
              onClick={() => { onNavigate?.("myVideos"); onClose(); }}
              className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
              style={{ color: COLORS.gold }}
            >
              My Video List
            </button>
            )}
            <button
              type="button"
              onClick={() => { onNavigate?.("myBookings"); onClose(); }}
              className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
              style={{ color: COLORS.gold }}
            >
              My Bookings
            </button>
            {profile.can_live_stream && (
              <button
                type="button"
                onClick={() => { onNavigate?.("myLiveStreams"); onClose(); }}
                className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
                style={{ color: COLORS.gold }}
              >
                My Live Events
              </button>
            )}
            {profile.role !== "plays_organiser" && (
            <button
              type="button"
              onClick={() => { onNavigate?.("revenue"); onClose(); }}
              className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
              style={{ color: COLORS.gold }}
            >
              Revenue
            </button>
            )}
            {profile.role !== "plays_organiser" && (
            <button
              type="button"
              onClick={() => { onNavigate?.("eventEnquiry"); onClose(); }}
              className="mb-3 block w-full text-left text-sm font-medium hover:opacity-90"
              style={{ color: COLORS.gold }}
            >
              Event Listing Enquiry
            </button>
            )}
          </>
        )}
        <div className="border-t pt-3" style={{ borderColor: "rgba(var(--c-text-rgb),0.12)" }}>
          <p className="text-sm font-medium" style={{ color: COLORS.cream }}>{profile.name || "—"}</p>
          <p className="mt-1 text-xs" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>{profile.email || "—"}</p>
          {profile.role && (
            <span className="mt-1.5 inline-block rounded-full px-2 py-0.5 text-[10px] font-medium" style={{ background: "rgba(var(--c-accent-rgb),0.12)", color: COLORS.gold }}>
              {ROLE_DISPLAY_LABELS[profile.role] || profile.role}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => {
            onLogout?.();
            onClose();
          }}
          className="mt-3 block w-full border-t pt-3 text-left text-sm font-medium hover:opacity-80"
          style={{ borderColor: "rgba(var(--c-text-rgb),0.12)", color: "rgba(var(--c-text-rgb),0.7)" }}
        >
          Log out
        </button>
      </div>
    </>
  );
}

function MovixMark({ className, style }) {
  return (
    <svg viewBox="0 0 256 256" className={className} style={style} xmlns="http://www.w3.org/2000/svg">
      <path d="M 128 128 C 128 198.692 70.692 256 0 256 C 0 185.308 57.308 128 128 128 Z M 128 128 C 198.692 128 256 185.308 256 256 C 185.308 256 128 198.692 128 128 Z M 0 0 C 70.692 0 128 57.308 128 128 C 57.308 128 0 70.692 0 0 Z M 256 0 C 256 70.692 198.692 128 128 128 C 128 57.308 185.308 0 256 0 Z" />
    </svg>
  );
}
