"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { MagnifyingGlassMinus, MagnifyingGlassPlus } from "@phosphor-icons/react";
import type { EventClip } from "@contracts/types";
import { groupBySearch, MANUAL_GROUP } from "@/lib/clip-groups";
import { clock } from "@/lib/format";
import { dragSpan, resizeSpan, stackRows, type Span } from "@/lib/timeline";
import { clamp, collectTimelineBrands } from "@/lib/xray";

/** Height of a clip on a lane, with the space under it. */
const ROW_PX = 34;
const RULER_PX = 24;
const BRAND_PX = 22;
/** A finger or mouse that moved less than this clicked. */
const CLICK_PX = 5;
/** Space between two times on the ruler, in seconds. */
const TICKS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600];

type Drag = { originX: number; moved: boolean; span: Span } & (
  | { kind: "resize"; clip: EventClip; edge: "start" | "end" }
  | { kind: "new"; originSec: number }
);

/** A moment to a tenth of a second, to place a clip's edge. */
const exact = (sec: number) => `${Math.floor(sec / 60)}:${(sec % 60).toFixed(1).padStart(4, "0")}`;

/**
 * The recording under the video. One lane per kind of clip. Drag a clip's edge to make it longer or shorter, or drag
 * across an empty part of any lane to make a clip by hand.
 */
export function ClipTimeline({ durationSec, currentTimeSec, clips, selectedClipId, disabled = false, controls, onSeek, onSelectClip, onResize, onCreate }: {
  durationSec: number;
  currentTimeSec: number;
  clips: EventClip[];
  selectedClipId?: string;
  disabled?: boolean;
  /** Shown at the start of the row above the lanes. */
  controls?: ReactNode;
  onSeek: (sec: number) => void;
  onSelectClip: (clip: EventClip) => void;
  onResize: (clip: EventClip, span: Span) => void;
  onCreate: (span: Span) => void;
}) {
  const duration = Math.max(durationSec, 1);
  const maxZoom = Math.max(1, duration / Math.max(4, duration / 60));
  const viewRef = useRef<HTMLDivElement>(null);
  const trackRef = useRef<HTMLDivElement>(null);
  /** The moment that stays in place while zooming, and how far from the left of the view it is. */
  const anchor = useRef<{ sec: number; x: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [scrubbing, setScrubbing] = useState(false);
  const [drag, setDrag] = useState<Drag | null>(null);
  const brands = useMemo(() => collectTimelineBrands(clips), [clips]);
  const lanes = useMemo(() => {
    const groups = groupBySearch(clips);
    return (groups.some(group => group.key === MANUAL_GROUP.key) ? groups : [...groups, { ...MANUAL_GROUP, clips: [] }])
      .map(group => ({ ...group, rows: stackRows(group.clips) }));
  }, [clips]);
  const ticks = useMemo(() => {
    const step = TICKS.find(sec => sec >= duration / zoom / 7) ?? 7200;
    return Array.from({ length: Math.floor(duration / step) + 1 }, (_, index) => index * step);
  }, [duration, zoom]);

  /** Zooms around the mouse, or around the playhead when the buttons are used. */
  function zoomTo(next: number, clientX?: number) {
    const view = viewRef.current;
    if (!view) return;
    const playhead = (currentTimeSec / duration) * view.scrollWidth - view.scrollLeft;
    const x = clientX !== undefined ? clientX - view.getBoundingClientRect().left
      : playhead >= 0 && playhead <= view.clientWidth ? playhead : view.clientWidth / 2;
    anchor.current = { sec: ((view.scrollLeft + x) / view.scrollWidth) * duration, x };
    setZoom(clamp(next, 1, maxZoom));
  }
  useLayoutEffect(() => {
    const view = viewRef.current;
    if (view && anchor.current) view.scrollLeft = (anchor.current.sec / duration) * view.scrollWidth - anchor.current.x;
    anchor.current = null;
  }, [zoom, duration]);

  // Ctrl + wheel (or a trackpad pinch) zooms. React listens passively, which can't stop the page itself from zooming.
  const onWheel = useRef((_: WheelEvent) => {});
  onWheel.current = event => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    zoomTo(zoom * Math.exp(-event.deltaY / 300), event.clientX);
  };
  useEffect(() => {
    const view = viewRef.current;
    const listen = (event: WheelEvent) => onWheel.current(event);
    view?.addEventListener("wheel", listen, { passive: false });
    return () => view?.removeEventListener("wheel", listen);
  }, []);

  // While zoomed in, the view follows the playhead when it leaves the screen.
  const holding = scrubbing || Boolean(drag);
  useEffect(() => {
    const view = viewRef.current;
    if (!view || holding) return;
    const x = (currentTimeSec / duration) * view.scrollWidth;
    if (x < view.scrollLeft || x > view.scrollLeft + view.clientWidth) view.scrollLeft = x - view.clientWidth * 0.1;
  }, [currentTimeSec, duration, holding]);

  const secondsAt = (clientX: number) => {
    const rect = trackRef.current?.getBoundingClientRect();
    return rect?.width ? clamp((clientX - rect.left) / rect.width, 0, 1) * duration : 0;
  };
  const percent = (sec: number) => clamp((sec / duration) * 100, 0, 100);
  const place = ({ startSec, endSec }: Span) => ({ left: `${percent(startSec)}%`, width: `${percent(endSec) - percent(startSec)}%` });
  /** Scrolls on when a drag goes past the side of a zoomed-in timeline. */
  function scrollPast(clientX: number) {
    const view = viewRef.current;
    if (!view) return;
    const { left, right } = view.getBoundingClientRect();
    view.scrollLeft += clamp(Math.max(0, clientX - right) + Math.min(0, clientX - left), -24, 24);
  }

  function begin(event: PointerEvent<HTMLElement>, next: Drag) {
    if (disabled || event.button !== 0) return;
    event.stopPropagation();
    event.currentTarget.setPointerCapture(event.pointerId);
    setDrag(next);
  }
  const spanAt = (drag: Drag, sec: number) => drag.kind === "new" ? dragSpan(drag.originSec, sec, duration) : resizeSpan(drag.clip, drag.edge, sec, duration);
  function move(event: PointerEvent<HTMLElement>) {
    if (!drag || (!drag.moved && Math.abs(event.clientX - drag.originX) < CLICK_PX)) return;
    scrollPast(event.clientX);
    const sec = secondsAt(event.clientX);
    const span = spanAt(drag, sec);
    setDrag({ ...drag, moved: true, span });
    // Show the frame the edge is on, so it can be placed by eye.
    const atStart = drag.kind === "new" ? sec < drag.originSec : drag.edge === "start";
    onSeek(atStart ? span.startSec : span.endSec);
  }
  function end(event: PointerEvent<HTMLElement>) {
    if (!drag) return;
    setDrag(null);
    if (event.type === "pointercancel") return;
    const span = spanAt(drag, secondsAt(event.clientX));
    if (drag.kind === "new") {
      if (drag.moved) onCreate(span);
      else onSeek(drag.originSec);
    } else if (!drag.moved) onSelectClip(drag.clip);
    else if (Math.abs(span.startSec - drag.clip.startSec) > 0.05 || Math.abs(span.endSec - drag.clip.endSec) > 0.05) onResize(drag.clip, span);
  }
  // On the lanes only: a drag that starts on a clip's edge bubbles up to its lane.
  const dragging = { onPointerMove: move, onPointerUp: end, onPointerCancel: end };

  const active = drag?.moved ? drag : null;
  const draft = active?.kind === "new" ? active.span : null;
  const laneHeight = (lane: (typeof lanes)[number]) => {
    const used = Math.max(1, ...lane.rows.map(row => row + 1));
    return Math.max(used, draft && lane.key === MANUAL_GROUP.key ? draftRow(lane) + 1 : 0) * ROW_PX + 4;
  };
  /** The first row of the lane with room for the clip being drawn. */
  function draftRow(lane: (typeof lanes)[number]) {
    let row = 0;
    while (draft && lane.clips.some((clip, index) => lane.rows[index] === row && clip.startSec < draft.endSec && clip.endSec > draft.startSec)) row++;
    return row;
  }

  return <div className="studio-timeline" role="group" aria-label="Timeline">
    <div className="between timeline-head">
      <div className="row">
        {controls}
        <span className="muted transport-clock">{clock(currentTimeSec)} / {clock(duration)}</span>
      </div>
      <div className="row tight" role="group" aria-label="Zoom">
        <button type="button" className="button small timeline-zoom" aria-label="Zoom out" title="Zoom out" disabled={zoom <= 1} onClick={() => zoomTo(zoom / 2)}><MagnifyingGlassMinus size={17} aria-hidden /></button>
        <button type="button" className="text-button timeline-fit" title="Show the whole recording" disabled={zoom <= 1} onClick={() => zoomTo(1)}>Fit</button>
        <button type="button" className="button small timeline-zoom" aria-label="Zoom in" title="Zoom in (or Ctrl + scroll)" disabled={zoom >= maxZoom} onClick={() => zoomTo(zoom * 2)}><MagnifyingGlassPlus size={17} aria-hidden /></button>
      </div>
    </div>

    <div className="timeline-body">
      <div className="timeline-names">
        <span style={{ height: RULER_PX }} />
        {lanes.map(lane => <span key={lane.key} className="lane-label" title={lane.label} style={{ height: laneHeight(lane) }}><span>{lane.label}</span></span>)}
        {brands.map(brand => <span key={brand.label} className={brand.isCompetitor ? "lane-label rival" : "lane-label"} style={{ height: BRAND_PX }}
          title={brand.isCompetitor ? `${brand.label}: on this event’s list of competitors` : `${brand.label} seen in the video`}><span>{brand.label}</span></span>)}
      </div>

      <div ref={viewRef} className="timeline-view">
        <div ref={trackRef} className={active ? "timeline-tracks dragging" : "timeline-tracks"} style={{ width: `${zoom * 100}%` }}>
          <div className="timeline-ruler" style={{ height: RULER_PX }} role="slider" aria-label="Position in the recording" tabIndex={0}
            aria-valuemin={0} aria-valuemax={Math.round(duration)} aria-valuenow={Math.round(currentTimeSec)} aria-valuetext={clock(currentTimeSec)}
            onKeyDown={event => {
              if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
              event.preventDefault();
              onSeek(clamp(currentTimeSec + (event.key === "ArrowLeft" ? -1 : 1), 0, duration));
            }}
            onPointerDown={event => {
              event.currentTarget.setPointerCapture(event.pointerId);
              setScrubbing(true);
              onSeek(secondsAt(event.clientX));
            }}
            onPointerMove={event => { if (scrubbing) { scrollPast(event.clientX); onSeek(secondsAt(event.clientX)); } }}
            onPointerUp={() => setScrubbing(false)} onPointerCancel={() => setScrubbing(false)}>
            {ticks.map(sec => <span key={sec} className="timeline-tick" style={{ left: `${percent(sec)}%`, transform: `translateX(-${percent(sec)}%)` }}>{clock(sec)}</span>)}
          </div>

          {lanes.map(lane => {
            const manual = lane.key === MANUAL_GROUP.key;
            return <div key={lane.key} className="timeline-lane timeline-clips" aria-label={lane.label} role="group" style={{ height: laneHeight(lane) }}
              onPointerDown={event => {
                if (event.target !== event.currentTarget) return;
                const originSec = secondsAt(event.clientX);
                begin(event, { kind: "new", originX: event.clientX, originSec, moved: false, span: { startSec: originSec, endSec: originSec } });
              }} {...dragging}>
              {manual && !lane.clips.length && !draft && <span className="lane-empty">Drag here to make a clip</span>}
              {lane.clips.map((clip, index) => {
                const held = drag?.kind === "resize" && drag.clip.id === clip.id;
                const span = held ? drag.span : clip;
                const handle = (edge: "start" | "end") => <span className={`trim-handle ${edge}`} title="Drag to make the clip longer or shorter"
                  onPointerDown={event => begin(event, { kind: "resize", clip, edge, originX: event.clientX, moved: false, span: { startSec: clip.startSec, endSec: clip.endSec } })} />;
                return <div key={clip.id} style={{ ...place(span), top: lane.rows[index] * ROW_PX + 4 }}
                  className={`timeline-clip${clip.id === selectedClipId ? " selected" : ""}${manual ? " manual" : ""}${held ? " held" : ""}`}>
                  <button type="button" className="timeline-clip-label" aria-pressed={clip.id === selectedClipId}
                    title={`${clip.title} · ${clock(span.startSec)}–${clock(span.endSec)}`} onClick={() => onSelectClip(clip)}>{(span.endSec - span.startSec).toFixed(1)}s · {clip.title}</button>
                  {handle("start")}{handle("end")}
                </div>;
              })}
              {manual && draft && <div className="timeline-clip held drafting" style={{ ...place(draft), top: draftRow(lane) * ROW_PX + 4 }}>
                <span className="timeline-clip-label">New clip</span>
              </div>}
            </div>;
          })}

          {brands.map(brand => <div key={brand.label} className="timeline-lane" style={{ height: BRAND_PX }} role="group" aria-label={`${brand.label} in the video`}>
            {brand.spans.map(span => <button key={span.startSec} type="button" className={brand.isCompetitor ? "brand-span rival" : "brand-span"} style={place(span)}
              title={`${brand.label} · ${clock(span.startSec)}–${clock(span.endSec)}`} aria-label={`${brand.label} at ${clock(span.startSec)}`} onClick={() => onSeek(span.startSec)} />)}
          </div>)}

          {active && <>
            <div className="timeline-range" style={place(active.span)} aria-hidden />
            <span className="timeline-flag" role="status" style={{ left: `${percent(currentTimeSec)}%`, transform: `translateX(-${percent(currentTimeSec)}%)` }}>
              {exact(active.span.startSec)} – {exact(active.span.endSec)} · {(active.span.endSec - active.span.startSec).toFixed(1)}s
            </span>
          </>}
          <div className="timeline-playhead" style={{ left: `${percent(currentTimeSec)}%` }} aria-hidden />
        </div>
      </div>
    </div>
    <span className="muted timeline-hint">Drag a clip’s edges to resize it. Drag across an empty part to make your own.</span>
  </div>;
}
