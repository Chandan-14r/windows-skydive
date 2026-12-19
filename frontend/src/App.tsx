import { useEffect, useState } from "react";
import { SkydiveView } from "./components/skydive/SkydiveView";
import { LandingPage } from "./components/LandingPage";
import { hosted } from "./hosting";

import "./dashboard.css";

export default function App() {
  const [showApp, setShowApp] = useState(() => window.location.hash === "#app");
  useEffect(() => {
    if (!hosted) return;
    const update = () => {
      setShowApp(window.location.hash === "#app");
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  if (hosted && !showApp) return <LandingPage />;

  return (
    <main className="min-h-screen bg-[#040818] text-slate-100">
      <SkydiveView />
    </main>
  );
}
