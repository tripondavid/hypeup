import type {
  CropKeyframe, EventClip, ReframeGeometry, TrackedBoxSample, TrackedDetection,
} from "@contracts/types";

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface ContentBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface InterpolatedBox {
  trackId: number;
  label: string;
  isCompetitor: boolean;
  confidence: number;
  box2d: [number, number, number, number];
  screenAreaPct: number;
  opacity: number;
}

export interface ProjectedBox extends Rect {
  areaPct: number;
}

export interface BrandSummary {
  label: string;
  isCompetitor: boolean;
  maxAreaPct: number;
  peakConfidence: number;
  peakTSec: number;
  sampleCount: number;
}

export interface TimelineBrand {
  label: string;
  isCompetitor: boolean;
  spans: { startSec: number; endSec: number }[];
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

/** Exact rendered rectangle inside a container when video uses `object-fit: contain`. */
export function computeVideoContentBox(
  containerW: number,
  containerH: number,
  videoW: number,
  videoH: number,
): ContentBox {
  if (containerW <= 0 || containerH <= 0) {
    return { left: 0, top: 0, width: 0, height: 0 };
  }
  if (videoW <= 0 || videoH <= 0) {
    return { left: 0, top: 0, width: containerW, height: containerH };
  }
  const containerAspect = containerW / containerH;
  const videoAspect = videoW / videoH;
  if (videoAspect > containerAspect) {
    const width = containerW;
    const height = containerW / videoAspect;
    return { left: 0, top: (containerH - height) / 2, width, height };
  }
  const height = containerH;
  const width = containerH * videoAspect;
  return { left: (containerW - width) / 2, top: 0, width, height };
}

/** Piecewise-linear interpolation of the source crop rectangle `(x, y, w, h)` at clip time `tSec`. */
export function interpolateCrop(
  cropTrack: CropKeyframe[],
  tSec: number,
  srcW: number,
  srcH: number,
): Rect {
  if (!cropTrack.length) return { x: 0, y: 0, w: srcW, h: srcH };
  const sorted = cropTrack.length === 1
    ? cropTrack
    : [...cropTrack].sort((a, b) => a.tSec - b.tSec);
  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  if (tSec <= first.tSec) return { x: first.x, y: first.y, w: first.w, h: first.h };
  if (tSec >= last.tSec) return { x: last.x, y: last.y, w: last.w, h: last.h };
  for (let i = 0; i < sorted.length - 1; i++) {
    const a = sorted[i];
    const b = sorted[i + 1];
    if (tSec >= a.tSec && tSec <= b.tSec) {
      const span = b.tSec - a.tSec;
      const alpha = span > 1e-6 ? clamp((tSec - a.tSec) / span, 0, 1) : 0;
      return {
        x: a.x + (b.x - a.x) * alpha,
        y: a.y + (b.y - a.y) * alpha,
        w: a.w + (b.w - a.w) * alpha,
        h: a.h + (b.h - a.h) * alpha,
      };
    }
  }
  return { x: last.x, y: last.y, w: last.w, h: last.h };
}

const MAX_LINK_GAP_SEC = 2.6;
const EDGE_HOLD_SEC = 0.35;
const EDGE_FADE_SEC = 0.15;

/** Linearly interpolate per-track bounding boxes with 0.35s hold + 0.15s smooth entry/exit fade. */
export function interpolateBoxes(samples: TrackedBoxSample[], tSec: number): InterpolatedBox[] {
  if (!samples.length) return [];
  const sorted = samples.length === 1
    ? samples
    : [...samples].sort((a, b) => a.tSec - b.tSec);

  const byTrack = new Map<number, { tSec: number; det: TrackedDetection }[]>();
  for (const sample of sorted) {
    for (const det of sample.detections) {
      const list = byTrack.get(det.trackId);
      if (list) list.push({ tSec: sample.tSec, det });
      else byTrack.set(det.trackId, [{ tSec: sample.tSec, det }]);
    }
  }

  const out: InterpolatedBox[] = [];
  for (const [trackId, entries] of byTrack.entries()) {
    entries.sort((a, b) => a.tSec - b.tSec);
    // Split into continuous segments where gap <= MAX_LINK_GAP_SEC.
    const segments: { tSec: number; det: TrackedDetection }[][] = [];
    for (const item of entries) {
      const prevSeg = segments[segments.length - 1];
      if (!prevSeg || item.tSec - prevSeg[prevSeg.length - 1].tSec > MAX_LINK_GAP_SEC) {
        segments.push([item]);
      } else {
        prevSeg.push(item);
      }
    }

    let matched: InterpolatedBox | null = null;
    for (const seg of segments) {
      const first = seg[0];
      const last = seg[seg.length - 1];
      const segStart = first.tSec - EDGE_HOLD_SEC;
      const segEnd = last.tSec + EDGE_HOLD_SEC;
      if (tSec < segStart - EDGE_FADE_SEC || tSec > segEnd + EDGE_FADE_SEC) continue;

      let opacity = 1;
      if (tSec < segStart) {
        opacity = clamp((tSec - (segStart - EDGE_FADE_SEC)) / EDGE_FADE_SEC, 0, 1);
      } else if (tSec > segEnd) {
        opacity = clamp(((segEnd + EDGE_FADE_SEC) - tSec) / EDGE_FADE_SEC, 0, 1);
      }
      if (opacity <= 0.01) continue;

      if (tSec <= first.tSec) {
        matched = {
          trackId,
          label: first.det.label,
          isCompetitor: first.det.isCompetitor,
          confidence: first.det.confidence,
          box2d: first.det.box2d,
          screenAreaPct: first.det.screenAreaPct,
          opacity,
        };
        break;
      }
      if (tSec >= last.tSec) {
        matched = {
          trackId,
          label: last.det.label,
          isCompetitor: last.det.isCompetitor,
          confidence: last.det.confidence,
          box2d: last.det.box2d,
          screenAreaPct: last.det.screenAreaPct,
          opacity,
        };
        break;
      }

      for (let i = 0; i < seg.length - 1; i++) {
        const a = seg[i];
        const b = seg[i + 1];
        if (tSec >= a.tSec && tSec <= b.tSec) {
          const span = b.tSec - a.tSec;
          const alpha = span > 1e-6 ? clamp((tSec - a.tSec) / span, 0, 1) : 0;
          const box2d: [number, number, number, number] = [
            a.det.box2d[0] + (b.det.box2d[0] - a.det.box2d[0]) * alpha,
            a.det.box2d[1] + (b.det.box2d[1] - a.det.box2d[1]) * alpha,
            a.det.box2d[2] + (b.det.box2d[2] - a.det.box2d[2]) * alpha,
            a.det.box2d[3] + (b.det.box2d[3] - a.det.box2d[3]) * alpha,
          ];
          matched = {
            trackId,
            label: b.det.label || a.det.label,
            isCompetitor: a.det.isCompetitor || b.det.isCompetitor,
            confidence: a.det.confidence + (b.det.confidence - a.det.confidence) * alpha,
            box2d,
            screenAreaPct: a.det.screenAreaPct + (b.det.screenAreaPct - a.det.screenAreaPct) * alpha,
            opacity,
          };
          break;
        }
      }
      if (matched) break;
    }
    if (matched) out.push(matched);
  }
  return out;
}

/** Project normalized source `box2d = [ymin, xmin, ymax, xmax]` onto canvas pixel coords without drift. */
export function projectBoxToCanvas(
  box2d: [number, number, number, number],
  geometry: ReframeGeometry | undefined,
  viewMode: "source" | "clip",
  tSec: number,
  canvasW: number,
  canvasH: number,
): ProjectedBox | null {
  if (canvasW <= 0 || canvasH <= 0) return null;
  const [ymin, xmin, ymax, xmax] = box2d;
  if (ymax <= ymin || xmax <= xmin) return null;

  if (viewMode === "source" || !geometry) {
    const x1 = clamp(xmin / 1000, 0, 1) * canvasW;
    const x2 = clamp(xmax / 1000, 0, 1) * canvasW;
    const y1 = clamp(ymin / 1000, 0, 1) * canvasH;
    const y2 = clamp(ymax / 1000, 0, 1) * canvasH;
    if (x2 <= x1 || y2 <= y1) return null;
    const areaPct = ((x2 - x1) * (y2 - y1)) / (canvasW * canvasH) * 100;
    return { x: x1, y: y1, w: x2 - x1, h: y2 - y1, areaPct };
  }

  const { srcWidth: srcW, srcHeight: srcH, dstWidth: dstW, dstHeight: dstH, method, cropTrack } = geometry;
  if (srcW <= 0 || srcH <= 0 || dstW <= 0 || dstH <= 0) return null;

  const x1Src = (xmin / 1000) * srcW;
  const x2Src = (xmax / 1000) * srcW;
  const y1Src = (ymin / 1000) * srcH;
  const y2Src = (ymax / 1000) * srcH;

  if (method === "FIT_BLUR_PAD") {
    const s = Math.min(dstW / srcW, dstH / srcH);
    const padX = (dstW - s * srcW) / 2;
    const padY = (dstH - s * srcH) / 2;
    const x1 = clamp((padX + s * x1Src) / dstW, 0, 1) * canvasW;
    const x2 = clamp((padX + s * x2Src) / dstW, 0, 1) * canvasW;
    const y1 = clamp((padY + s * y1Src) / dstH, 0, 1) * canvasH;
    const y2 = clamp((padY + s * y2Src) / dstH, 0, 1) * canvasH;
    if (x2 <= x1 || y2 <= y1) return null;
    const areaPct = ((x2 - x1) * (y2 - y1)) / (canvasW * canvasH) * 100;
    return { x: x1, y: y1, w: x2 - x1, h: y2 - y1, areaPct };
  }

  const crop = interpolateCrop(cropTrack, tSec, srcW, srcH);
  if (crop.w <= 0 || crop.h <= 0) return null;
  const x1 = clamp((x1Src - crop.x) / crop.w, 0, 1) * canvasW;
  const x2 = clamp((x2Src - crop.x) / crop.w, 0, 1) * canvasW;
  const y1 = clamp((y1Src - crop.y) / crop.h, 0, 1) * canvasH;
  const y2 = clamp((y2Src - crop.y) / crop.h, 0, 1) * canvasH;
  if (x2 <= x1 || y2 <= y1) return null;
  const areaPct = ((x2 - x1) * (y2 - y1)) / (canvasW * canvasH) * 100;
  return { x: x1, y: y1, w: x2 - x1, h: y2 - y1, areaPct };
}

/** Unique brands detected across a clip's trackedBoxes, competitors & largest first. */
export function aggregateDetectedBrands(trackedBoxes: TrackedBoxSample[] | undefined): BrandSummary[] {
  if (!trackedBoxes?.length) return [];
  const map = new Map<string, BrandSummary>();
  for (const sample of trackedBoxes) {
    for (const det of sample.detections) {
      const key = `${det.isCompetitor ? "1" : "0"}:${det.label.toLowerCase()}`;
      const existing = map.get(key);
      if (!existing) {
        map.set(key, {
          label: det.label,
          isCompetitor: det.isCompetitor,
          maxAreaPct: det.screenAreaPct,
          peakConfidence: det.confidence,
          peakTSec: sample.tSec,
          sampleCount: 1,
        });
      } else {
        existing.sampleCount += 1;
        existing.maxAreaPct = Math.max(existing.maxAreaPct, det.screenAreaPct);
        if (det.confidence > existing.peakConfidence) {
          existing.peakConfidence = det.confidence;
          existing.peakTSec = sample.tSec;
        }
      }
    }
  }
  return [...map.values()].sort((a, b) => {
    if (a.isCompetitor !== b.isCompetitor) return a.isCompetitor ? -1 : 1;
    return b.maxAreaPct - a.maxAreaPct || b.peakConfidence - a.peakConfidence;
  });
}

/** Where each brand was seen in the recording. One entry per brand, with its sightings in order and not overlapping. */
export function collectTimelineBrands(clips: EventClip[]): TimelineBrand[] {
  const brands = new Map<string, TimelineBrand>();
  for (const clip of clips) {
    for (const sample of clip.trackedBoxes ?? []) {
      const at = clip.startSec + sample.tSec;
      const startSec = Math.max(clip.startSec, at - 0.6);
      const endSec = Math.min(clip.endSec, at + 0.6);
      if (endSec <= startSec) continue;
      for (const { label, isCompetitor } of sample.detections) {
        // The AI writes a name in more than one way: "Coca-Cola", "Coca Cola".
        const key = label.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "") || label;
        const brand = brands.get(key) ?? { label, isCompetitor: false, spans: [] };
        brand.isCompetitor ||= isCompetitor;
        brand.spans.push({ startSec, endSec });
        brands.set(key, brand);
      }
    }
  }
  for (const brand of brands.values()) {
    const merged: TimelineBrand["spans"] = [];
    for (const span of brand.spans.sort((a, b) => a.startSec - b.startSec)) {
      const last = merged.at(-1);
      if (last && span.startSec <= last.endSec + 0.8) last.endSec = Math.max(last.endSec, span.endSec);
      else merged.push({ ...span });
    }
    brand.spans = merged;
  }
  return [...brands.values()];
}
