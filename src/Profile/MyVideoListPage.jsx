import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, Video, Plus, Trash2, ChevronDown, Upload, CheckCircle2, Clapperboard, IndianRupee, Megaphone, VolumeX, Play, ImagePlus, Users, Film } from "lucide-react";
import { COLORS, CTA_GRADIENT, CTA_TEXT_COLOR } from "../theme";
import { uploadVideo, uploadVideoTrailer, addVideoSubtitle, deleteVideoSubtitle, uploadVideoPoster, uploadPersonPhoto, createPerson, fetchMyVideos, fetchTusUploadCredentials, confirmVideoUpload, cancelVideoUpload } from "../api";
import { startResumableVideoUpload } from "../shared/tusUpload";
import { LANGUAGE_OPTIONS } from "../shared/languages";
import SubtitleManager from "../shared/SubtitleManager";
import PersonAutocomplete from "../shared/PersonAutocomplete";
import FilePreview from "../shared/FilePreview";
import PersonFormFields, { EMPTY_PERSON_FORM } from "../shared/PersonFormFields";
import { SECTION_LABELS, sectionLabel } from "../shared/sectionLabels";
import { AGE_RATINGS, AGE_RATING_DROPDOWN_LABELS, ageRatingLabel } from "../shared/ageRatings";


const inputStyle = {
  width: "100%",
  borderRadius: 10,
  border: "1px solid rgba(var(--c-text-rgb),0.15)",
  background: "rgba(var(--c-text-rgb),0.05)",
  color: COLORS.cream,
  padding: "10px 14px",
  fontSize: 14,
  outline: "none",
};

const labelStyle = {
  marginBottom: 6,
  display: "block",
  fontSize: 12,
  fontWeight: 600,
  textTransform: "uppercase",
  letterSpacing: "0.03em",
  color: "rgba(var(--c-text-rgb),0.5)",
};

const STATUS_STYLES = {
  pending: { bg: "rgba(var(--c-accent-rgb),0.15)", color: "var(--c-accent)" },
  published: { bg: "rgba(111,207,151,0.15)", color: "#6FCF97" },
  rejected: { bg: "rgba(248,113,113,0.15)", color: "#f87171" },
};

function makeEmptyTier() {
  // Creators no longer set their own revenue-share rate (see the
  // hidden Revenue-Share Tiers section below) — this default (1
  // minute to unlimited, a placeholder rate) is what actually gets
  // submitted silently. Admin sets the real rate during review, via
  // Admin > Video Review's Edit form, which still has this field.
  return { key: Math.random().toString(36).slice(2), min_minutes: "1", max_minutes: "", rate_per_minute_inr: "1.20" };
}
function makeEmptyCast() {
  return { key: Math.random().toString(36).slice(2), person_id: null, name: "", character_role: "" };
}
function makeEmptyCrew() {
  return { key: Math.random().toString(36).slice(2), person_id: null, role: "", name: "" };
}

function Dropdown({ label, value, options, onChange, placeholder, capitalizeOptions, labels }) {
  const show = (v) => (labels && labels[v]) || v;
  const [open, setOpen] = useState(false);
  return (
    <div>
      <label style={labelStyle}>{label}</label>
      <div className="relative">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className={`flex w-full items-center justify-between rounded-lg border px-4 py-2.5 text-left text-sm ${capitalizeOptions ? "capitalize" : ""}`}
          style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", background: "rgba(var(--c-text-rgb),0.05)", color: value ? COLORS.cream : "rgba(var(--c-text-rgb),0.4)" }}
        >
          {value ? show(value) : placeholder}
          <ChevronDown className={`h-4 w-4 flex-shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
        </button>
        {open && (
          <>
            <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
            <div className={`absolute left-0 top-full z-20 mt-1 max-h-52 w-full overflow-y-auto rounded-xl ${capitalizeOptions ? "capitalize" : ""}`} style={{ background: COLORS.blackSoft, border: "1px solid rgba(var(--c-accent-rgb),0.25)" }}>
              {options.map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => { onChange(opt); setOpen(false); }}
                  className="block w-full px-4 py-2.5 text-left text-sm hover:bg-white/10"
                  style={{ color: value === opt ? COLORS.gold : "rgba(var(--c-text-rgb),0.85)" }}
                >
                  {show(opt)}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export default function MyVideoListPage({ onBack }) {
  const [videos, setVideos] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showUpload, setShowUpload] = useState(false);

  const [form, setForm] = useState({
    title: "", description: "", section: "play", categories: [], release_year: String(new Date().getFullYear()), age_rating: "", languages: [],
    has_ads: true, monetization_type: "subscription_only", price_inr: "", price_usd: "",
  });
  const [tiers, setTiers] = useState([makeEmptyTier()]);
  const [cast, setCast] = useState([]);
  const [crew, setCrew] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  // "New Profile" — same full profile form as Admin > Cast/Crew Master,
  // reachable from Cast/Crew here so organisers aren't limited to a
  // bare name; newProfileTarget is which list ("cast"/"crew") the
  // created person gets appended to.
  const [newProfileTarget, setNewProfileTarget] = useState(null);
  const [newProfileForm, setNewProfileForm] = useState(EMPTY_PERSON_FORM);
  const [newProfilePhoto, setNewProfilePhoto] = useState(null);
  const [creatingProfile, setCreatingProfile] = useState(false);
  const [newProfileError, setNewProfileError] = useState("");

  const [uploadingFileFor, setUploadingFileFor] = useState(null);
  const [hoveredVideoId, setHoveredVideoId] = useState(null);
  const [playingVideoId, setPlayingVideoId] = useState(null);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [cancellingUpload, setCancellingUpload] = useState(false);
  // The live tus upload, so Cancel can stop it. A ref, not state: it
  // isn't rendered and must not re-render the page on every chunk.
  const uploadControlRef = useRef(null);
  const [fileUploadError, setFileUploadError] = useState("");
  const [uploadingPosterFor, setUploadingPosterFor] = useState(null);
  const [uploadingPhotoFor, setUploadingPhotoFor] = useState(null);

  const loadVideos = () => {
    setLoading(true);
    fetchMyVideos().then(setVideos).catch(() => setVideos([])).finally(() => setLoading(false));
  };

  useEffect(() => { loadVideos(); }, []);

  const update = (field) => (e) => setForm((f) => ({ ...f, [field]: e.target.value }));

  // Word-count-limited text change handler — used for Description
  // (200 words). Rejects the keystroke outright once at the limit,
  // rather than silently truncating after the fact, so the cursor
  // never jumps around mid-typing.
  const updateWithWordLimit = (field, maxWords) => (e) => {
    const value = e.target.value;
    const wordCount = value.trim() ? value.trim().split(/\s+/).length : 0;
    if (wordCount > maxWords) return;
    setForm((f) => ({ ...f, [field]: value }));
  };
  const toggleLanguage = (lang) => setForm((f) => {
    const has = f.languages.includes(lang);
    return has ? { ...f, languages: f.languages.filter((l) => l !== lang) } : { ...f, languages: [...f.languages, lang] };
  });

  const updateTier = (key, field, value) => setTiers((list) => list.map((t) => (t.key === key ? { ...t, [field]: value } : t)));
  const addTier = () => tiers.length < 5 && setTiers((list) => [...list, makeEmptyTier()]);
  const removeTier = (key) => setTiers((list) => (list.length > 1 ? list.filter((t) => t.key !== key) : list));

  const updateCast = (key, field, value) => setCast((list) => list.map((c) => (c.key === key ? { ...c, [field]: value } : c)));
  const addCast = () => cast.length < 10 && setCast((list) => [...list, makeEmptyCast()]);
  const removeCast = (key) => setCast((list) => list.filter((c) => c.key !== key));

  const updateCrew = (key, field, value) => setCrew((list) => list.map((c) => (c.key === key ? { ...c, [field]: value } : c)));
  const addCrew = () => crew.length < 5 && setCrew((list) => [...list, makeEmptyCrew()]);
  const removeCrew = (key) => setCrew((list) => list.filter((c) => c.key !== key));

  const handleCreateNewProfile = async () => {
    if (!newProfileForm.name.trim()) return;
    setNewProfileError("");
    setCreatingProfile(true);
    try {
      let person = await createPerson({
        ...newProfileForm,
        date_of_birth: newProfileForm.date_of_birth ? new Date(newProfileForm.date_of_birth).toISOString() : null,
      });
      if (newProfilePhoto) {
        try {
          person = await uploadPersonPhoto(person.id, newProfilePhoto);
        } catch (photoErr) {
          // Profile is already created at this point — don't block the
          // rest of the flow on this; just let them know the photo needs
          // a retry (they can add it later, same as any other profile).
          alert(photoErr.message || "Profile created, but the photo couldn't be uploaded. You can add it later.");
        }
      }
      if (newProfileTarget === "crew" && crew.length < 5) {
        setCrew((list) => [...list, { ...makeEmptyCrew(), person_id: person.id, name: person.name }]);
      } else if (cast.length < 10) {
        setCast((list) => [...list, { ...makeEmptyCast(), person_id: person.id, name: person.name }]);
      }
      setNewProfileForm(EMPTY_PERSON_FORM);
      setNewProfilePhoto(null);
      setNewProfileTarget(null);
    } catch (err) {
      setNewProfileError(err.message || "Couldn't create profile.");
    } finally {
      setCreatingProfile(false);
    }
  };

  const isPayPerVideo = form.monetization_type === "pay_per_video";
  const tiersValid = tiers.every((t) => t.min_minutes !== "" && Number(t.rate_per_minute_inr) > 0);
  const pricingValid = !isPayPerVideo || (Number(form.price_inr) > 0 && Number(form.price_usd) > 0);
  const canSubmit = form.title.trim() && form.release_year && form.age_rating && tiersValid && pricingValid;

  const resetForm = () => {
    setForm({ title: "", description: "", section: "play", categories: [], release_year: String(new Date().getFullYear()), age_rating: "", languages: [], has_ads: true, monetization_type: "subscription_only", price_inr: "", price_usd: "" });
    setTiers([makeEmptyTier()]);
    setCast([]);
    setCrew([]);
  };

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setError("");
    setSubmitting(true);
    try {
      const filteredCast = cast.filter((c) => c.name.trim());
      const filteredCrew = crew.filter((c) => c.role.trim() && c.name.trim());

      const payload = {
        title: form.title.trim(),
        description: form.description.trim() || null,
        section: form.section,
        categories: form.categories,
        release_year: Number(form.release_year),
        age_rating: form.age_rating,
        languages: form.languages.length > 0 ? form.languages : null,
        has_ads: form.has_ads,
        monetization_type: form.monetization_type,
        price_inr: isPayPerVideo ? Number(form.price_inr) : null,
        price_usd: isPayPerVideo ? Number(form.price_usd) : null,
        revenue_tiers: tiers.map((t) => ({
          min_minutes: Number(t.min_minutes),
          max_minutes: t.max_minutes === "" ? null : Number(t.max_minutes),
          rate_per_minute_inr: Number(t.rate_per_minute_inr),
        })),
        cast: filteredCast.map((c) => ({
          person_id: c.person_id, name: c.name.trim(), character_role: c.character_role.trim() || null,
        })),
        crew: filteredCrew.map((c) => ({
          person_id: c.person_id, role: c.role.trim(), name: c.name.trim(),
        })),
      };
      const created = await uploadVideo(payload);

      resetForm();
      setShowUpload(false);
      loadVideos();
    } catch (err) {
      setError(err.message || "Couldn't submit video. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  const formatDate = (iso) => new Date(iso).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });

  const handleFileSelect = (videoId, e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileUploadError("");
    setUploadProgress(0);
    setCancellingUpload(false);
    setUploadingFileFor(videoId);
    uploadControlRef.current = startResumableVideoUpload({
      file,
      getCredentials: () => fetchTusUploadCredentials(videoId),
      confirmUpload: () => confirmVideoUpload(videoId),
      onProgress: (pct) => setUploadProgress(pct),
      onSuccess: () => {
        setUploadingFileFor(null);
        setUploadProgress(0);
        uploadControlRef.current = null;
        loadVideos();
      },
      onError: (message) => {
        setFileUploadError(message || "Couldn't upload video file. Please try again.");
        setUploadingFileFor(null);
        setUploadProgress(0);
        uploadControlRef.current = null;
      },
    });
  };

  // Cancel while the file is still going up. The browser stops sending,
  // and the part Bunny already has is deleted, so an abandoned 900MB
  // attempt doesn't sit there. The card goes back to "Upload video file"
  // either way — a stuck progress bar would be worse than a warning.
  const handleCancelUpload = async (videoId) => {
    setCancellingUpload(true);
    uploadControlRef.current?.abort();
    uploadControlRef.current = null;
    try {
      await cancelVideoUpload(videoId);
      setFileUploadError("");
    } catch (err) {
      setFileUploadError(err.message || "Upload stopped, but the partial file may still be on the video server.");
    } finally {
      setUploadingFileFor(null);
      setUploadProgress(0);
      setCancellingUpload(false);
    }
  };

  const [uploadingTrailerFor, setUploadingTrailerFor] = useState(null);
  const [trailerUploadProgress, setTrailerUploadProgress] = useState(0);
  const [trailerUploadError, setTrailerUploadError] = useState("");
  // The live trailer request, so Cancel can abort it.
  const trailerXhrRef = useRef(null);

  const handleTrailerSelect = async (videoId, e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setTrailerUploadError("");
    setTrailerUploadProgress(0);
    setUploadingTrailerFor(videoId);
    try {
      await uploadVideoTrailer(videoId, file, (pct) => setTrailerUploadProgress(pct), (xhr) => { trailerXhrRef.current = xhr; });
      loadVideos();
    } catch (err) {
      // A cancel isn't a failure — handleCancelTrailer has already
      // reset the panel, so there is nothing to report.
      if (err.name !== "AbortError") {
        setTrailerUploadError(err.message || "Couldn't upload trailer. Please try again.");
      }
    } finally {
      trailerXhrRef.current = null;
      setUploadingTrailerFor(null);
      setTrailerUploadProgress(0);
    }
  };

  // Cancel a trailer that is still going up. Unlike the main video file
  // this needs no server call: the backend only creates the Bunny video
  // after it has read the whole file, so a cut-off upload leaves nothing
  // behind. Once the bar reaches 100% the bytes are all with our server
  // and it will finish the Bunny side regardless, so the button is
  // hidden from that point rather than promising something it can't do.
  const handleCancelTrailer = () => {
    trailerXhrRef.current?.abort();
    trailerXhrRef.current = null;
    setTrailerUploadError("");
    setUploadingTrailerFor(null);
    setTrailerUploadProgress(0);
  };

  const handleSubtitleUpdated = (updatedVideo) => {
    setVideos((prev) => prev.map((v) => (v.id === updatedVideo.id ? updatedVideo : v)));
  };

  const handlePosterSelect = async (videoId, e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingPosterFor(videoId);
    try {
      await uploadVideoPoster(videoId, file);
      loadVideos();
    } catch (err) {
      alert(err.message || "Couldn't upload poster. Please try again.");
    } finally {
      setUploadingPosterFor(null);
    }
  };

  const handlePersonPhotoSelect = async (personId, e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingPhotoFor(personId);
    try {
      await uploadPersonPhoto(personId, file);
      loadVideos();
    } catch (err) {
      alert(err.message || "Couldn't upload photo. Please try again.");
    } finally {
      setUploadingPhotoFor(null);
    }
  };

  return (
    <div style={{ background: COLORS.black, fontFamily: "var(--c-font)", minHeight: "100vh" }}>
      <main className="mx-auto max-w-3xl px-6 pb-16 pt-24 sm:px-10 sm:pt-28">
        {onBack && (
        <button type="button" onClick={onBack} className="mb-6 flex items-center gap-1.5 text-sm font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
          <ArrowLeft className="h-4 w-4" /> Back
        </button>
        )}

        <div className="mb-8 flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-3xl font-semibold" style={{ color: COLORS.cream }}>My Video List</h1>
            <p className="mt-1 text-sm" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>Submit videos for admin review, then upload the file and poster for approved content.</p>
          </div>
          <button
            type="button"
            onClick={() => { setShowUpload((v) => !v); setError(""); }}
            className="flex items-center gap-1.5 rounded-full px-5 py-2.5 text-sm font-semibold hover:opacity-90"
            style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
          >
            <Video className="h-4 w-4" /> {showUpload ? "Cancel" : "Add video"}
          </button>
        </div>

        {showUpload && (
          <div className="mb-8 flex flex-col gap-5 rounded-2xl p-6" style={{ background: COLORS.blackSoft, border: "1px solid rgba(var(--c-accent-rgb),0.15)" }}>
            <div className="flex flex-col gap-4">
              <div>
                <label style={labelStyle}>Title *</label>
                <input type="text" value={form.title} onChange={update("title")} style={inputStyle} />
              </div>
              <div>
                <label style={labelStyle}>Description</label>
                <textarea rows={3} value={form.description} onChange={updateWithWordLimit("description", 200)} style={{ ...inputStyle, resize: "vertical" }} />
                <p className="mt-1 text-right text-[11px]" style={{ color: (form.description.trim() ? form.description.trim().split(/\s+/).length : 0) >= 200 ? "#f87171" : "rgba(var(--c-text-rgb),0.4)" }}>
                  {form.description.trim() ? form.description.trim().split(/\s+/).length : 0} / 200 words
                </p>
              </div>
            </div>

            <div className="h-px" style={{ background: "rgba(255,255,255,0.06)" }} />

            <div className="grid gap-4 sm:grid-cols-3">
              <Dropdown label="Section *" value={form.section} options={["play", "archive"]} onChange={(v) => setForm((f) => ({ ...f, section: v }))} labels={SECTION_LABELS} />
              <div>
                <label style={labelStyle}>Release Year *</label>
                <input type="number" min="1900" max="2100" placeholder="2026" value={form.release_year} onChange={update("release_year")} style={inputStyle} />
              </div>
              <Dropdown label="Age Rating *" value={form.age_rating} options={AGE_RATINGS} onChange={(v) => setForm((f) => ({ ...f, age_rating: v }))} placeholder="Select rating" labels={AGE_RATING_DROPDOWN_LABELS} />
            </div>

            <div>
              <label style={labelStyle}>Languages</label>
              <div className="flex flex-wrap gap-2">
                {LANGUAGE_OPTIONS.map((lang) => {
                  const selected = form.languages.includes(lang.value);
                  return (
                    <button
                      key={lang.value}
                      type="button"
                      onClick={() => toggleLanguage(lang.value)}
                      className="rounded-full border px-3 py-1.5 text-xs font-medium"
                      style={{
                        borderColor: selected ? COLORS.gold : "rgba(var(--c-text-rgb),0.15)",
                        background: selected ? "rgba(var(--c-accent-rgb),0.14)" : "transparent",
                        color: selected ? COLORS.gold : "rgba(var(--c-text-rgb),0.7)",
                      }}
                    >
                      {lang.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="h-px" style={{ background: "rgba(255,255,255,0.06)" }} />

            {isPayPerVideo && (
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label style={labelStyle}>Price (₹) *</label>
                  <input type="number" min="0" value={form.price_inr} onChange={update("price_inr")} style={inputStyle} />
                </div>
                <div>
                  <label style={labelStyle}>Price ($) *</label>
                  <input type="number" min="0" value={form.price_usd} onChange={update("price_usd")} style={inputStyle} />
                </div>
              </div>
            )}

            <div className="h-px" style={{ background: "rgba(255,255,255,0.06)" }} />

            {false && (
            <div>
              <label style={labelStyle}>Revenue-Share Tiers * (up to 5)</label>
              <div className="flex flex-col gap-2">
                <div className="grid grid-cols-[1fr_1fr_1fr_32px] gap-2 px-1 text-xs font-medium" style={{ color: "rgba(var(--c-text-rgb),0.4)" }}>
                  <span>Min (min)</span><span>Max (min)</span><span>Rate ₹/min</span><span></span>
                </div>
                {tiers.map((t) => (
                  <div key={t.key} className="grid grid-cols-[1fr_1fr_1fr_32px] items-center gap-2">
                    <input type="number" min="1" placeholder="1" value={t.min_minutes} onChange={(e) => updateTier(t.key, "min_minutes", e.target.value)} style={inputStyle} />
                    <input type="number" min="1" placeholder="unlimited" value={t.max_minutes} onChange={(e) => updateTier(t.key, "max_minutes", e.target.value)} style={inputStyle} />
                    <input type="number" min="0" step="0.01" placeholder="1.20" value={t.rate_per_minute_inr} onChange={(e) => updateTier(t.key, "rate_per_minute_inr", e.target.value)} style={inputStyle} />
                    <button type="button" onClick={() => removeTier(t.key)} disabled={tiers.length === 1} className="flex h-9 w-9 items-center justify-center rounded-lg disabled:opacity-30" style={{ color: "#f87171" }}>
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
              {tiers.length < 5 && (
                <button type="button" onClick={addTier} className="mt-2 flex items-center gap-1 text-xs font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
                  <Plus className="h-3.5 w-3.5" /> Add tier
                </button>
              )}
            </div>
            )}

            <div>
              <label style={labelStyle}>Cast (optional, up to 10)</label>
              <div className="flex flex-col gap-2">
                {cast.map((c) => (
                  <div key={c.key} className="grid grid-cols-[1fr_1fr_32px] items-center gap-2">
                    <PersonAutocomplete
                      value={c.name}
                      onChange={(val) => { updateCast(c.key, "name", val); updateCast(c.key, "person_id", null); }}
                      onSelect={(person) => { updateCast(c.key, "name", person.name); updateCast(c.key, "person_id", person.id); }}
                      placeholder="Actor name"
                      style={inputStyle}
                    />
                    <input type="text" placeholder="Character (optional)" value={c.character_role} onChange={(e) => updateCast(c.key, "character_role", e.target.value)} style={inputStyle} />
                    <button type="button" onClick={() => removeCast(c.key)} className="flex h-9 w-9 items-center justify-center rounded-lg" style={{ color: "#f87171" }}>
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
              <p className="mt-1.5 text-[11px]" style={{ color: "rgba(var(--c-text-rgb),0.4)" }}>
                Type a name to reuse an existing profile, or enter a new one — full bios are managed on Cast/Crew Master.
              </p>
              <div className="mt-2 flex flex-wrap gap-4">
                {cast.length < 10 && (
                  <button type="button" onClick={addCast} className="flex items-center gap-1 text-xs font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
                    <Plus className="h-3.5 w-3.5" /> Add cast member
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => { setNewProfileTarget("cast"); setNewProfileForm(EMPTY_PERSON_FORM); setNewProfilePhoto(null); setNewProfileError(""); }}
                  className="flex items-center gap-1 text-xs font-medium hover:opacity-80"
                  style={{ color: "rgba(var(--c-text-rgb),0.6)" }}
                >
                  <Plus className="h-3.5 w-3.5" /> New Profile
                </button>
              </div>
              {newProfileTarget === "cast" && (
                <NewProfileForm
                  form={newProfileForm}
                  setForm={setNewProfileForm}
                  photo={newProfilePhoto}
                  setPhoto={setNewProfilePhoto}
                  creating={creatingProfile}
                  error={newProfileError}
                  onCreate={handleCreateNewProfile}
                  onCancel={() => setNewProfileTarget(null)}
                />
              )}
            </div>

            <div>
              <label style={labelStyle}>Crew (optional, up to 5)</label>
              <div className="flex flex-col gap-2">
                {crew.map((c) => (
                  <div key={c.key} className="grid grid-cols-[1fr_1fr_32px] items-center gap-2">
                    <PersonAutocomplete
                      value={c.name}
                      onChange={(val) => { updateCrew(c.key, "name", val); updateCrew(c.key, "person_id", null); }}
                      onSelect={(person) => { updateCrew(c.key, "name", person.name); updateCrew(c.key, "person_id", person.id); }}
                      placeholder="Name"
                      style={inputStyle}
                    />
                    <input type="text" placeholder="Role (e.g. Director)" value={c.role} onChange={(e) => updateCrew(c.key, "role", e.target.value)} style={inputStyle} />
                    <button type="button" onClick={() => removeCrew(c.key)} className="flex h-9 w-9 items-center justify-center rounded-lg" style={{ color: "#f87171" }}>
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                ))}
              </div>
              <div className="mt-2 flex flex-wrap gap-4">
                {crew.length < 5 && (
                  <button type="button" onClick={addCrew} className="flex items-center gap-1 text-xs font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
                    <Plus className="h-3.5 w-3.5" /> Add crew member
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => { setNewProfileTarget("crew"); setNewProfileForm(EMPTY_PERSON_FORM); setNewProfilePhoto(null); setNewProfileError(""); }}
                  className="flex items-center gap-1 text-xs font-medium hover:opacity-80"
                  style={{ color: "rgba(var(--c-text-rgb),0.6)" }}
                >
                  <Plus className="h-3.5 w-3.5" /> New Profile
                </button>
              </div>
              {newProfileTarget === "crew" && (
                <NewProfileForm
                  form={newProfileForm}
                  setForm={setNewProfileForm}
                  photo={newProfilePhoto}
                  setPhoto={setNewProfilePhoto}
                  creating={creatingProfile}
                  error={newProfileError}
                  onCreate={handleCreateNewProfile}
                  onCancel={() => setNewProfileTarget(null)}
                />
              )}
            </div>

            {error && <div className="rounded-lg px-3 py-2 text-sm font-medium" style={{ background: "rgba(255,255,255,0.95)", color: "#b91c1c", border: "1px solid rgba(185,28,28,0.3)" }}>{error}</div>}

            <button
              type="button"
              disabled={!canSubmit || submitting}
              onClick={handleSubmit}
              className="rounded-full px-6 py-3 text-sm font-semibold transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
              style={{ background: CTA_GRADIENT, color: CTA_TEXT_COLOR }}
            >
              {submitting ? "Submitting…" : "Continue for upload video"}
            </button>
          </div>
        )}

        <h3 className="mb-3 text-sm font-semibold" style={{ color: "rgba(var(--c-text-rgb),0.7)" }}>Your videos</h3>
        {loading ? (
          <p className="text-sm" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>Loading…</p>
        ) : videos.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-3 rounded-2xl px-6 py-16 text-center" style={{ background: COLORS.blackSoft, border: "1px dashed rgba(var(--c-accent-rgb),0.25)" }}>
            <Video className="h-8 w-8" style={{ color: "rgba(var(--c-accent-rgb),0.5)" }} />
            <p className="text-sm font-medium" style={{ color: "rgba(var(--c-text-rgb),0.7)" }}>No videos yet</p>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
            {videos.map((v) => {
              const st = STATUS_STYLES[v.status] || STATUS_STYLES.pending;
              return (
                <div key={v.id} className="overflow-hidden rounded-2xl" style={{ background: COLORS.blackSoft, border: "1px solid rgba(255,255,255,0.08)" }}>
                  <div
                    className="relative aspect-video w-full overflow-hidden"
                    style={{ background: "linear-gradient(135deg, rgba(var(--c-accent-rgb),0.15), rgba(0,0,0,0.4))", cursor: v.has_file ? "pointer" : "default" }}
                    onMouseEnter={() => v.has_file && setHoveredVideoId(v.id)}
                    onMouseLeave={() => setHoveredVideoId(null)}
                    onClick={() => v.has_file && setPlayingVideoId(playingVideoId === v.id ? null : v.id)}
                  >
                    {playingVideoId === v.id ? (
                      <>
                        <iframe
                          src={v.embed_url}
                          loading="lazy"
                          style={{ border: "none", position: "absolute", inset: 0, width: "100%", height: "100%" }}
                          allow="accelerometer;gyroscope;autoplay;encrypted-media;picture-in-picture;"
                          allowFullScreen
                        />
                        <button
                          onClick={(e) => { e.stopPropagation(); setPlayingVideoId(null); }}
                          className="absolute right-2 top-2 z-10 flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold"
                          style={{ background: "rgba(0,0,0,0.6)", color: COLORS.cream }}
                        >
                          ✕
                        </button>
                      </>
                    ) : v.poster_image_url || v.has_file ? (
                      <>
                        <img
                          src={v.poster_image_url || (hoveredVideoId === v.id ? v.preview_url : v.thumbnail_url)}
                          alt={v.title}
                          className="h-full w-full object-cover"
                        />
                        {v.has_file && (
                          <div className="absolute inset-0 flex items-center justify-center opacity-0 transition-opacity hover:opacity-100" style={{ background: "rgba(0,0,0,0.25)" }}>
                            <div className="flex h-10 w-10 items-center justify-center rounded-full" style={{ background: "rgba(0,0,0,0.5)" }}>
                              <Play className="ml-0.5 h-4 w-4" style={{ color: COLORS.cream, fill: COLORS.cream }} />
                            </div>
                          </div>
                        )}
                      </>
                    ) : (
                      <div className="flex h-full w-full items-center justify-center">
                        <Clapperboard className="h-10 w-10" style={{ color: "rgba(var(--c-accent-rgb),0.4)" }} />
                      </div>
                    )}
                    {playingVideoId !== v.id && (
                      <span
                        className="absolute left-2.5 top-2.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize"
                        style={{ background: st.bg, color: st.color, backdropFilter: "blur(4px)" }}
                      >
                        {v.status}
                      </span>
                    )}
                  </div>

                  <div className="p-4">
                    <p className="text-sm font-semibold" style={{ color: COLORS.cream }}>{v.title}</p>
                    <p className="mt-0.5 text-xs" style={{ color: "rgba(var(--c-text-rgb),0.45)" }}>
                      {v.release_year}{v.duration_seconds > 0 ? ` · ${Math.floor(v.duration_seconds / 3600)}h ${String(Math.round((v.duration_seconds % 3600) / 60)).padStart(2, "0")}m` : ""} · {ageRatingLabel(v.age_rating)}{v.languages.length > 0 ? ` · ${v.languages.join(", ")}` : ""}
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      <span className="rounded-full px-2 py-0.5 text-[11px] font-medium" style={{ background: "rgba(255,255,255,0.06)", color: "rgba(var(--c-text-rgb),0.65)" }}>{sectionLabel(v.section)}</span>
                      {v.categories.map((cat) => (
                        <span key={cat} className="rounded-full px-2 py-0.5 text-[11px] font-medium" style={{ background: "rgba(255,255,255,0.06)", color: "rgba(var(--c-text-rgb),0.65)" }}>{cat}</span>
                      ))}
                      <span className="rounded-full px-2 py-0.5 text-[11px] font-medium capitalize" style={{ background: "rgba(255,255,255,0.06)", color: "rgba(var(--c-text-rgb),0.65)" }}>{v.monetization_type.replace(/_/g, " ")}</span>
                      <span className="flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium" style={{ background: "rgba(255,255,255,0.06)", color: "rgba(var(--c-text-rgb),0.65)" }}>
                        {v.has_ads ? <Megaphone className="h-3 w-3" /> : <VolumeX className="h-3 w-3" />} {v.has_ads ? "Ad Present" : "Ad Free"}
                      </span>
                    </div>

                    {(v.cast.length > 0 || v.crew.length > 0) && (
                      <div className="mt-2.5 flex flex-col gap-1.5">
                        {v.cast.map((c) => (
                          <div key={c.id} className="flex items-center gap-2">
                            {c.person.photo_url ? (
                              <img src={c.person.photo_url} alt="" className="h-5 w-5 flex-shrink-0 rounded-full object-cover" />
                            ) : (
                              <Users className="h-4 w-4 flex-shrink-0" style={{ color: "rgba(var(--c-text-rgb),0.4)" }} />
                            )}
                            <span className="text-xs" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>
                              {c.person.name}{c.character_role ? ` as ${c.character_role}` : ""}
                            </span>
                            {!c.person.photo_url && (
                              <label className="cursor-pointer text-[11px] font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
                                {uploadingPhotoFor === c.person.id ? "Uploading…" : "+ Photo"}
                                <input type="file" accept="image/jpeg,image/png,image/webp" className="hidden" disabled={uploadingPhotoFor === c.person.id} onChange={(e) => handlePersonPhotoSelect(c.person.id, e)} />
                              </label>
                            )}
                          </div>
                        ))}
                        {v.crew.map((c) => (
                          <div key={c.id} className="flex items-center gap-2">
                            {c.person.photo_url ? (
                              <img src={c.person.photo_url} alt="" className="h-5 w-5 flex-shrink-0 rounded-full object-cover" />
                            ) : (
                              <Film className="h-4 w-4 flex-shrink-0" style={{ color: "rgba(var(--c-text-rgb),0.4)" }} />
                            )}
                            <span className="text-xs" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>
                              {c.role}: {c.person.name}
                            </span>
                            {!c.person.photo_url && (
                              <label className="cursor-pointer text-[11px] font-medium hover:opacity-80" style={{ color: COLORS.gold }}>
                                {uploadingPhotoFor === c.person.id ? "Uploading…" : "+ Photo"}
                                <input type="file" accept="image/jpeg,image/png,image/webp" className="hidden" disabled={uploadingPhotoFor === c.person.id} onChange={(e) => handlePersonPhotoSelect(c.person.id, e)} />
                              </label>
                            )}
                          </div>
                        ))}
                      </div>
                    )}

                    <p className="mt-2 text-xs" style={{ color: "rgba(var(--c-text-rgb),0.4)" }}>Submitted {formatDate(v.created_at)}</p>
                    {v.admin_note && (
                      <p className="mt-1.5 text-xs font-medium" style={{ color: v.status === "rejected" ? "#f87171" : "rgba(var(--c-text-rgb),0.5)" }}>Note: {v.admin_note}</p>
                    )}
                    {v.pricing && (
                      <p className="mt-1.5 flex items-center gap-1 text-xs" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>
                        <IndianRupee className="h-3 w-3" /> Pay-Per-Video: ₹{v.pricing.price_inr} / ${v.pricing.price_usd}
                      </p>
                    )}

                    <div className="mt-3 flex flex-col gap-2.5 border-t pt-3" style={{ borderColor: "rgba(255,255,255,0.06)" }}>
                      {v.has_file ? (
                        <p className="flex items-center gap-1.5 text-xs" style={{ color: "#6FCF97" }}>
                          <CheckCircle2 className="h-3.5 w-3.5 flex-shrink-0" /> Uploaded — processing may take a few minutes before it's playable.
                        </p>
                      ) : uploadingFileFor === v.id ? (
                        <div>
                          <div className="mb-1 flex items-center justify-between text-xs" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>
                            <span>{uploadProgress >= 100 ? "Confirming…" : "Uploading directly to video server…"}</span>
                            <span>{uploadProgress}%</span>
                          </div>
                          <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "rgba(255,255,255,0.08)" }}>
                            <div
                              className={`h-full rounded-full transition-all ${uploadProgress >= 100 ? "animate-pulse" : ""}`}
                              style={{ width: `${uploadProgress}%`, background: CTA_GRADIENT }}
                            />
                          </div>
                          <button
                            type="button"
                            onClick={() => handleCancelUpload(v.id)}
                            disabled={cancellingUpload}
                            className="mt-2 flex items-center gap-1 text-xs font-medium hover:opacity-80 disabled:opacity-50"
                            style={{ color: "#f87171" }}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            {cancellingUpload ? "Cancelling…" : "Cancel upload"}
                          </button>
                        </div>
                      ) : (
                        <div>
                          <label
                            className="flex w-fit cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:opacity-80"
                            style={{ borderColor: "rgba(var(--c-accent-rgb),0.3)", color: COLORS.gold }}
                          >
                            <Upload className="h-3.5 w-3.5" />
                            Upload video file
                            <input
                              type="file"
                              accept="video/mp4,video/quicktime,video/x-matroska,video/webm,video/x-msvideo"
                              className="hidden"
                              onChange={(e) => handleFileSelect(v.id, e)}
                            />
                          </label>
                          <p className="mt-1 text-[11px]" style={{ color: "rgba(var(--c-text-rgb),0.35)" }}>
                            Large files upload safely in the background — if it's interrupted, re-select the same file to resume from where it left off.
                          </p>
                          {fileUploadError && uploadingFileFor === null && (
                            <p className="mt-1.5 text-xs font-medium" style={{ color: "#f87171" }}>{fileUploadError}</p>
                          )}
                          <FilePreview type="video" src={v.playback_url} label="Main video" />
                        </div>
                      )}

                      <div>
                        <label
                          className="flex w-fit cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:opacity-80"
                          style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", color: "rgba(var(--c-text-rgb),0.7)" }}
                        >
                          <ImagePlus className="h-3.5 w-3.5" />
                          {uploadingPosterFor === v.id ? "Uploading poster…" : v.poster_image_url ? "Change poster" : "Upload custom poster"}
                          <input
                            type="file"
                            accept="image/jpeg,image/png,image/webp"
                            className="hidden"
                            disabled={uploadingPosterFor === v.id}
                            onChange={(e) => handlePosterSelect(v.id, e)}
                          />
                        </label>
                        <FilePreview type="image" src={v.poster_image_url} label="Poster" />
                      </div>

                      {uploadingTrailerFor === v.id ? (
                        <div>
                          <div className="mb-1 flex items-center justify-between text-xs" style={{ color: "rgba(var(--c-text-rgb),0.6)" }}>
                            <span>{trailerUploadProgress >= 100 ? "Uploading to video server — this can take a few minutes for large files" : "Uploading trailer…"}</span>
                            {trailerUploadProgress < 100 && <span>{trailerUploadProgress}%</span>}
                          </div>
                          <div className="h-1.5 w-full overflow-hidden rounded-full" style={{ background: "rgba(255,255,255,0.08)" }}>
                            <div
                              className={`h-full rounded-full transition-all ${trailerUploadProgress >= 100 ? "animate-pulse" : ""}`}
                              style={{ width: `${trailerUploadProgress}%`, background: CTA_GRADIENT }}
                            />
                          </div>
                          {trailerUploadProgress < 100 && (
                            <button
                              type="button"
                              onClick={handleCancelTrailer}
                              className="mt-2 flex items-center gap-1 text-xs font-medium hover:opacity-80"
                              style={{ color: "#f87171" }}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Cancel upload
                            </button>
                          )}
                        </div>
                      ) : (
                        <div>
                          <label
                            className="flex w-fit cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:opacity-80"
                            style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", color: "rgba(var(--c-text-rgb),0.7)" }}
                          >
                            <Upload className="h-3.5 w-3.5" />
                            {v.trailer_playback_url ? "Replace trailer (hover preview)" : "Upload trailer (hover preview)"}
                            <input
                              type="file"
                              accept="video/mp4,video/quicktime,video/x-matroska,video/webm,video/x-msvideo"
                              className="hidden"
                              onChange={(e) => handleTrailerSelect(v.id, e)}
                            />
                          </label>
                          {trailerUploadError && uploadingTrailerFor === null && (
                            <p className="mt-1.5 text-xs font-medium" style={{ color: "#f87171" }}>{trailerUploadError}</p>
                          )}
                          <FilePreview type="video" src={v.trailer_playback_url} label="Trailer" />
                        </div>
                      )}

                      <SubtitleManager video={v} addFn={addVideoSubtitle} deleteFn={deleteVideoSubtitle} onUpdated={handleSubtitleUpdated} />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </main>
    </div>
  );
}

function NewProfileForm({ form, setForm, photo, setPhoto, creating, error, onCreate, onCancel }) {
  const photoPreviewUrl = photo ? URL.createObjectURL(photo) : null;
  return (
    <div className="mt-3 rounded-xl p-4" style={{ background: "rgba(var(--c-text-rgb),0.03)", border: "1px solid rgba(var(--c-accent-rgb),0.25)" }}>
      <div className="mb-3 flex items-center gap-3">
        <div className="h-14 w-14 flex-shrink-0 overflow-hidden rounded-full" style={{ background: "rgba(var(--c-text-rgb),0.06)" }}>
          {photoPreviewUrl && <img src={photoPreviewUrl} alt="" className="h-full w-full object-cover" />}
        </div>
        <label
          className="flex w-fit cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:opacity-80"
          style={{ borderColor: "rgba(var(--c-text-rgb),0.15)", color: "rgba(var(--c-text-rgb),0.7)" }}
        >
          <ImagePlus className="h-3.5 w-3.5" />
          {photo ? "Change photo" : "Add photo"}
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="hidden"
            onChange={(e) => setPhoto(e.target.files?.[0] || null)}
          />
        </label>
      </div>
      <PersonFormFields form={form} setForm={setForm} />
      {error && (
        <p className="mt-2 text-xs font-medium" style={{ color: "#f87171" }}>{error}</p>
      )}
      <div className="mt-3 flex gap-2">
        <button
          type="button"
          onClick={onCreate}
          disabled={creating || !form.name.trim()}
          className="rounded-full px-5 py-2 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-50"
          style={{ background: COLORS.gold, color: "var(--c-panel-deep)" }}
        >
          {creating ? "Creating…" : "Create"}
        </button>
        <button type="button" onClick={onCancel} className="rounded-full px-4 py-2 text-xs font-medium" style={{ color: "rgba(var(--c-text-rgb),0.5)" }}>
          Cancel
        </button>
      </div>
    </div>
  );
}
