import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App.jsx";
import { APP_BUILD_V, BRAND_V } from "./brandAssets.js";
import { applyAdminPwaManifest, isAdminPanelPath, ADMIN_PANEL_SCOPE } from "./utils/adminManifest.js";

import { signalAppUpdateAvailable, applyAppUpdateNow, APPLIED_UPDATE_KEY } from "./components/UpdatePrompt.jsx";
import { appKindFromPath, settleAppEntryUrl } from "./utils/appUpdate.js";

// The update tap opens /index.html or /admin.html so iOS loads a fresh document.
// Settle that back onto the real route before the router and the admin manifest read it.
if (typeof window !== "undefined") {
  try {
    const settled = settleAppEntryUrl(window.location.href);
    const here = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (settled !== here) window.history.replaceState({}, "", settled);
  } catch {
    /* ignore */
  }
}

// Admin PWA: swap manifest/title before React mounts (Safari reads head early).
// Keep a trailing slash so the URL stays inside scope /admin-hs-panel/.
if (typeof window !== "undefined") {
  if (isAdminPanelPath()) {
    applyAdminPwaManifest();
    try {
      const url = new URL(window.location.href);
      if (url.pathname !== ADMIN_PANEL_SCOPE) {
        url.pathname = ADMIN_PANEL_SCOPE;
        window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
      }
    } catch {
      /* ignore */
    }
  }
}

// Register SW with the deploy build id so every code release can be detected.
// Admin uses the same root SW as the rest of the site. A nested admin-only
// worker left the page uncontrolled, so Android offered only a shortcut.
// Do NOT auto-reload on updates — show an in-app prompt (keeps login).
if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
  const swUrl = `/sw-notify.js?v=${APP_BUILD_V || BRAND_V}`;
  if (navigator.serviceWorker.getRegistrations) {
    navigator.serviceWorker.getRegistrations().then((regs) => {
      for (const reg of regs) {
        const script = reg.active?.scriptURL || reg.waiting?.scriptURL || reg.installing?.scriptURL || "";
        const scope = reg.scope || "";
        if (script.includes("/admin-hs-panel/sw.js") || scope.endsWith("/admin-hs-panel/")) {
          reg.unregister().catch(() => {});
        }
      }
    }).catch(() => {});
  }
  const ready = navigator.serviceWorker.register(swUrl, { scope: "/", updateViaCache: "none" }).catch(() => null);
  if (typeof window !== "undefined" && isAdminPanelPath()) {
    ready?.then(async (reg) => {
      if (!reg) return;
      try {
        await navigator.serviceWorker.ready;
      } catch {
        return;
      }
      if (navigator.serviceWorker.controller) return;
      try {
        if (sessionStorage.getItem("goldapp_admin_sw_kick") === (APP_BUILD_V || BRAND_V)) return;
        sessionStorage.setItem("goldapp_admin_sw_kick", APP_BUILD_V || BRAND_V);
      } catch {
        return;
      }
      window.location.reload();
    });
  }
  ready?.then((reg) => {
    if (!reg) return;
    const ping = () => reg.update().catch(() => {});
    ping();
    setInterval(ping, 20 * 1000);
    const offer = () => {
      if (!navigator.serviceWorker.controller) return;
      if (reg.waiting || reg.installing) signalAppUpdateAvailable();
    };
    if (reg.waiting) offer();
    reg.addEventListener("updatefound", () => {
      const installing = reg.installing;
      if (!installing) return;
      const onState = () => {
        if (
          (installing.state === "installed" || installing.state === "activated")
          && navigator.serviceWorker.controller
        ) {
          signalAppUpdateAvailable();
        }
      };
      onState();
      installing.addEventListener("statechange", onState);
    });
    navigator.serviceWorker.addEventListener("message", (event) => {
      if (event.data?.type === "APP_UPDATE_AVAILABLE") {
        signalAppUpdateAvailable(event.data.build, event.data.app);
      }
      if (event.data?.type === "APPLY_APP_UPDATE") {
        const mine = appKindFromPath(window.location.pathname);
        if (event.data.app && event.data.app !== mine) return;
        applyAppUpdateNow(event.data.build);
      }
    });
  });
}

// Poll version.json so open tabs learn about deploys even when SW is idle.
if (typeof window !== "undefined") {
  const knownBuild = APP_BUILD_V;
  let checking = false;
  async function checkForDeploy() {
    if (checking || !knownBuild || knownBuild === "dev") return;
    checking = true;
    try {
      const res = await fetch(`/version.json?_=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const remote = data?.build;
      if (!remote) return;
      if (remote === knownBuild) {
        try {
          sessionStorage.removeItem(APPLIED_UPDATE_KEY);
        } catch {
          /* ignore */
        }
        return;
      }
      signalAppUpdateAvailable(remote);
    } catch {
      // offline / transient — ignore
    } finally {
      checking = false;
    }
  }
  setTimeout(checkForDeploy, 500);
  setInterval(checkForDeploy, 20_000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") checkForDeploy();
  });
  window.addEventListener("focus", checkForDeploy);
  window.addEventListener("pageshow", checkForDeploy);
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>
);
