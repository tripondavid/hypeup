"use client";

import { useCallback, useEffect, useRef, type RefObject } from "react";
import type { ReframeGeometry, TrackedBoxSample } from "@contracts/types";
import {
  computeVideoContentBox, interpolateBoxes, projectBoxToCanvas, type ContentBox,
} from "@/lib/xray";
import { useMedia } from "./ui";

export interface XRayVideoPlayerProps {
  url: string;
  label: string;
  viewMode: "source" | "clip";
  xrayEnabled: boolean;
  trackedBoxes?: TrackedBoxSample[];
  reframeGeometry?: ReframeGeometry;
  /** Used when viewMode === "source" to convert source time to clip-relative time. */
  clipStartSec?: number;
  clipEndSec?: number;
  /** Hook drawn over the clip, for demo mode where it is not in the MP4. */
  hookPreviewText?: string;
  showNativeControls?: boolean;
  className?: string;
  videoRef?: RefObject<HTMLVideoElement | null>;
  onTimeUpdate?: (timeSec: number) => void;
  onPlayStateChange?: (playing: boolean) => void;
}

type FrameVideoElement = HTMLVideoElement & {
  requestVideoFrameCallback?: (callback: (now: number, metadata: { mediaTime: number }) => void) => number;
  cancelVideoFrameCallback?: (handle: number) => void;
};

function drawCornerBracket(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, color: string) {
  const corner = Math.max(8, Math.min(18, Math.min(w, h) * 0.25));
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.5;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  // Top-left
  ctx.moveTo(x, y + corner); ctx.lineTo(x, y); ctx.lineTo(x + corner, y);
  // Top-right
  ctx.moveTo(x + w - corner, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y + corner);
  // Bottom-right
  ctx.moveTo(x + w, y + h - corner); ctx.lineTo(x + w, y + h); ctx.lineTo(x + w - corner, y + h);
  // Bottom-left
  ctx.moveTo(x + corner, y + h); ctx.lineTo(x, y + h); ctx.lineTo(x, y + h - corner);
  ctx.stroke();
}

export function XRayVideoPlayer({
  url,
  label,
  viewMode,
  xrayEnabled,
  trackedBoxes = [],
  reframeGeometry,
  clipStartSec = 0,
  clipEndSec,
  hookPreviewText,
  showNativeControls = false,
  className = "",
  videoRef: externalRef,
  onTimeUpdate,
  onPlayStateChange,
}: XRayVideoPlayerProps) {
  const source = useMedia(url);
  const stageRef = useRef<HTMLDivElement>(null);
  const internalVideoRef = useRef<HTMLVideoElement>(null);
  const videoRef = externalRef ?? internalVideoRef;
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const contentBoxRef = useRef<ContentBox>({ left: 0, top: 0, width: 0, height: 0 });
  const hookPillRef = useRef<HTMLDivElement>(null);

  const propsRef = useRef({ viewMode, xrayEnabled, trackedBoxes, reframeGeometry, clipStartSec, clipEndSec });
  propsRef.current = { viewMode, xrayEnabled, trackedBoxes, reframeGeometry, clipStartSec, clipEndSec };

  const hookRef = useRef({ hookPreviewText, viewMode, clipStartSec });
  hookRef.current = { hookPreviewText, viewMode, clipStartSec };

  const syncCanvasBox = useCallback(() => {
    const stage = stageRef.current;
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!stage || !video || !canvas) return;
    const rect = stage.getBoundingClientRect();
    const box = computeVideoContentBox(rect.width, rect.height, video.videoWidth, video.videoHeight);
    contentBoxRef.current = box;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.style.left = `${box.left}px`;
    canvas.style.top = `${box.top}px`;
    canvas.style.width = `${box.width}px`;
    canvas.style.height = `${box.height}px`;
    const pxW = Math.max(1, Math.round(box.width * dpr));
    const pxH = Math.max(1, Math.round(box.height * dpr));
    if (canvas.width !== pxW || canvas.height !== pxH) {
      canvas.width = pxW;
      canvas.height = pxH;
    }
  }, [videoRef]);

  const drawFrame = useCallback((mediaTime: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const { width: cssW, height: cssH } = contentBoxRef.current;
    const dpr = cssW > 0 ? canvas.width / cssW : 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    // Update live hook preview pill visibility smoothly at clip start without causing React re-renders.
    const hk = hookRef.current;
    if (hookPillRef.current) {
      const clipT = hk.viewMode === "source" ? mediaTime - hk.clipStartSec : mediaTime;
      const visible = hk.viewMode === "clip" && Boolean(hk.hookPreviewText?.trim())
        && clipT >= 0 && clipT < 3.5;
      hookPillRef.current.style.opacity = visible ? "1" : "0";
    }

    const {
      viewMode: mode, xrayEnabled: show, trackedBoxes: boxes, reframeGeometry: geom, clipStartSec: startSec, clipEndSec: endSec,
    } = propsRef.current;
    if (!show || cssW <= 1 || cssH <= 1) return;

    const tClip = mode === "source" ? mediaTime - startSec : mediaTime;
    const inSourceClipWindow = mode !== "source" || (
      mediaTime >= startSec - 0.5 && (endSec === undefined || mediaTime <= endSec + 0.5)
    );
    if (!inSourceClipWindow) return;

    const active = interpolateBoxes(boxes, tClip);
    if (!active.length) return;

    for (const det of active) {
      const projected = projectBoxToCanvas(det.box2d, geom, mode, tClip, cssW, cssH);
      if (!projected) continue;
      const color = det.isCompetitor ? "#ef4444" : "#10b981";
      ctx.save();
      ctx.globalAlpha = det.opacity;
      ctx.fillStyle = det.isCompetitor ? "rgba(239, 68, 68, 0.14)" : "rgba(16, 185, 129, 0.10)";
      ctx.fillRect(projected.x, projected.y, projected.w, projected.h);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.strokeRect(projected.x, projected.y, projected.w, projected.h);
      drawCornerBracket(ctx, projected.x, projected.y, projected.w, projected.h, color);

      const confPct = Math.round(det.confidence * 100);
      const area = (mode === "clip" ? projected.areaPct : det.screenAreaPct).toFixed(1);
      const text = det.isCompetitor
        ? `COMPETITOR: ${det.label}`
        : `${det.label} · ${confPct}% · ${area}%`;
      ctx.font = "600 11px system-ui, -apple-system, sans-serif";
      const padX = 7;
      const pillW = ctx.measureText(text).width + padX * 2;
      const pillH = 20;
      const pillX = Math.max(2, Math.min(cssW - pillW - 2, projected.x));
      const pillY = projected.y > pillH + 4 ? projected.y - pillH - 3 : Math.min(cssH - pillH - 2, projected.y + 3);

      ctx.fillStyle = det.isCompetitor ? "rgba(127, 29, 29, 0.92)" : "rgba(15, 23, 42, 0.88)";
      ctx.beginPath();
      ctx.roundRect(pillX, pillY, pillW, pillH, 5);
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.fillStyle = "#ffffff";
      ctx.fillText(text, pillX + padX, pillY + 13.5);
      ctx.restore();
    }
  }, []);

  useEffect(() => {
    const video = videoRef.current as FrameVideoElement | null;
    const stage = stageRef.current;
    if (!video || !stage) return;

    syncCanvasBox();
    drawFrame(video.currentTime || 0);

    const observer = new ResizeObserver(() => {
      syncCanvasBox();
      drawFrame(video.currentTime || 0);
    });
    observer.observe(stage);

    let active = true;
    let rafId = 0;
    let rvfcId = 0;

    const scheduleFrame = () => {
      if (!active) return;
      if (video.requestVideoFrameCallback) {
        rvfcId = video.requestVideoFrameCallback((_now, metadata) => {
          if (!active) return;
          drawFrame(metadata.mediaTime);
          if (!video.paused && !video.ended) scheduleFrame();
        });
      } else {
        rafId = window.requestAnimationFrame(() => {
          if (!active) return;
          drawFrame(video.currentTime || 0);
          if (!video.paused && !video.ended) scheduleFrame();
        });
      }
    };

    const handlePlay = () => {
      onPlayStateChange?.(true);
      scheduleFrame();
    };
    const handlePauseOrEnd = () => {
      onPlayStateChange?.(false);
      drawFrame(video.currentTime || 0);
    };
    const handleMeta = () => {
      syncCanvasBox();
      drawFrame(video.currentTime || 0);
    };
    const handleSeek = () => {
      onTimeUpdate?.(video.currentTime || 0);
      drawFrame(video.currentTime || 0);
    };
    const handleTime = () => {
      onTimeUpdate?.(video.currentTime || 0);
      if (video.paused) drawFrame(video.currentTime || 0);
    };

    video.addEventListener("loadedmetadata", handleMeta);
    video.addEventListener("seeked", handleSeek);
    video.addEventListener("timeupdate", handleTime);
    video.addEventListener("play", handlePlay);
    video.addEventListener("pause", handlePauseOrEnd);
    video.addEventListener("ended", handlePauseOrEnd);
    if (!video.paused && !video.ended) scheduleFrame();

    return () => {
      active = false;
      observer.disconnect();
      if (rafId) window.cancelAnimationFrame(rafId);
      if (rvfcId && video.cancelVideoFrameCallback) video.cancelVideoFrameCallback(rvfcId);
      video.removeEventListener("loadedmetadata", handleMeta);
      video.removeEventListener("seeked", handleSeek);
      video.removeEventListener("timeupdate", handleTime);
      video.removeEventListener("play", handlePlay);
      video.removeEventListener("pause", handlePauseOrEnd);
      video.removeEventListener("ended", handlePauseOrEnd);
    };
  }, [drawFrame, onPlayStateChange, onTimeUpdate, source, syncCanvasBox, videoRef]);

  useEffect(() => {
    const video = videoRef.current;
    syncCanvasBox();
    drawFrame(video?.currentTime || 0);
  }, [viewMode, xrayEnabled, trackedBoxes, reframeGeometry, clipStartSec, clipEndSec, hookPreviewText, drawFrame, syncCanvasBox, videoRef]);

  return (
    <div ref={stageRef} className={`xray-stage ${className}`.trim()}>
      <video
        ref={videoRef}
        src={source || undefined}
        controls={showNativeControls}
        playsInline
        preload="metadata"
        aria-label={label}
      />
      <canvas ref={canvasRef} className="xray-canvas" aria-hidden="true" />
      <div ref={hookPillRef} className="xray-hook-pill" style={{ opacity: 0 }}>
        <span>{hookPreviewText}</span>
      </div>
    </div>
  );
}
