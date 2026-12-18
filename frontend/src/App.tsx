import { useEffect, useState } from "react";
import { SkydiveView } from "./components/skydive/SkydiveView";
import { LandingPage } from "./components/LandingPage";

export default function App() {
  const [showApp, setShowApp] = useState(() => window.location.hash === "#app");

  useEffect(() => {
    const syncRoute = () => setShowApp(window.location.hash === "#app");
    window.addEventListener("hashchange", syncRoute);
    return () => window.removeEventListener("hashchange", syncRoute);
  }, []);

  if (!showApp) {
    return <LandingPage />;
  }

  return (
    <main className="min-h-screen bg-[#05070b] text-slate-100 py-3">
      <SkydiveView />
    </main>
  );
}
