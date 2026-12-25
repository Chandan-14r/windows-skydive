import { useEffect, useRef } from "react";

export type ReactorState = "idle" | "listening" | "thinking" | "speaking" | "alert" | "muted";

interface Props {
  state?: ReactorState;
  size?: number;
  label?: string;
  amplitude?: number;
}

type Vec3 = [number, number, number];

const PITCH = (17 * Math.PI) / 180;
const COS_P = Math.cos(PITCH);
const SIN_P = Math.sin(PITCH);
const CAM_D = 4.2;
const FLOOR_Y = -1.0;
const SPHERE_R = 0.46;
const N_RING = 64;
const N_GLOBE = 36;

function rotX(v: Vec3, a: number): Vec3 {
  const c = Math.cos(a), s = Math.sin(a);
  return [v[0], v[1] * c - v[2] * s, v[1] * s + v[2] * c];
}
function rotY(v: Vec3, a: number): Vec3 {
  const c = Math.cos(a), s = Math.sin(a);
  return [v[0] * c + v[2] * s, v[1], -v[0] * s + v[2] * c];
}
function rotZ(v: Vec3, a: number): Vec3 {
  const c = Math.cos(a), s = Math.sin(a);
  return [v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2]];
}
function project(v: Vec3, cx: number, cy: number, r: number): [number, number, number] {
  const y = v[1] * COS_P - v[2] * SIN_P;
  const z = v[1] * SIN_P + v[2] * COS_P;
  const s = CAM_D / (CAM_D - z);
  return [cx + v[0] * s * r, cy - y * s * r, z];
}

function unitCircle(count: number): Vec3[] {
  const out: Vec3[] = [];
  for (let i = 0; i < count; i++) {
    const t = (i / count) * Math.PI * 2;
    out.push([Math.cos(t), 0, Math.sin(t)]);
  }
  return out;
}

const BASE_RING = unitCircle(N_RING);
const LAT_RINGS: Vec3[][] = [-58, -30, 0, 30, 58].map((deg) => {
  const la = (deg * Math.PI) / 180;
  const cl = Math.cos(la) * SPHERE_R;
  const sl = Math.sin(la) * SPHERE_R;
  const out: Vec3[] = [];
  for (let i = 0; i < N_GLOBE; i++) {
    const t = (i / N_GLOBE) * Math.PI * 2;
    out.push([Math.cos(t) * cl, sl, Math.sin(t) * cl]);
  }
  return out;
});
const LON_RINGS: Vec3[][] = Array.from({ length: 6 }, (_, k) => {
  const lo = (k * Math.PI) / 6;
  const clo = Math.cos(lo) * SPHERE_R;
  const slo = Math.sin(lo) * SPHERE_R;
  const out: Vec3[] = [];
  for (let i = 0; i < N_GLOBE; i++) {
    const t = (i / N_GLOBE) * Math.PI * 2;
    out.push([Math.cos(t) * clo, Math.sin(t) * SPHERE_R, Math.cos(t) * slo]);
  }
  return out;
});

// Deterministic motes so frames stay visually calm without Math.random churn
const MOTES = Array.from({ length: 18 }, (_, i) => ({
  r: 1.05 + ((i * 37) % 100) / 220,
  a: i * 1.618 * Math.PI,
  y: (((i * 53) % 100) / 100 - 0.5) * 0.95,
  s: 0.25 + ((i * 29) % 100) / 140,
}));

function drawCued(
  ctx: CanvasRenderingContext2D,
  pts: [number, number, number][],
  rgb: string,
  aFront: number,
  aBack: number,
  width: number,
  part: "front" | "back",
) {
  ctx.lineCap = "round";
  ctx.lineWidth = width;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    const zm = (a[2] + b[2]) * 0.5;
    if (part === "back" ? zm >= 0 : zm < 0) continue;
    const alpha =
      part === "back"
        ? aBack * (0.35 + 0.65 * Math.max(0, 1 + zm))
        : aFront * (0.55 + 0.45 * Math.min(1, zm));
    ctx.strokeStyle = `rgba(${rgb}, ${alpha.toFixed(3)})`;
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
  }
}

export function JarvisReactor({ state = "idle", size = 180, label = "", amplitude }: Props) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(size * dpr);
    canvas.height = Math.round(size * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const lightMode = Boolean(canvas.closest('[data-theme="light"]'));
    const palette =
      state === "alert"
        ? { main: "245, 158, 11", acc: "251, 191, 36" }
        : state === "muted"
          ? { main: "244, 63, 94", acc: "251, 113, 133" }
          : state === "thinking"
            ? { main: lightMode ? "2, 132, 199" : "56, 189, 248", acc: "251, 191, 36" }
            : state === "speaking"
              ? { main: lightMode ? "5, 150, 105" : "52, 211, 153", acc: lightMode ? "2, 132, 199" : "68, 219, 255" }
              : { main: lightMode ? "2, 132, 199" : "68, 219, 255", acc: lightMode ? "14, 165, 233" : "125, 232, 255" };

    const cx = size * 0.5;
    const cy = size * 0.44;
    const r = size * 0.285;

    // Cache static platform rings & globe latitudes once per state/size change
    const backCache = document.createElement("canvas");
    backCache.width = canvas.width;
    backCache.height = canvas.height;
    const bctx = backCache.getContext("2d");
    const frontLatCache = document.createElement("canvas");
    frontLatCache.width = canvas.width;
    frontLatCache.height = canvas.height;
    const fctx = frontLatCache.getContext("2d");

    if (bctx && fctx) {
      bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      fctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const [fx, fy] = project([0, FLOOR_Y, 0], cx, cy, r);
      bctx.save();
      bctx.translate(fx, fy);
      bctx.scale(1, Math.sin(PITCH) * 1.25);
      const glowR = r * 1.32;
      const g = bctx.createRadialGradient(0, 0, 0, 0, 0, glowR);
      g.addColorStop(0, `rgba(${palette.main}, 0.24)`);
      g.addColorStop(0.5, `rgba(${palette.main}, 0.08)`);
      g.addColorStop(1, `rgba(${palette.main}, 0)`);
      bctx.fillStyle = g;
      bctx.beginPath();
      bctx.arc(0, 0, glowR, 0, Math.PI * 2);
      bctx.fill();
      bctx.restore();

      const specs: [number, number, number][] = [
        [1.2, 0.52, 1.3],
        [1.02, 0.28, 0.9],
        [0.74, 0.36, 1.0],
        [0.46, 0.2, 0.9],
      ];
      for (const [rr, alpha, w] of specs) {
        const pts = BASE_RING.map(([x, , z]) => project([x * rr, FLOOR_Y, z * rr], cx, cy, r));
        drawCued(bctx, pts, palette.main, alpha, alpha * 0.72, w, "back");
        drawCued(bctx, pts, palette.main, alpha, alpha * 0.72, w, "front");
      }
      for (const ring of LAT_RINGS) {
        const pts = ring.map((v) => project(v, cx, cy, r));
        drawCued(bctx, pts, palette.main, 0.45, 0.16, 0.85, "back");
        drawCued(fctx, pts, palette.main, 0.44, 0.15, 0.85, "front");
      }
    }

    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    let spin = 0.6;
    let rafId = 0;
    let lastTs = performance.now();

    const renderFrame = (ts: number) => {
      const dt = Math.min(0.08, Math.max(0, (ts - lastTs) / 1000));
      lastTs = ts;
      const rate =
        state === "muted" ? 0.12 :
        state === "thinking" ? 1.85 :
        state === "speaking" ? 1.15 :
        state === "listening" ? 0.85 :
        state === "alert" ? 1.35 : 0.38;
      if (!reduced) spin += dt * rate;

      const baseAmp =
        typeof amplitude === "number" ? amplitude :
        state === "speaking" ? 0.55 + 0.35 * Math.abs(Math.sin(spin * 3.8)) :
        state === "listening" ? 0.34 + 0.16 * Math.sin(spin * 3.1) :
        state === "thinking" ? 0.42 + 0.15 * Math.cos(spin * 4.5) :
        state === "alert" ? 0.58 + 0.28 * Math.abs(Math.sin(spin * 5.0)) :
        state === "muted" ? 0.04 : 0.16;

      ctx.clearRect(0, 0, size, size);
      ctx.drawImage(backCache, 0, 0, size, size);

      // Platform spectrum ticks
      const nTicks = 56;
      const live = state !== "idle" && state !== "muted";
      ctx.lineWidth = 1.25;
      for (let i = 0; i < nTicks; i++) {
        const ang = (i / nTicks) * Math.PI * 2 + spin * 0.25;
        const wob = 0.5 + 0.5 * Math.sin(ang * 5 + spin * 5.5) * Math.cos(ang * 3 - spin * 2.1);
        const h = 0.03 + (live ? 0.22 * baseAmp * wob : 0.05 * wob);
        const bx = Math.cos(ang) * 1.2;
        const bz = Math.sin(ang) * 1.2;
        const [x0, y0, z0] = project([bx, FLOOR_Y, bz], cx, cy, r);
        const [x1, y1] = project([bx, FLOOR_Y + h, bz], cx, cy, r);
        ctx.strokeStyle = `rgba(${live ? palette.acc : palette.main}, ${(z0 >= 0 ? 0.62 : 0.22) * (0.55 + baseAmp * 0.7)})`;
        ctx.beginPath();
        ctx.moveTo(x0, y0);
        ctx.lineTo(x1, y1);
        ctx.stroke();
      }

      // Vertical projection beam
      const [fx, fy] = project([0, FLOOR_Y, 0], cx, cy, r);
      const beamW = r * 0.34;
      const topY = cy - r * 0.06;
      const vg = ctx.createLinearGradient(0, fy, 0, topY);
      vg.addColorStop(0, `rgba(${palette.main}, ${0.18 + 0.16 * baseAmp})`);
      vg.addColorStop(1, `rgba(${palette.main}, 0)`);
      ctx.fillStyle = vg;
      ctx.beginPath();
      ctx.moveTo(fx - beamW, fy);
      ctx.lineTo(fx + beamW, fy);
      ctx.lineTo(fx + beamW * 0.55, topY);
      ctx.lineTo(fx - beamW * 0.55, topY);
      ctx.closePath();
      ctx.fill();

      // Build gyro + orbit rings once per frame
      const g1Pts = BASE_RING.map((v) => project(rotZ(rotX(rotY([v[0] * 0.92, v[1], v[2] * 0.92], spin * 1.1), 0.58), 0.35), cx, cy, r));
      const g2Pts = BASE_RING.map((v) => project(rotX(rotY([v[0] * 1.1, v[1], v[2] * 1.1], -spin * 0.78), -0.82), cx, cy, r));
      const eqPts = BASE_RING.map((v) => project(rotY([v[0] * 1.32, v[1], v[2] * 1.32], spin * 0.55), cx, cy, r));
      const lonProj = LON_RINGS.map((ring) => ring.map((v) => project(rotY(v, spin * 0.55), cx, cy, r)));

      // Back halves (behind core)
      drawCued(ctx, eqPts, palette.acc, 0.72, 0.18, 1.0, "back");
      drawCued(ctx, g2Pts, palette.main, 0.72, 0.2, 1.1, "back");
      drawCued(ctx, g1Pts, palette.acc, 0.85, 0.22, 1.45, "back");
      for (const lp of lonProj) drawCued(ctx, lp, palette.main, 0.38, 0.12, 0.75, "back");

      // Holographic core sphere
      const coreR = r * SPHERE_R * (0.94 + baseAmp * 0.14);
      const coreG = ctx.createRadialGradient(cx - coreR * 0.22, cy - coreR * 0.22, coreR * 0.08, cx, cy, coreR * 1.25);
      coreG.addColorStop(0, `rgba(255, 255, 255, ${(0.55 + baseAmp * 0.35).toFixed(3)})`);
      coreG.addColorStop(0.32, `rgba(${palette.acc}, ${(0.42 + baseAmp * 0.35).toFixed(3)})`);
      coreG.addColorStop(0.7, `rgba(${palette.main}, ${(0.18 + baseAmp * 0.18).toFixed(3)})`);
      coreG.addColorStop(1, `rgba(${palette.main}, 0)`);
      ctx.fillStyle = coreG;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR * 1.25, 0, Math.PI * 2);
      ctx.fill();

      // Front halves (in front of core)
      ctx.drawImage(frontLatCache, 0, 0, size, size);
      for (const lp of lonProj) drawCued(ctx, lp, palette.main, 0.42, 0.14, 0.8, "front");
      drawCued(ctx, g1Pts, palette.acc, 0.88, 0.24, 1.5, "front");
      drawCued(ctx, g2Pts, palette.main, 0.72, 0.2, 1.15, "front");
      drawCued(ctx, eqPts, palette.acc, 0.78, 0.2, 1.0, "front");

      // Three equatorial tracer beads
      for (let t = 0; t < 3; t++) {
        const a = spin * 0.85 + (t * Math.PI * 2) / 3;
        const [tx, ty, tz] = project([Math.cos(a) * 1.32, 0, Math.sin(a) * 1.32], cx, cy, r);
        const rad = tz >= 0 ? 3.1 : 1.9;
        ctx.fillStyle = `rgba(${palette.acc}, ${tz >= 0 ? 0.95 : 0.4})`;
        ctx.beginPath();
        ctx.arc(tx, ty, rad, 0, Math.PI * 2);
        ctx.fill();
      }

      // Drifting telemetry motes
      for (const m of MOTES) {
        const a = m.a + spin * m.s * 0.32;
        const y = m.y + Math.sin(spin * m.s + m.a) * 0.08;
        const [mx, my, mz] = project([Math.cos(a) * m.r, y, Math.sin(a) * m.r], cx, cy, r);
        ctx.fillStyle = `rgba(${palette.main}, ${mz >= 0 ? 0.55 : 0.2})`;
        ctx.beginPath();
        ctx.arc(mx, my, mz >= 0 ? 1.5 : 1.0, 0, Math.PI * 2);
        ctx.fill();
      }

      if (!reduced && !document.hidden) {
        rafId = requestAnimationFrame(renderFrame);
      }
    };

    const onVis = () => {
      cancelAnimationFrame(rafId);
      if (!document.hidden && !reduced) {
        lastTs = performance.now();
        rafId = requestAnimationFrame(renderFrame);
      }
    };
    document.addEventListener("visibilitychange", onVis);
    rafId = requestAnimationFrame(renderFrame);
    return () => {
      cancelAnimationFrame(rafId);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [size, state, amplitude]);

  return (
    <div className="mk-reactor" style={{ width: size, height: size }} aria-label={`JARVIS reactor ${state}`}>
      <canvas ref={canvasRef} style={{ width: size, height: size }} />
      {label && <span className="mk-reactor-label">{label}</span>}
    </div>
  );
}
