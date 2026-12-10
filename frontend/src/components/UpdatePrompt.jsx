import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { APP_BUILD_V } from "../brandAssets";
import { appKindFromPath, appUpdateDocumentUrl, dismissUpdateNotices } from "../utils/appUpdate";
import "./UpdatePrompt.css";

const EVENT_NAME = "app-update-available";
export const APPLIED_UPDATE_KEY = "app_update_applied_build";

/** Call from non-React code when a newer deploy is detected. */
export function signalAppUpdateAvailable(build, app) {
  try {
    window.dispatchEvent(new CustomEvent(EVENT_NAME, { detail: { build: build || null, app: app || null } }));
  } catch {
    /* ignore */
  }
}

export function applyAppUpdateNow(build) {
  if (build) {
    try {
      sessionStorage.setItem(APPLIED_UPDATE_KEY, build);
    } catch {
      /* ignore */
    }
  }
  dismissUpdateNotices();
  // Navigate in this turn. A waiting worker was leaving the bar up after every tap.
  window.location.replace(appUpdateDocumentUrl(window.location.href));
}

/**
 * Soft update banner for this app only. Login stays in localStorage.
 */
export default function UpdatePrompt() {
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [remoteBuild, setRemoteBuild] = useState(null);
  const kind = appKindFromPath(typeof window !== "undefined" ? window.location.pathname : "/");
  const label = kind === "admin"
    ? "نسخه جدید پنل مدیریت آماده است. بروزرسانی را بزنید."
    : "نسخه جدید اپ مشتری آماده است. بروزرسانی را بزنید.";

  useEffect(() => {
    document.documentElement.classList.toggle("has-update-prompt", visible);
    return () => document.documentElement.classList.remove("has-update-prompt");
  }, [visible]);

  useEffect(() => {
    function show(ev) {
      const build = ev?.detail?.build || null;
      const app = ev?.detail?.app;
      if (app && app !== kind) return;
      // A service-worker ping with no build, or a ping for the build already
      // on screen, must not bring the bar back.
      if (!build || build === APP_BUILD_V) {
        if (build === APP_BUILD_V) {
          setVisible(false);
          dismissUpdateNotices();
        }
        return;
      }
      setRemoteBuild(build);
      setVisible(true);
    }
    window.addEventListener(EVENT_NAME, show);
    let timer = 0;
    async function check() {
      if (!APP_BUILD_V || APP_BUILD_V === "dev") return;
      try {
        const res = await fetch(`/version.json?_=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) return;
        const data = await res.json();
        const remote = data?.build;
        if (!remote || remote === APP_BUILD_V) {
          setVisible(false);
          if (remote === APP_BUILD_V) dismissUpdateNotices();
          return;
        }
        setRemoteBuild(remote);
        setVisible(true);
      } catch {
        /* offline */
      }
    }
    check();
    timer = window.setInterval(check, 20000);
    const onVisible = () => {
      if (document.visibilityState === "visible") check();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", check);
    window.addEventListener("pageshow", check);
    return () => {
      window.removeEventListener(EVENT_NAME, show);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", check);
      window.removeEventListener("pageshow", check);
    };
  }, [kind]);

  const applyUpdate = useCallback(() => {
    if (busy) return;
    setBusy(true);
    setVisible(false);
    applyAppUpdateNow(remoteBuild);
  }, [busy, remoteBuild]);

  if (!visible) return null;

  return createPortal(
    <div className="update-prompt" role="status" aria-live="polite">
      <div className="update-prompt__inner">
        <span className="update-prompt__dot" aria-hidden="true" />
        <p className="update-prompt__text">{label}</p>
        <button type="button" className="update-prompt__btn" disabled={busy} onClick={applyUpdate}>
          {busy ? "در حال بروزرسانی…" : "بروزرسانی"}
        </button>
      </div>
    </div>,
    document.body,
  );
}
