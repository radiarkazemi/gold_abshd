/** Which installed app this URL belongs to. Admin and client do not share notices. */
export function appKindFromPath(pathname) {
  const path = String(pathname || "");
  if (path === "/admin.html" || path.startsWith("/admin")) return "admin";
  return "client";
}

/**
 * A different document than the PWA start URL.
 * iOS keeps the start URL after location.reload(), so the update tap
 * has to open index.html or admin.html and the new page settles back
 * onto / or /admin-hs-panel/.
 */
export function appUpdateDocumentUrl(href, now = Date.now()) {
  const current = new URL(href, "https://ghasrtala.ir");
  const kind = appKindFromPath(current.pathname);
  const url = new URL(kind === "admin" ? "/admin.html" : "/index.html", current.origin);
  url.searchParams.set("_upd", String(now));
  return url.toString();
}

const UPDATE_NOTICE_TAGS = ["app-update-client", "app-update-admin"];

/** Close the system update cards for both apps. */
export function dismissUpdateNotices() {
  if (typeof navigator === "undefined" || !navigator.serviceWorker) return;
  const close = (reg) => {
    if (!reg?.getNotifications) return;
    reg.getNotifications().then((notes) => {
      for (const note of notes) {
        if (UPDATE_NOTICE_TAGS.includes(note.tag)) note.close();
      }
    }).catch(() => {});
  };
  navigator.serviceWorker.getRegistration?.().then(close).catch(() => {});
  try {
    navigator.serviceWorker.controller?.postMessage({ type: "DISMISS_APP_UPDATE" });
    navigator.serviceWorker.controller?.postMessage({ type: "SKIP_WAITING" });
  } catch {
    /* ignore */
  }
}

/** Pretty route after the cache-bust document has loaded. */
export function settleAppEntryUrl(href) {
  const url = new URL(href, "https://ghasrtala.ir");
  if (url.pathname === "/index.html") url.pathname = "/";
  if (url.pathname === "/admin.html") url.pathname = "/admin-hs-panel/";
  url.searchParams.delete("_upd");
  const search = url.searchParams.toString();
  return `${url.pathname}${search ? `?${search}` : ""}${url.hash}`;
}
