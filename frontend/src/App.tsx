import { useEffect, useState } from "react";
import { CommandOverlay } from "./components/skydive/CommandOverlay";
import { SkydiveView } from "./components/skydive/SkydiveView";
import { LandingPage } from "./components/LandingPage";
import { hosted } from "./hosting";
import { isOverlayRoute } from "./lib/overlayState";

import "./dashboard.css";

export default function App() {
  const [showApp, setShowApp] = useState(() => window.location.hash === "#app");
  const [overlayMode, setOverlayMode] = useState(() =>
    isOverlayRoute(window.location.hash, window.location.search),
  );

  useEffect(() => {
    const update = () => {
      const nextOverlay = isOverlayRoute(window.location.hash, window.location.search);
      setOverlayMode(nextOverlay);
      if (hosted) {
        setShowApp(window.location.hash === "#app");
        window.scrollTo(0, 0);
      }
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  if (overlayMode) {
    return <CommandOverlay standalone />;
  }

  if (hosted && !showApp) return <LandingPage />;

  return (
    <main className="min-h-screen bg-[#040818] text-slate-100">
      <SkydiveView />
    </main>
  );
}
