import { StrictMode, useMemo, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { connected, hosted, subscribe } from "./hosting";
import "./index.css";

function Root() {
  const paired = useSyncExternalStore(subscribe, connected);
  const client = useMemo(() => new QueryClient({
    defaultOptions: {queries: {enabled: !hosted || paired, retry: 1, refetchOnWindowFocus: false}}
  }), [paired]);
  return <QueryClientProvider key={String(paired)} client={client}><App /></QueryClientProvider>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><Root /></StrictMode>);
