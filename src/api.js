// src/api.js
//
// All calls to the theomy backend go through here. Base URL is relative
// (/api/...) so it works whether you're on https://theomy.com in production
// or hitting a local backend via Vite's dev proxy — no env var needed.

const BASE_URL = "/api";

const TOKEN_KEY = "theomy_token";

// Lets the admin portal reuse the site's own pages (Organiser Add Video /
// Revenue / Event Listing — see admin/OrganiserSitePages.jsx) with the ADMIN
// token: the backend treats a plays_organiser admin token as its linked site
// account on those pages' endpoints. Returns undefined = "not overridden, use
// the site token" (everywhere outside /admin, so the site is unaffected);
// null/string = the token to use.
let tokenSource = null;
export function setTokenSource(fn) {
  tokenSource = fn;
}

export function getToken() {
  const overridden = tokenSource ? tokenSource() : undefined;
  if (overridden !== undefined) return overridden;
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function request(path, { method = "GET", body, auth = false } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (auth) {
    const token = getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${BASE_URL}${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });

  const data = await res.json().catch(() => ({}));

  if (!res.ok) {
    // FastAPI puts validation/auth errors in `detail` — a string for our
    // own HTTPException calls, but a LIST of Pydantic error objects (one
    // per invalid field) for schema validation failures (422s) like a
    // malformed email — those used to fall through to a useless generic
    // message instead of telling the person what to fix.
    const message = (() => {
      if (typeof data.detail === "string") return data.detail;
      if (Array.isArray(data.detail) && data.detail.length > 0) {
        const raw = typeof data.detail[0]?.msg === "string" ? data.detail[0].msg : null;
        // Pydantic v2 prefixes some messages with "Value error, " — that's
        // an implementation detail, not something to show the person.
        return raw ? raw.replace(/^Value error,\s*/i, "") : "Please check the highlighted field and try again.";
      }
      return "Something went wrong. Please try again.";
    })();

    // A logged-in request that comes back 401 while we're still holding
    // a token means the backend rejected THIS specific session — most
    // commonly, this same account just logged in elsewhere (see
    // User.active_session_token) and this token no longer matches.
    // Clearing it here (rather than only on next page load) means an
    // actively-open tab notices immediately instead of silently failing
    // requests with a dead token. AppContext listens for this event to
    // show the login modal with an explanation.
    // (Not when the admin token is in use — that must never wipe the site token.)
    if (auth && res.status === 401 && getToken() && !(tokenSource && tokenSource() !== undefined)) {
      setToken(null);
      window.dispatchEvent(new CustomEvent("auth:sessionEnded", { detail: message }));
    }

    throw new Error(message);
  }

  return data;
}

export function registerUser({ name, email, password, phone, country, otp, role, dateOfBirth, city }) {
  return request("/auth/register", {
    method: "POST",
    body: {
      name, email, password, phone: phone || null, country, otp: otp || null, role,
      date_of_birth: dateOfBirth, city: city || null,
    },
  });
}

// --- Demographics ("Complete your profile") — routers/auth.py ---

export function fetchDemographicsStatus() {
  return request("/auth/me/demographics-status", { auth: true });
}

export function completeDemographics({ date_of_birth, city }) {
  return request("/auth/me/demographics", {
    method: "PUT", auth: true,
    body: { date_of_birth, city: city || null },
  });
}

export function loginUser({ email, password }) {
  return request("/auth/login", {
    method: "POST",
    body: { email, password },
  });
}

export function sendOtp(phone, purpose) {
  return request("/auth/otp/send", {
    method: "POST",
    body: { phone, purpose },
  });
}

// Email-based OTP for India registration (Admin decision, Sept 2026) —
// replaces the old WhatsApp/phone OTP there. Phone is still collected and
// required for India (see registerUser above) but is no longer itself
// verified. OTP LOGIN ("Log in with OTP instead") is untouched and still
// uses sendOtp(phone, ...) above.
//
// Checks email — and phone, when given — for an existing account BEFORE
// sending anything (Admin decision, Sept 2026), so a duplicate is caught
// right at "Send verification code" instead of only after the person has
// received and typed back the email code. Also checks dateOfBirth, when
// given, against the same under-18 rule registerUser enforces below.
export function sendRegistrationEmailOtp(email, phone, dateOfBirth) {
  return request("/auth/otp/send-email", {
    method: "POST",
    body: { email, purpose: "registration", phone: phone || null, date_of_birth: dateOfBirth || null },
  });
}

export function loginWithOtp(phone, otp) {
  return request("/auth/login-otp", {
    method: "POST",
    body: { phone, otp },
  });
}

export function fetchCurrentUser() {
  return request("/auth/me", { auth: true });
}

export function updateCurrentUser({ name, email, phone }) {
  return request("/auth/me", {
    method: "PUT",
    auth: true,
    body: { name, email, phone },
  });
}

export function changePassword({ oldPassword, newPassword }) {
  return request("/auth/me/password", {
    method: "PUT",
    auth: true,
    body: { old_password: oldPassword, new_password: newPassword },
  });
}

// File upload — deliberately NOT using the shared `request()` helper above,
// since it always sets Content-Type: application/json. For multipart
// uploads the browser must set its own Content-Type (with the boundary),
// so we build this fetch call by hand.
export async function uploadProfilePhoto(file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/auth/me/photo`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });

  const data = await res.json().catch(() => ({}));

  if (!res.ok) {
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "Couldn't upload photo. Please try again.";
    throw new Error(message);
  }

  return data;
}

export function requestPasswordReset({ email }) {
  return request("/auth/forgot-password", {
    method: "POST",
    body: { email },
  });
}

export function resetPassword({ token, newPassword }) {
  return request("/auth/reset-password", {
    method: "POST",
    body: { token, new_password: newPassword },
  });
}

export async function createTicket({ subject, description, source = "complaint", imageFile }) {
  const token = getToken();
  const formData = new FormData();
  formData.append("subject", subject);
  formData.append("description", description || "");
  formData.append("source", source);
  if (imageFile) formData.append("image", imageFile);
  const res = await fetch(`${BASE_URL}/tickets`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't submit your request. Please try again.");
  }
  return data;
}

export function fetchTickets() {
  return request("/tickets", { auth: true });
}

export function createSubscription({ planName, durationLabel, screens, price }) {
  return request("/subscriptions", {
    method: "POST",
    auth: true,
    body: {
      plan_name: planName,
      duration_label: durationLabel,
      screens,
      price,
    },
  });
}

export function fetchMySubscription() {
  return request("/subscriptions/me", { auth: true });
}

// Full history — active AND past subscriptions, most recent first.
export function fetchSubscriptionHistory() {
  return request("/subscriptions", { auth: true });
}

// Empty until Phase 2 (Razorpay/Stripe checkout) exists.
export function fetchPaymentRecords() {
  return request("/payments", { auth: true });
}

export function fetchTaxConfig() {
  return request("/tax-config");
}

export function fetchExchangeRate() {
  return request("/exchange-rate");
}

export function createStripeCheckoutSession({ planName, durationLabel, screens, rewardPointsRequested }) {
  return request("/payments/stripe/create-checkout-session", {
    method: "POST",
    auth: true,
    body: {
      plan_name: planName,
      duration_label: durationLabel,
      screens,
      reward_points_requested: rewardPointsRequested,
    },
  });
}

export function confirmStripePayment(sessionId) {
  return request("/payments/stripe/confirm", {
    method: "POST",
    auth: true,
    body: { session_id: sessionId },
  });
}

export function fetchBlogs() {
  return request("/blogs");
}

export function fetchBlogPost(id) {
  return request(`/blogs/${id}`, { auth: true }); // auth optional server-side, but needed to populate liked_by_me when logged in
}

// A member writes a post. It goes to the admin review queue, never
// straight live — the server sets status "pending" and ignores any
// byline sent with it (the name comes from the account).
export function submitBlog({ title, excerpt, body }) {
  return request("/blogs", { method: "POST", auth: true, body: { title, excerpt, body } });
}

// This person's own submissions, in every state, each with its status
// and — if it was turned down — the reason.
export function fetchMyBlogs() {
  return request("/blogs/mine", { auth: true });
}

// Revising a post that hasn't gone live. Editing a REJECTED one puts
// it back in the queue and re-alerts the admins; editing a pending one
// doesn't, since it is already on their list. The server decides that,
// not this call.
export function updateMyBlog(id, { title, excerpt, body }) {
  return request(`/blogs/${id}`, { method: "PUT", auth: true, body: { title, excerpt, body } });
}

// The author's own cover picture, for a post not yet published.
// Built by hand like uploadProfilePhoto above and for the same reason:
// request() always sets Content-Type: application/json, and a
// multipart body needs the browser to set its own with the boundary.
export async function uploadMyBlogCover(id, file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/blogs/${id}/cover`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });

  const data = await res.json().catch(() => ({}));

  if (!res.ok) {
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "Couldn't upload that image. Please try again.";
    throw new Error(message);
  }

  return data;
}

export function toggleBlogLike(id) {
  return request(`/blogs/${id}/like`, { method: "POST", auth: true });
}

export function fetchBlogComments(id) {
  return request(`/blogs/${id}/comments`);
}

export function addBlogComment(id, content) {
  return request(`/blogs/${id}/comments`, { method: "POST", auth: true, body: { content } });
}

export function deleteBlogComment(blogId, commentId) {
  return request(`/blogs/${blogId}/comments/${commentId}`, { method: "DELETE", auth: true });
}

export function fetchCommunityRooms() {
  return request("/community/rooms");
}

export function createCommunityRoom(title) {
  return request("/community/rooms", {
    method: "POST",
    auth: true,
    body: { title },
  });
}

export function fetchCommunityRoom(roomId) {
  return request(`/community/rooms/${roomId}`, { auth: true });
}

export async function createRoomPost(roomId, text) {
  const token = getToken();
  const formData = new FormData();
  formData.append("text", text);

  const res = await fetch(`${BASE_URL}/community/rooms/${roomId}/posts`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't post. Please try again.");
  }
  return data;
}

export function createPostReply(roomId, postId, text) {
  return request(`/community/rooms/${roomId}/posts/${postId}/replies`, {
    method: "POST",
    auth: true,
    body: { text },
  });
}

export function togglePostLike(roomId, postId) {
  return request(`/community/rooms/${roomId}/posts/${postId}/like`, {
    method: "POST",
    auth: true,
  });
}

export function fetchOrganisers() {
  return request("/organisers");
}

export function fetchRevenueRate() {
  return request("/revenue-rate");
}

export function uploadVideo(payload) {
  return request("/videos", {
    method: "POST",
    auth: true,
    body: payload,
  });
}

// fetch() has no way to report upload progress — this is a real browser
// API gap, not something we're working around unnecessarily.
// XMLHttpRequest's upload.onprogress event is the standard, reliable way
// to get real percentage-complete during a large file upload, so this
// one call uses XHR instead of fetch specifically for that reason.
export function uploadVideoFile(videoId, file, onProgress) {
  return new Promise((resolve, reject) => {
    const token = getToken();
    const formData = new FormData();
    formData.append("file", file);

    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE_URL}/videos/${videoId}/upload-file`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100));
      }
    };

    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data);
      } else {
        reject(new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload video file. Please try again."));
      }
    };

    xhr.onerror = () => reject(new Error("Network error during upload. Please try again."));

    xhr.send(formData);
  });
}

// "Option A" — direct browser-to-Bunny resumable upload (see
// shared/tusUpload.js). fetchTusUploadCredentials mints short-lived,
// presigned credentials; confirmVideoUpload tells us the transfer
// actually finished (this is what flips has_file, not merely having
// requested credentials).
export async function fetchTusUploadCredentials(videoId) {
  return request(`/videos/${videoId}/tus-upload-credentials`, { method: "POST", auth: true });
}

export async function confirmVideoUpload(videoId) {
  return request(`/videos/${videoId}/confirm-upload`, { method: "POST", auth: true });
}

// Pressing Cancel mid-upload. The browser stops sending on its own; this
// is what takes the half-written file off Bunny, so an abandoned upload
// doesn't sit there costing storage. Only valid while the upload is
// unconfirmed — a finished file is deleted, not cancelled.
export async function cancelVideoUpload(videoId) {
  return request(`/videos/${videoId}/cancel-upload`, { method: "POST", auth: true });
}

// onStart hands the caller the XMLHttpRequest so a Cancel button can
// abort it. Aborting is all a trailer cancel needs: the backend creates
// the Bunny video only AFTER it has read the whole file (see
// _upload_trailer_to_bunny), so a cut-off upload never reaches Bunny and
// leaves nothing behind to delete.
export function uploadVideoTrailer(videoId, file, onProgress, onStart) {
  return new Promise((resolve, reject) => {
    const token = getToken();
    const formData = new FormData();
    formData.append("file", file);

    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE_URL}/videos/${videoId}/upload-trailer`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100));
      }
    };

    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data);
      } else {
        reject(new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload trailer. Please try again."));
      }
    };

    xhr.onerror = () => reject(new Error("Network error during upload. Please try again."));

    // abort() fires neither onload nor onerror, so without this the
    // promise would never settle and the caller's finally block would
    // never run. Named AbortError so a deliberate cancel can be told
    // apart from a real failure and shown no error message.
    xhr.onabort = () => {
      const err = new Error("Upload cancelled.");
      err.name = "AbortError";
      reject(err);
    };

    onStart?.(xhr);
    xhr.send(formData);
  });
}

export async function addVideoSubtitle(videoId, languageCode, languageLabel, file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("language_code", languageCode);
  formData.append("language_label", languageLabel);
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/videos/${videoId}/subtitles`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload subtitle. Please try again.");
  }
  return data;
}

export async function deleteVideoSubtitle(videoId, subtitleId) {
  const token = getToken();
  const res = await fetch(`${BASE_URL}/videos/${videoId}/subtitles/${subtitleId}`, {
    method: "DELETE",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't delete subtitle. Please try again.");
  }
  return data;
}

export async function uploadVideoPoster(videoId, file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/videos/${videoId}/upload-poster`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload poster. Please try again.");
  }
  return data;
}

export function fetchMyVideos() {
  return request("/videos/mine", { auth: true });
}

export function fetchPublishedVideos(section, { language, uploadedBy } = {}) {
  const params = new URLSearchParams();
  if (section) params.set("section", section);
  if (language) params.set("language", language);
  if (uploadedBy) params.set("uploaded_by", uploadedBy);
  const qs = params.toString();
  return request(`/videos${qs ? `?${qs}` : ""}`, { auth: true });
}

export function fetchVideoLanguages(section) {
  return request(`/videos/languages?section=${section}`);
}

export function fetchVideoStudios(section) {
  return request(`/videos/studios?section=${section}`);
}

export function fetchVideoById(videoId) {
  // auth: true only adds the Authorization header if a token exists —
  // logged-out viewers still get the video (poster/synopsis/cast), just
  // with has_access: false. This is what lets the backend tell a real
  // subscriber apart from someone who's merely logged in, so the player
  // can gate on actual subscription status, not just login state.
  return request(`/videos/${videoId}`, { auth: true });
}

// Pay-Per-Video checkout (Razorpay, India only) — mirrors
// createRazorpayOrder/verifyRazorpayPayment above but for a single
// video purchase instead of a subscription.
export function createVideoPurchaseOrder(videoId) {
  return request(`/videos/${videoId}/purchase/razorpay/create-order`, {
    method: "POST",
    auth: true,
  });
}

export function verifyVideoPurchasePayment({ purchaseId, razorpayOrderId, razorpayPaymentId, razorpaySignature }) {
  return request(`/videos/purchase/razorpay/verify`, {
    method: "POST",
    auth: true,
    body: {
      purchase_id: purchaseId,
      razorpay_order_id: razorpayOrderId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_signature: razorpaySignature,
    },
  });
}

// Pay-Per-Video purchase history — powers the "Pay-Per-Video" tab next
// to "Subscription & payment history" on the account page.
export function fetchMyVideoPurchases() {
  return request(`/videos/purchases/mine`, { auth: true });
}

// Phase 3 — called periodically by the player while a video is
// actually playing. session_seconds is cumulative WITHIN the current
// continuous play session (resets on replay), never summed across
// separate sessions — see VideoWatchRecord's docstring for why.
// playbackSessionToken (optional) also keeps this device's screens-
// limit slot alive — see fetchPlaybackSessionStart below.
export function sendWatchHeartbeat(videoId, segmentStartSeconds, segmentEndSeconds, playbackSessionToken) {
  return request(`/videos/${videoId}/watch-heartbeat`, {
    method: "POST",
    auth: true,
    body: {
      segment_start_seconds: segmentStartSeconds,
      segment_end_seconds: segmentEndSeconds,
      playback_session_token: playbackSessionToken || null,
    },
  });
}

// "Continue Watching" / History — saves where the viewer left off,
// approximated as wall-clock elapsed time since Play was pressed (same
// honest caveat as the revenue heartbeat; no real player-position API
// available through the Bunny embed). Called on the same interval as
// the revenue heartbeat, piggybacking the existing timer rather than
// adding a second one.
export function saveWatchProgress(videoId, positionSeconds) {
  return request(`/videos/${videoId}/progress`, {
    method: "POST",
    auth: true,
    body: { position_seconds: positionSeconds },
  });
}

export function fetchContinueWatching(section) {
  return request(`/videos/continue-watching/mine${section ? `?section=${section}` : ""}`, { auth: true });
}

export function fetchWatchHistory() {
  return request(`/videos/history/mine`, { auth: true });
}

// Screens-limit enforcement — one stable token per browser (see
// getPlaybackSessionToken below), checked/registered right before
// playback actually starts. allowed:false means this device would
// exceed the plan's screens count; the player should show `reason`
// instead of playing.
export function startPlaybackSession(videoId, sessionToken) {
  return request(`/videos/${videoId}/playback-session/start`, {
    method: "POST",
    auth: true,
    body: { session_token: sessionToken },
  });
}

export function endPlaybackSession(sessionToken) {
  return request(`/videos/playback-session/end`, {
    method: "POST",
    auth: true,
    body: { session_token: sessionToken },
  });
}

const PLAYBACK_SESSION_KEY = "theomy_playback_session_token";

// One stable id per browser — generated once, reused for every video
// this browser ever plays, so the backend can tell "this device is
// still watching" apart from "a different device started watching".
export function getPlaybackSessionToken() {
  let token = localStorage.getItem(PLAYBACK_SESSION_KEY);
  if (!token) {
    token = (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);
    localStorage.setItem(PLAYBACK_SESSION_KEY, token);
  }
  return token;
}

// Creator-facing "Content performance analytics" — per-video viewers,
// watch minutes, and revenue for videos the current user uploaded.
export function fetchMyContentPerformance() {
  return request(`/videos/content-performance/mine`, { auth: true });
}

export function fetchContentPerformanceBreakdown(videoId) {
  return request(`/videos/${videoId}/content-performance-breakdown`, { auth: true });
}

// Creator-facing Analytics — real event-log-backed revenue trend and
// viewer-by-country breakdown, scoped to this creator's own content
// (same data shape as the admin panel's platform-wide version).
export function fetchMyRevenueByDay(days = 30) {
  return request(`/videos/revenue/by-day/mine?days=${days}`, { auth: true });
}

export function fetchMyRevenueByCountry() {
  return request(`/videos/revenue/by-country/mine`, { auth: true });
}

// City / age-group breakdowns (Admin decision, Sept 2026) — same real,
// event-log-backed source as by-country, just grouped by the viewer's
// UserDemographics instead. City is India-only (see the backend schema's
// docstring); age_group is one of "18-24"/"25-34"/"35-44"/"45-54"/"55+",
// or "Unknown" for a viewer with no date of birth on file yet.
export function fetchMyRevenueByCity() {
  return request(`/videos/revenue/by-city/mine`, { auth: true });
}

export function fetchMyRevenueByAgeGroup() {
  return request(`/videos/revenue/by-age-group/mine`, { auth: true });
}

// Country > City > Age group tree (Admin decision, Sept 2026) — "of this
// city's viewers, which age group", which the three flat breakdowns above
// can't answer on their own. `mine` combines all of this creator's videos;
// the per-video version scopes to one (same ownership check as
// fetchContentPerformanceBreakdown above).
export function fetchMyRevenueGeoBreakdown() {
  return request(`/videos/revenue/geo-breakdown/mine`, { auth: true });
}

export function fetchVideoRevenueGeoBreakdown(videoId) {
  return request(`/videos/${videoId}/revenue/geo-breakdown`, { auth: true });
}

// Real, backend-persisted My List — replaces the old in-memory-only
// implementation that vanished on refresh/logout. Works uniformly for
// real videos and demo cards alike (see MyListItem's model docstring).
export function fetchMyList() {
  return request(`/my-list`, { auth: true });
}

export function toggleMyListItem({ id, title, image, meta, section }) {
  return request(`/my-list/toggle`, {
    method: "POST",
    auth: true,
    body: { item_id: id, title, image_url: image || null, meta: meta || null, section: section || null },
  });
}

export function removeMyListItem(itemId) {
  return request(`/my-list/${itemId}`, { method: "DELETE", auth: true });
}

// Real like toggle for a video — replaces the previously decorative
// thumbs-up button.
export function toggleVideoLike(videoId) {
  return request(`/videos/${videoId}/like/toggle`, { method: "POST", auth: true });
}

export function fetchPerson(personId) {
  return request(`/people/${personId}`);
}

export function createPerson(payload) {
  return request(`/people`, { method: "POST", auth: true, body: payload });
}

export function searchPeople(q) {
  return request(`/people/search?q=${encodeURIComponent(q)}`);
}

export async function uploadPersonPhoto(personId, file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/people/${personId}/upload-photo`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload photo. Please try again.");
  }
  return data;
}

export function fetchRevenueSummary() {
  return request("/revenue/summary", { auth: true });
}

export function requestWithdrawal(amountRupees) {
  return request("/revenue/withdrawals", {
    method: "POST",
    auth: true,
    body: { amount_rupees: amountRupees },
  });
}

export function fetchWithdrawalHistory() {
  return request("/revenue/withdrawals", { auth: true });
}

export async function submitEventEnquiry(fields, ticketTiers, files) {
  const token = getToken();
  const formData = new FormData();
  Object.entries(fields).forEach(([key, value]) => {
    if (value !== null && value !== undefined && value !== "") {
      formData.append(key, value);
    }
  });
  formData.append("ticket_tiers", JSON.stringify(ticketTiers));
  (files || []).forEach((file) => formData.append("files", file));

  const res = await fetch(`${BASE_URL}/event-enquiries`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't submit enquiry. Please try again.");
  }
  return data;
}

export function fetchMyEventEnquiries() {
  return request("/event-enquiries", { auth: true });
}

export async function uploadEventEnquiryPoster(enquiryId, file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${BASE_URL}/event-enquiries/${enquiryId}/upload-poster`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't upload poster. Please try again.");
  }
  return data;
}

export function fetchApprovedEvents() {
  return request("/event-enquiries/approved");
}

export function fetchPublicEvent(id) {
  return request(`/event-enquiries/${id}/public`);
}

// --- Event ticket booking (a show people physically attend) ---
//
// Unlike a subscription or a pay-per-view stream, this is a real-world
// service, so it is sold in the mobile app as well as here — see
// backend/app/routers/event_tickets.py.

// Open to everyone: the page shows "Sold out" before asking anyone to
// sign in.
export function fetchTicketAvailability(enquiryId) {
  return request(`/event-tickets/events/${enquiryId}/availability`);
}

export function createTicketBookingOrder({ enquiryId, tierId, quantity }) {
  return request(`/event-tickets/events/${enquiryId}/razorpay/create-order`, {
    method: "POST",
    auth: true,
    body: { tier_id: tierId, quantity },
  });
}

export function verifyTicketBookingPayment({ bookingId, razorpayOrderId, razorpayPaymentId, razorpaySignature }) {
  return request("/event-tickets/razorpay/verify", {
    method: "POST",
    auth: true,
    body: {
      booking_id: bookingId,
      razorpay_order_id: razorpayOrderId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_signature: razorpaySignature,
    },
  });
}

export function fetchMyTicketBookings() {
  return request("/event-tickets/mine", { auth: true });
}

// The QR is drawn server-side. An <img> can't send an Authorization
// header, and putting the token in the query string would leak it into
// server logs and Referer headers — so fetch the PNG properly and hand
// back a blob URL for the <img> to use. Revoke it when the page unmounts.
export async function fetchTicketQrObjectUrl(bookingId) {
  const res = await fetch(`${BASE_URL}/event-tickets/${bookingId}/qr.png`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  });
  if (!res.ok) throw new Error("Couldn't load the QR code.");
  return URL.createObjectURL(await res.blob());
}

// Where to send a donation: the organiser's QR and bank details.
// Login-only on the server — the directory is public, the account
// number is not.
export function fetchOrganiserDonationDetails(organiserUserId) {
  return request(`/organisers/${organiserUserId}/donation-details`, { auth: true });
}

export function createDonationOrder({ organiserUserId, amount }) {
  return request("/donations/razorpay/create-order", {
    method: "POST",
    auth: true,
    body: { organiser_user_id: organiserUserId, amount },
  });
}

export function verifyDonationPayment({ donationId, razorpayOrderId, razorpayPaymentId, razorpaySignature }) {
  return request("/donations/razorpay/verify", {
    method: "POST",
    auth: true,
    body: {
      donation_id: donationId,
      razorpay_order_id: razorpayOrderId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_signature: razorpaySignature,
    },
  });
}

// Reward points: how many a purchase earns, and what one point is worth
// (point_value_rupees — 1 means 1 point = ₹1, 0.1 means 10 points = ₹1).
// Public, no auth: the checkout needs it to show the right discount.
export function fetchRewardConfig() {
  return request("/reward-config");
}

// --- Refer & Earn ---

// This user's own code and share link, plus how their referrals are
// going. Issues a fresh code if theirs has run out, so it always
// returns something usable.
export function fetchMyReferral() {
  return request("/referrals/me", { auth: true });
}

// Send the invite to one email address or WhatsApp number.
export function shareReferral({ channel, to }) {
  return request("/referrals/share", { method: "POST", auth: true, body: { channel, to } });
}

// Record that this (new) account arrived through someone's code. Nobody
// is paid until this account takes its first subscription. Resolves with
// { claimed: false, reason } for the ordinary refusals — a stale link
// shouldn't throw an error at someone who has just signed up.
export function claimReferral(code) {
  return request("/referrals/claim", { method: "POST", auth: true, body: { code } });
}

export function createRazorpayOrder({ planName, durationLabel, screens, rewardPointsRequested }) {
  return request("/payments/razorpay/create-order", {
    method: "POST",
    auth: true,
    body: {
      plan_name: planName,
      duration_label: durationLabel,
      screens,
      reward_points_requested: rewardPointsRequested,
    },
  });
}

export function verifyRazorpayPayment({ paymentId, razorpayOrderId, razorpayPaymentId, razorpaySignature }) {
  return request("/payments/razorpay/verify", {
    method: "POST",
    auth: true,
    body: {
      payment_id: paymentId,
      razorpay_order_id: razorpayOrderId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_signature: razorpaySignature,
    },
  });
}

// UPI Autopay (auto-renew) — Razorpay Recurring Payments. The customer
// approves a CEILING once in their UPI app (max_amount, returned by
// /create and shown to them by their bank), and the server then raises
// each debit itself for whatever that cycle actually costs. Checkout is
// therefore an ORDER with recurring: 1, not a subscription id.
// Read-only price preview for the checkout box. Same server code that
// /autopay/create prices with, so what the customer is shown and what
// they are charged cannot drift apart.
export function fetchAutopayQuote({ planName, durationLabel, screens, useRewardPoints = false }) {
  const q = new URLSearchParams({
    plan_name: planName,
    duration_label: durationLabel,
    screens: String(screens),
    use_reward_points: String(useRewardPoints),
  });
  return request(`/payments/autopay/quote?${q.toString()}`, { auth: true });
}

export function createAutopaySubscription({ planName, durationLabel, screens, useRewardPoints = false }) {
  return request("/payments/autopay/create", {
    method: "POST",
    auth: true,
    body: {
      plan_name: planName,
      duration_label: durationLabel,
      screens,
      use_reward_points: useRewardPoints,
    },
  });
}

export function verifyAutopayPayment({ mandateId, razorpayPaymentId, razorpayOrderId, razorpaySignature }) {
  return request("/payments/autopay/verify", {
    method: "POST",
    auth: true,
    body: {
      mandate_id: mandateId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_order_id: razorpayOrderId,
      razorpay_signature: razorpaySignature,
    },
  });
}

export function fetchMyAutopay() {
  return request("/payments/autopay/me", { auth: true });
}

export function cancelMyAutopay() {
  return request("/payments/autopay/cancel", { method: "POST", auth: true });
}

// Public, no auth — used to build the nav (top-level items + Category
// dropdown) from the database instead of a hardcoded array.
export function fetchMenus() {
  return request("/menus");
}

// The live category list — sourced from the same public Menu table
// TopNav.jsx already uses for the site's Category dropdown, so this is
// literally the same data, not a second source of truth. Used
// everywhere a category picker/checkbox list needs to reflect whatever
// an admin has configured under Admin > Categories, without a redeploy.
export async function fetchCategoryOptions() {
  const menus = await fetchMenus();
  const parent = menus.find((m) => m.label === "Category" && !m.parent_menu_id);
  if (!parent) return [];
  return menus
    .filter((m) => m.parent_menu_id === parent.id)
    .sort((a, b) => a.display_order - b.display_order)
    .map((m) => m.category_param || m.label);
}

// AI recommendations — "More like this" (content similarity via
// Voyage AI embeddings) and "Recommended for you" (personalized,
// blends content similarity with real watch/like history + a
// popularity fallback for viewers with no history yet).
export function fetchMoreLikeThis(videoId) {
  return request(`/videos/${videoId}/recommendations`, { auth: true });
}

export function fetchRecommendedForMe() {
  return request(`/videos/recommendations/for-me`, { auth: true });
}

// Public, no auth — the plan catalog (Play/Archive/Both pricing, features)
// from the database instead of a hardcoded array.
export function fetchSubscriptionPlans() {
  return request("/subscription-plans");
}

export function fetchSubscriptionDurations() {
  return request("/subscription-durations");
}

// Full-page redirects — these aren't fetch calls, the browser needs to
// actually navigate so Google/Facebook's login screen can load.
export function redirectToGoogleLogin() {
  window.location.href = `${BASE_URL}/auth/google/login`;
}

export function redirectToFacebookLogin() {
  window.location.href = `${BASE_URL}/auth/facebook/login`;
}

// Real search — title, description, category, cast, and crew name.
// Plain SQL text matching, not AI — see routers/videos.py's
// search_videos for why a name search shouldn't be semantic.
export function searchVideos(q, section) {
  const params = new URLSearchParams({ q });
  if (section) params.set("section", section);
  return request(`/videos/search?${params.toString()}`, { auth: true });
}

// Live streaming — creator/organiser side (requires can_live_stream)
// and public viewing side. See routers/live_streams.py.
// Pay Per Streaming checkout — same two-step Razorpay shape as the
// pay-per-video pair above (create order, then verify the signature
// server-side). No subscription prerequisite: a ticketed show is sold
// to anyone signed in.
export function createLiveStreamPurchaseOrder(liveStreamId) {
  return request(`/videos/live/${liveStreamId}/purchase/razorpay/create-order`, {
    method: "POST",
    auth: true,
  });
}

export function verifyLiveStreamPurchasePayment({ purchaseId, razorpayOrderId, razorpayPaymentId, razorpaySignature }) {
  return request(`/videos/live/purchase/razorpay/verify`, {
    method: "POST",
    auth: true,
    body: {
      purchase_id: purchaseId,
      razorpay_order_id: razorpayOrderId,
      razorpay_payment_id: razorpayPaymentId,
      razorpay_signature: razorpaySignature,
    },
  });
}

export function createMyLiveStream(title, description, extra = {}) {
  // `extra` carries the scheduling/monetization half of the form — see
  // shared/LiveEventFields.jsx's liveEventPayload(), which builds it.
  return request(`/videos/live`, {
    method: "POST",
    auth: true,
    body: { title, description: description || null, ...extra },
  });
}

export function fetchMyLiveStreams() {
  return request(`/videos/live/mine`, { auth: true });
}

export function updateMyLiveStream(liveStreamId, updates) {
  // Organiser edits their OWN event — same shape the admin PUT takes,
  // scoped server-side by uploaded_by_user_id.
  return request(`/videos/live/${liveStreamId}`, {
    method: "PUT",
    auth: true,
    body: updates,
  });
}

export function endMyLiveStream(liveStreamId) {
  return request(`/videos/live/${liveStreamId}/end`, { method: "POST", auth: true });
}

// TEMPORARY / TEST-ONLY — flips a stream to "active" without any real
// broadcast, purely for previewing the Live Now UI. Remove once real
// Mux end-to-end broadcasting has been tested.
export function simulateStartMyLiveStream(liveStreamId) {
  return request(`/videos/live/${liveStreamId}/simulate-start`, { method: "POST", auth: true });
}

export function deleteMyLiveStream(liveStreamId) {
  return request(`/videos/live/${liveStreamId}`, { method: "DELETE", auth: true });
}

// Public — currently-active live streams. auth:true attaches the
// token only when one exists, same pattern as fetchVideoById: a
// logged-out visitor still sees the list, just without a playback_url.
export function fetchActiveLiveStreams(section, includeUpcoming = false) {
  // Without includeUpcoming this stays exactly what it always was —
  // currently-broadcasting events only. Pass it to also get announced
  // shows whose promote-from date has arrived (Live & Upcoming page,
  // floating badge). auth is optional server-side: a signed-out
  // visitor gets the listing, just never a playback_url.
  const params = new URLSearchParams();
  if (section) params.set("section", section);
  if (includeUpcoming) params.set("include_upcoming", "true");
  const qs = params.toString();
  return request(`/videos/live${qs ? `?${qs}` : ""}`, { auth: true });
}

export function fetchSpecialCategories(section) {
  return request(`/special-categories?section=${section}`, { auth: true });
}

export function fetchLiveStream(liveStreamId) {
  return request(`/videos/live/${liveStreamId}`, { auth: true });
}

export function submitOrganiserRequest(payload) {
  return request("/organiser-requests", { method: "POST", auth: true, body: payload });
}

export function fetchMyOrganiserRequestStatus() {
  return request("/organiser-requests/mine", { auth: true });
}

export function fetchMyDonationRegistrationStatus() {
  return request("/donation-registrations/mine", { auth: true });
}

// The organiser's own registration, values included — what the Edit
// form pre-fills from. (fetchMyDonationRegistrationStatus only answers
// "do you have one and what state is it in".)
export function fetchMyDonationRegistrationDetails() {
  return request("/donation-registrations/mine/details", { auth: true });
}

// Changing where donations go takes effect immediately; it does not send
// the registration back for approval. See the endpoint's docstring.
export async function updateMyPaymentDetails({ accountNumber, ifscCode, qrCodeFile }) {
  const token = getToken();
  const formData = new FormData();
  formData.append("account_number", accountNumber || "");
  formData.append("ifsc_code", ifscCode || "");
  if (qrCodeFile) formData.append("qr_code", qrCodeFile);
  const res = await fetch(`${BASE_URL}/donation-registrations/mine/payment-details`, {
    method: "PATCH",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't save your payment details.");
  }
  return data;
}

export async function submitDonationRegistration({ groupName, accountNumber, ifscCode, qrCodeFile, documentFile }) {
  const token = getToken();
  const formData = new FormData();
  formData.append("group_name", groupName);
  formData.append("account_number", accountNumber || "");
  formData.append("ifsc_code", ifscCode || "");
  if (qrCodeFile) formData.append("qr_code", qrCodeFile);
  if (documentFile) formData.append("document", documentFile);
  const res = await fetch(`${BASE_URL}/donation-registrations`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't submit your registration. Please try again.");
  }
  return data;
}

export function deactivateMyDonationRegistration() {
  return request("/donation-registrations/mine/deactivate", { method: "PATCH", auth: true });
}

export async function deleteMyDonationRegistration() {
  const token = getToken();
  const res = await fetch(`${BASE_URL}/donation-registrations/mine`, {
    method: "DELETE",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't delete your registration. Please try again.");
  }
}

// --- Family sub-accounts (Manage Profile) ---

export function fetchMySubAccounts() {
  return request("/sub-accounts/mine", { auth: true });
}

export function fetchMyParent() {
  return request("/sub-accounts/my-parent", { auth: true });
}

export function createSubAccount({ name, email, password, isMinor }) {
  return request("/sub-accounts", { method: "POST", auth: true, body: { name, email, password, is_minor: isMinor } });
}

export function deactivateSubAccount(subAccountId) {
  return request(`/sub-accounts/${subAccountId}/deactivate`, { method: "PATCH", auth: true });
}

// The parent changing whether a family account is for someone under 18.
// Turning it OFF needs the Family PIN when the family has one set — the
// server decides that, not this call: send no pin first, and a 400
// asking for the PIN is the signal to prompt for it. Turning it back ON
// never needs one.
export function setSubAccountMinor(subAccountId, { isMinor, pin } = {}) {
  const body = { is_minor: isMinor };
  if (pin) body.pin = pin;
  return request(`/sub-accounts/${subAccountId}/minor`, { method: "PATCH", auth: true, body });
}

// --- Family account switching ("Who's watching?") — routers/family.py ---
// Wrong PINs come back as 400 ("Incorrect PIN. N attempts left.") and the
// lockout as 429 — deliberately never 401, which request() above treats as
// "your session ended" and would log the person out.

export function fetchFamilyAccounts() {
  return request("/family/accounts", { auth: true });
}

// Returns { access_token, user } — same shape as login. `pin` is needed only
// when switching from a family member back into the main account.
export function switchFamilyAccount(targetId, pin) {
  return request("/family/switch", { method: "POST", auth: true, body: { target_id: targetId, ...(pin ? { pin } : {}) } });
}

// First PIN: just newPin. Changing it: currentPin too.
export function setFamilyPin({ newPin, currentPin }) {
  return request("/family/pin", { method: "PUT", auth: true, body: { new_pin: newPin, ...(currentPin ? { current_pin: currentPin } : {}) } });
}

// --- Page Heroes (Plays/Archive/Community/Ticketing banner, admin-managed) ---

export function fetchPageHero(pageKey) {
  return request(`/page-heroes/${pageKey}`);
}

// --- Theater Hero Slides (TheaterHero.jsx carousel, admin-managed) ---

export function fetchTheaterHeroSlides() {
  return request("/theater-hero-slides");
}

// --- Archive Hero Slides (ArchiveHero.jsx carousel, admin-managed) ---

export function fetchArchiveHeroSlides() {
  return request("/archive-hero-slides");
}

// --- Site Content (About/Contact/Privacy/Terms/Cookies + FAQs) ---

export function fetchSitePage(slug) {
  return request(`/site-pages/${slug}`);
}

export function fetchFaqs() {
  return request("/faqs");
}

// --- Ad Banners (top-of-page promo carousel, admin-managed) ---

export function fetchAdBanners(pageKey) {
  return request(`/ad-banners?page=${pageKey}`);
}

// --- Organiser Profile ("About [Organisation]" sections on Manage Profile) ---

export function fetchMyOrganiserSections() {
  return request("/organiser-profile/sections", { auth: true });
}

export function createMyOrganiserSection({ title, contentHtml }) {
  return request("/organiser-profile/sections", {
    method: "POST", auth: true, body: { title, content_html: contentHtml },
  });
}

export function updateMyOrganiserSection(sectionId, { title, contentHtml }) {
  return request(`/organiser-profile/sections/${sectionId}`, {
    method: "PUT", auth: true, body: { title, content_html: contentHtml },
  });
}

export function deleteMyOrganiserSection(sectionId) {
  return request(`/organiser-profile/sections/${sectionId}`, { method: "DELETE", auth: true });
}

export function fetchOrganiserProfileSections(userId) {
  return request(`/organiser-profile/${userId}/sections`);
}

export async function uploadMyStudioCoverImage(file) {
  const token = getToken();
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${BASE_URL}/organiser-profile/cover-image`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });

  const data = await res.json().catch(() => ({}));

  if (!res.ok) {
    const message =
      typeof data.detail === "string"
        ? data.detail
        : "Couldn't upload cover image. Please try again.";
    throw new Error(message);
  }

  return data;
}

export function fetchStudioCoverImage(userId) {
  return request(`/organiser-profile/${userId}/cover`);
}

// The site's own marks — currently just the header logo. Public and
// unauthenticated, because the header is drawn on every page before
// anyone logs in. Never 404s: no logo set returns { logo_url: null },
// which the header reads as "use the built-in mark".
export function fetchBranding() {
  return request("/branding");
}
