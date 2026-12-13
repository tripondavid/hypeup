"use client";

import { useEffect, useState } from "react";

// Typical screens, in cm: a 6.1-inch phone playing an upright video and a 55-inch TV playing a wide one.
const SCREENS = [
  { key: "phone", name: "Phone", width: 6.5, height: 6.5 * 16 / 9 },
  { key: "tv", name: "55-inch TV", width: 121.8, height: 121.8 * 9 / 16 },
];
const cm = (value: number) => value < 10 ? value.toFixed(1) : value.toFixed(0);

/** The logo drawn at the share of the frame the rule asks for. shape = logo width / height. */
function logoSize(areaPct: number, shape: number, screen: { width: number; height: number }) {
  const ratio = screen.width / screen.height;
  return { width: Math.sqrt(areaPct / 100 * shape / ratio), height: Math.sqrt(areaPct / 100 * ratio / shape) };
}

/** The most of a video this logo can cover without being cut off, upright or wide: no video could pass a higher minimum. */
export function maxLogoPct(shape: number) {
  const most = Math.min(...SCREENS.map(({ width, height }) => Math.min(width / height / shape, shape * height / width)));
  return Math.max(0.1, Math.floor(most * 1000) / 10);
}

/** Width / height of the logo; 2 until there is one. */
export function useLogoShape(logo: string) {
  const [loaded, setLoaded] = useState({ logo: "", shape: 2 });
  useEffect(() => {
    if (!logo) return;
    const image = new Image();
    image.onload = () => setLoaded({ logo, shape: image.naturalWidth / image.naturalHeight || 2 });
    image.src = logo;
    return () => { image.onload = null; };
  }, [logo]);
  return loaded.logo === logo ? loaded.shape : 2;
}

/** How big the logo has to be in a video. It can't be set higher than the whole logo fits. */
export function LogoSizeField({ value, logo, onChange }: { value: string; logo: string; onChange: (value: string) => void }) {
  const shape = useLogoShape(logo);
  const max = maxLogoPct(shape);
  const limit = (typed: string) => Number(typed) > max ? String(max) : typed;
  useEffect(() => { if (limit(value) !== value) onChange(limit(value)); }); // a new logo can lower the limit
  return <>
    <div className="size">
      <input type="range" aria-label="Logo size" min={0.1} max={max} step={0.1} value={value} onChange={e => onChange(e.target.value)} />
      <label><span className="sr-only">Logo size, % of the screen</span><input type="number" min={0.1} max={max} step={0.1} value={value} onChange={e => onChange(limit(e.target.value))} required /></label>
      <span className="muted">% of the screen</span>
    </div>
    <div className="screens">{SCREENS.map(screen => {
      const size = logoSize(Math.min(Number(value) || 0, max), shape, screen);
      return <figure key={screen.key}>
        <div className={`screen ${screen.key}`} role="img" aria-label={`Logo size on a ${screen.name}`}>
          <span className={logo ? "logo" : "logo blank"} style={{ width: `${size.width * 100}%`, height: `${size.height * 100}%` }}>{logo && <img src={logo} alt="" />}</span>
        </div>
        <figcaption><strong>{screen.name}</strong>about {cm(size.width * screen.width)} × {cm(size.height * screen.height)} cm</figcaption>
      </figure>;
    })}</div>
    <small>{logo ? `The smallest logo that passes. ${max}% is the most you can ask for: your whole logo doesn’t fit any bigger in an upright video.`
      : "Add your logo above to see it here. The box shows the smallest size that passes."}</small>
  </>;
}
