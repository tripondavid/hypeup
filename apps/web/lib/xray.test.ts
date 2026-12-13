import assert from "node:assert/strict";
import { test } from "node:test";
import type { ReframeGeometry, TrackedBoxSample } from "@contracts/types";
import {
  aggregateDetectedBrands,
  computeVideoContentBox,
  interpolateBoxes,
  interpolateCrop,
  projectBoxToCanvas,
} from "./xray";

test("computeVideoContentBox matches object-fit: contain without object-cover clipping", () => {
  // 9:16 portrait video inside 16:9 landscape monitor (800x450)
  const box = computeVideoContentBox(800, 450, 720, 1280);
  assert.equal(Math.round(box.height), 450);
  assert.ok(Math.abs(box.width - 253.125) < 0.01);
  assert.ok(Math.abs(box.left - (800 - box.width) / 2) < 0.01);
  assert.equal(box.top, 0);

  // 16:9 landscape video inside 9:16 portrait container (360x640)
  const letter = computeVideoContentBox(360, 640, 1920, 1080);
  assert.equal(letter.left, 0);
  assert.equal(Math.round(letter.width), 360);
  assert.ok(Math.abs(letter.height - 202.5) < 0.01);
  assert.ok(Math.abs(letter.top - (640 - letter.height) / 2) < 0.01);
});

test("interpolateCrop smoothly pan-and-scans and clamps to endpoints", () => {
  const track = [
    { tSec: 0, x: 100, y: 0, w: 607.5, h: 1080 },
    { tSec: 2, x: 500, y: 0, w: 607.5, h: 1080 },
  ];
  assert.equal(interpolateCrop(track, -1, 1920, 1080).x, 100);
  assert.equal(interpolateCrop(track, 1, 1920, 1080).x, 300);
  assert.equal(interpolateCrop(track, 5, 1920, 1080).x, 500);
});

test("interpolateBoxes interpolates coordinates and applies edge hold/fade", () => {
  const samples: TrackedBoxSample[] = [
    {
      tSec: 1.0,
      detections: [{ trackId: 1, label: "VOLT", isCompetitor: false, confidence: 0.8, box2d: [200, 300, 400, 500], screenAreaPct: 4 }],
    },
    {
      tSec: 3.0,
      detections: [{ trackId: 1, label: "VOLT", isCompetitor: false, confidence: 1.0, box2d: [400, 500, 600, 700], screenAreaPct: 4 }],
    },
  ];
  // Midpoint interpolation
  const mid = interpolateBoxes(samples, 2.0);
  assert.equal(mid.length, 1);
  assert.deepEqual(mid[0].box2d, [300, 400, 500, 600]);
  assert.ok(Math.abs(mid[0].confidence - 0.9) < 0.001);
  assert.equal(mid[0].opacity, 1);

  // Within edge hold (0.35s before 1.0s => 0.65..1.0)
  const held = interpolateBoxes(samples, 0.7);
  assert.equal(held[0].opacity, 1);

  // Mid fade-in (0.50..0.65)
  const fading = interpolateBoxes(samples, 0.575);
  assert.ok(fading[0].opacity > 0.4 && fading[0].opacity < 0.6);

  // Outside fade window
  assert.equal(interpolateBoxes(samples, 0.4).length, 0);
});

test("projectBoxToCanvas locks boxes in Source, Crop, and FIT_BLUR_PAD Clip views", () => {
  const cropGeom: ReframeGeometry = {
    srcWidth: 1920,
    srcHeight: 1080,
    dstWidth: 720,
    dstHeight: 1280,
    method: "LOGO_AWARE_CROP",
    cropTrack: [{ tSec: 0, x: 480, y: 0, w: 607.5, h: 1080 }],
  };
  // Box sits centered inside crop [x: 480..1087.5] => xmin=250 (480px) to xmax=566.4 (~1087.5px)
  const box: [number, number, number, number] = [200, 250, 700, 566.40625];

  const sourceProj = projectBoxToCanvas(box, cropGeom, "source", 0, 1920, 1080)!;
  assert.ok(Math.abs(sourceProj.x - 480) < 0.5);

  const clipProj = projectBoxToCanvas(box, cropGeom, "clip", 0, 720, 1280)!;
  assert.ok(Math.abs(clipProj.x) < 1);
  assert.ok(Math.abs(clipProj.w - 720) < 1);
  assert.ok(Math.abs(clipProj.y - 256) < 0.5);

  // Offscreen box outside crop window returns null
  assert.equal(projectBoxToCanvas([200, 10, 400, 100], cropGeom, "clip", 0, 720, 1280), null);

  // FIT_BLUR_PAD letterbox projection
  const padGeom: ReframeGeometry = { ...cropGeom, method: "FIT_BLUR_PAD", cropTrack: [{ tSec: 0, x: 0, y: 0, w: 1920, h: 1080 }] };
  // s = 720 / 1920 = 0.375; scaled height = 405; padY = (1280 - 405)/2 = 437.5
  const padProj = projectBoxToCanvas([0, 0, 1000, 1000], padGeom, "clip", 0, 720, 1280)!;
  assert.equal(Math.round(padProj.x), 0);
  assert.equal(Math.round(padProj.w), 720);
  assert.ok(Math.abs(padProj.y - 437.5) < 0.5);
  assert.ok(Math.abs(padProj.h - 405) < 0.5);
});

test("aggregateDetectedBrands prioritizes competitors and tracks peak timestamp", () => {
  const brands = aggregateDetectedBrands([
    {
      tSec: 1.5,
      detections: [
        { trackId: 1, label: "VOLT", isCompetitor: false, confidence: 0.9, box2d: [100, 100, 300, 300], screenAreaPct: 3.1 },
      ],
    },
    {
      tSec: 4.0,
      detections: [
        { trackId: 1, label: "VOLT", isCompetitor: false, confidence: 0.98, box2d: [100, 100, 300, 300], screenAreaPct: 5.0 },
        { trackId: 2, label: "Red Bull", isCompetitor: true, confidence: 0.88, box2d: [500, 500, 600, 600], screenAreaPct: 1.2 },
      ],
    },
  ]);
  assert.equal(brands.length, 2);
  assert.equal(brands[0].label, "Red Bull");
  assert.equal(brands[0].isCompetitor, true);
  assert.equal(brands[1].label, "VOLT");
  assert.equal(brands[1].peakTSec, 4.0);
  assert.equal(brands[1].maxAreaPct, 5.0);
});
