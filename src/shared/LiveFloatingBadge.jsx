import React, { useEffect, useState } from "react";
import { Radio, ChevronUp, ChevronDown, CalendarClock } from "lucide-react";
import { fetchActiveLiveStreams } from "../api";
import { useApp } from "../context/AppContext";
import { formatShowTime, isLiveNow } from "./liveAccess";

// ---------------------------------------------------------------------------
// LiveFloatingBadge — a persistent, fixed bottom-right indicator for
// live streaming: whatever is on air now, plus anything announced whose
// promote-from date has arrived.
// Meant to be rendered once at the App level so it's visible on every
// page, not tied to any specific browse page's own "Live Now" row.
//
// With exactly one active stream, clicking it goes straight there. With
// more than one, clicking expands a small stacked list so every stream
// is reachable — there's no other "Live Now" browse page anymore (see
// VideoBrowsePage.jsx / MovixBrowsePage.jsx), so this is the only entry
// point and needs to reach all of them, not just the most recent.
// ---------------------------------------------------------------------------

function LiveCard({ stream, onClick, compact }) {
  const live = isLiveNow(stream);
  const when = formatShowTime(stream.scheduled_start_at);
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex w-64 items-center gap-3 overflow-hidden rounded-xl p-3 text-left transition-transform hover:scale-[1.02]"
      style={{ background: "var(--c-panel)", border: "1px solid rgba(248,113,113,0.4)" }}
    >
      <div className="relative h-14 w-24 flex-shrink-0 overflow-hidden rounded-lg" style={{ background: "rgba(255,255,255,0.06)" }}>
        {stream.poster_image_url && (
          <img src={stream.poster_image_url} alt="" className="h-full w-full object-cover" />
        )}
        {live ? (
          <span className="absolute left-1 top-1 flex items-center gap-1 rounded-full bg-red-500 px-1.5 py-0.5 text-[9px] font-bold text-white">
            <span className="relative flex h-1.5 w-1.5">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-white opacity-75" />
              <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-white" />
            </span>
            LIVE
          </span>
        ) : (
          <span className="absolute left-1 top-1 rounded-full px-1.5 py-0.5 text-[9px] font-bold" style={{ background: "rgba(var(--c-panel-deep-rgb),0.8)", color: "var(--c-accent)" }}>
            SOON
          </span>
        )}
      </div>
      <div className="min-w-0 flex-1">
        {!compact && (
          live ? (
            <p className="mb-0.5 flex items-center gap-1 text-xs font-bold uppercase tracking-wide" style={{ color: "#f87171" }}>
              <Radio className="h-3.5 w-3.5" /> Live Now
            </p>
          ) : (
            <p className="mb-0.5 flex items-center gap-1 text-xs font-bold uppercase tracking-wide" style={{ color: "var(--c-accent)" }}>
              <CalendarClock className="h-3.5 w-3.5" /> {when || "Upcoming"}
            </p>
          )
        )}
        <p className="truncate text-sm font-semibold" style={{ color: "var(--c-text)" }}>{stream.title}</p>
      </div>
    </button>
  );
}

export default function LiveFloatingBadge({ onNavigate }) {
  const [liveStreams, setLiveStreams] = useState([]);
  const [expanded, setExpanded] = useState(false);

  // No login gate: an announced show is a promotion, and the people
  // most worth reaching with it are the ones who haven't signed up.
  // The server still withholds every playback_url from them.
  useEffect(() => {
    const load = () => {
      fetchActiveLiveStreams(undefined, true) // either section, live + announced
        .then((rows) => setLiveStreams(Array.isArray(rows) ? rows : []))
        .catch(() => setLiveStreams([]));
    };
    load();
    const interval = setInterval(load, 30000);
    return () => clearInterval(interval);
  }, []);

  if (liveStreams.length === 0) return null;

  const liveCount = liveStreams.filter(isLiveNow).length;

  const goTo = (stream) => {
    setExpanded(false);
    onNavigate?.("liveWatch", { liveStreamId: stream.id });
  };

  if (liveStreams.length === 1) {
    return (
      <div className="fixed bottom-6 right-6 z-40 shadow-2xl">
        <LiveCard stream={liveStreams[0]} onClick={() => goTo(liveStreams[0])} />
      </div>
    );
  }

  // More than one — the badge shows a count and toggles a stacked list
  // above it, so every event stays reachable. The pill goes red only
  // when something is genuinely on air; an announced-only list gets the
  // calmer gold treatment so "LIVE" never overstates what's happening.
  return (
    <div className="fixed bottom-6 right-6 z-40 flex flex-col items-end gap-2">
      {expanded && (
        <div className="flex max-h-80 flex-col gap-2 overflow-y-auto rounded-xl p-1 shadow-2xl">
          {liveStreams.map((s) => (
            <LiveCard key={s.id} stream={s} onClick={() => goTo(s)} compact />
          ))}
          <button
            type="button"
            onClick={() => { setExpanded(false); onNavigate?.("liveEvents", {}); }}
            className="rounded-xl px-3 py-2 text-xs font-semibold"
            style={{ background: "var(--c-panel)", border: "1px solid rgba(var(--c-accent-rgb),0.35)", color: "var(--c-accent)" }}
          >
            See all live &amp; upcoming
          </button>
        </div>
      )}
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex items-center gap-2 rounded-full px-4 py-3 shadow-2xl transition-transform hover:scale-105"
        style={{ background: liveCount > 0 ? "#f87171" : "var(--c-accent)", color: "var(--c-panel-deep)" }}
      >
        {liveCount > 0 && (
          <span className="relative flex h-2.5 w-2.5">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-white opacity-75" />
            <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-white" />
          </span>
        )}
        {liveCount > 0 ? <Radio className="h-4 w-4" /> : <CalendarClock className="h-4 w-4" />}
        <span className="text-sm font-bold">
          {liveCount > 0 ? `LIVE NOW (${liveCount})` : `UPCOMING (${liveStreams.length})`}
        </span>
        {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
      </button>
    </div>
  );
}
