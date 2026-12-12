"use client";

import { useState } from "react";

// Typical screens, in cm: a 6.1-inch phone playing an upright video and a 55-inch TV playing a wide one.
const SCREENS = [
  { key: "phone", name: "Phone", width: 6.5, height: 6.5 * 16 / 9 },
  { key: "tv", name: "55-inch TV", width: 121.8, height: 121.8 * 9 / 16 },
];
const cm = (value: number) => value < 10 ? value.toFixed(1) : value.toFixed(0);

/** The logo drawn at the share of the frame the rule asks for. shape = logo width / height. */
export function logoSize(areaPct: number, shape: number, screen: { width: number; height: number }) {
  const ratio = screen.width / screen.height;
  const width = Math.sqrt(areaPct / 100 * shape / ratio), height = Math.sqrt(areaPct / 100 * ratio / shape);
  const over = Math.max(width, height, 1); // more than 1: the whole logo no longer fits
  return { width: width / over, height: height / over, maxPct: 100 * Math.min(ratio / shape, shape / ratio), fits: over === 1 };
}

export function LogoPreview({ areaPct, logo }: { areaPct: number; logo: string }) {
  const [loaded, setLoaded] = useState({ logo: "", shape: 2 });
  const shape = loaded.logo === logo ? loaded.shape : 2;
  const sizes = SCREENS.map(screen => ({ ...screen, size: logoSize(areaPct, shape, screen) }));
  return <div className="stack tight">
    <div className="screens">{sizes.map(({ key, name, width, height, size }) => <figure key={key}>
      <div className={`screen ${key}`} role="img" aria-label={`Logo size on a ${name}`}>
        <span className={logo ? "logo" : "logo blank"} style={{ width: `${size.width * 100}%`, height: `${size.height * 100}%` }}>
          {logo && <img src={logo} alt="" onLoad={({ currentTarget: image }) => setLoaded({ logo, shape: image.naturalWidth / image.naturalHeight || 2 })} />}
        </span>
      </div>
      <figcaption><strong>{name}</strong>about {cm(size.width * width)} × {cm(size.height * height)} cm</figcaption>
    </figure>)}</div>
    {sizes.filter(({ size }) => logo && !size.fits).map(({ key, name, size }) => <p key={key} className="error" role="status">
      Your whole logo can fill at most {Math.floor(size.maxPct)}% of a {name === "Phone" ? "phone video" : "wide video"}. Choose a smaller size.
    </p>)}
    <small>{logo ? "The smallest logo that passes, in a full-screen video: upright on the phone, wide on the TV." : "Add your logo above to see it here. The box shows the smallest size that passes."}</small>
  </div>;
}
