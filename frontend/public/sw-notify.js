/* Admin notification service worker.
   - Shows a brief heads-up / popup card (not sound-only)
   - Prefers custom in-app sound via open clients; OS default only as fallback
   - Handles Web Push when the panel is backgrounded / phone locked
   The build id below is rewritten on every production build so an
   already-installed PWA sees a new worker and can offer بروزرسانی. */
const APP_BUILD = "dev";
const BUILD_CACHE = "ghasrtala-build";

function clientAppKind(client) {
  try {
    return (client.url || "").includes("/admin") ? "admin" : "client";
  } catch {
    return "client";
  }
}

async function announceAppUpdate() {
  const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  let sawClient = false;
  let sawAdmin = false;
  for (const client of clients) {
    const app = clientAppKind(client);
    if (app === "admin") sawAdmin = true;
    else sawClient = true;
    try {
      client.postMessage({ type: "APP_UPDATE_AVAILABLE", build: APP_BUILD, app });
    } catch {
      /* ignore */
    }
  }
  const stamp = Date.now();
  const notices = [];
  if (sawClient) {
    notices.push({
      title: "نسخه جدید اپ مشتری",
      tag: "app-update-client",
      url: `/index.html?_upd=${stamp}`,
    });
  }
  if (sawAdmin) {
    notices.push({
      title: "نسخه جدید پنل مدیریت",
      tag: "app-update-admin",
      url: `/admin.html?_upd=${stamp}`,
    });
  }
  for (const notice of notices) {
    try {
      await self.registration.showNotification(notice.title, {
        body: "برای دیدن تغییرات، بروزرسانی را بزنید",
        dir: "rtl",
        lang: "fa",
        tag: notice.tag,
        renotify: true,
        data: { kind: "app_update", url: notice.url },
        actions: [{ action: "update", title: "بروزرسانی" }],
      });
    } catch {
      /* Notification permission is optional; the in-app bar still shows. */
    }
  }
}

function closeUpdateNotices() {
  return self.registration.getNotifications().then((notes) => {
    for (const note of notes) {
      if (note.tag === "app-update-client" || note.tag === "app-update-admin") note.close();
    }
  });
}

self.addEventListener("install", (event) => {
  // Take control on this install. A worker left waiting kept the بروزرسانی
  // bar on screen after every tap.
  self.skipWaiting();
  if (self.registration.active) event.waitUntil(announceAppUpdate());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(BUILD_CACHE);
      await cache.put("build", new Response(APP_BUILD));
      await self.clients.claim();
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k !== BUILD_CACHE).map((k) => caches.delete(k)));
    })()
  );
});

// Chrome Android treats a worker without fetch as a page shortcut, not a
// real installable web app. Pass through the network; do not cache.
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const navigate = event.request.mode === "navigate";
  event.respondWith(
    fetch(event.request, navigate ? { cache: "reload" } : undefined).catch(
      () => new Response("", { status: 504, statusText: "offline" })
    )
  );
});

const ADMIN_PATH = "/admin-hs-panel/";

function absoluteUrl(path) {
  try {
    return new URL(path || ADMIN_PATH, self.location.origin).href;
  } catch {
    return path || ADMIN_PATH;
  }
}

function openAdminPanel(url) {
  const target = absoluteUrl(url || ADMIN_PATH);
  return self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async (all) => {
    for (const client of all) {
      try {
        const href = client.url || "";
        if (href.includes("/admin") && "focus" in client) {
          await client.focus();
          if ("navigate" in client) {
            try {
              await client.navigate(target);
            } catch {
              /* ignore */
            }
          }
          return;
        }
      } catch {
        /* ignore */
      }
    }
    if (self.clients.openWindow) {
      await self.clients.openWindow(target);
    }
  });
}

function notifyClients(message) {
  return self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((all) => {
    for (const client of all) {
      try {
        client.postMessage(message);
      } catch {
        /* ignore */
      }
    }
    return all;
  });
}

/** The admin panel is already on screen, so the Windows corner card is a second alert. */
function adminPanelIsOnScreen(clients) {
  return (clients || []).some((client) => {
    const href = String((client && client.url) || "");
    if (!href.includes("/admin")) return false;
    return client.visibilityState === "visible" || client.focused === true;
  });
}

/**
 * Brief-mode popup: rich notification with actions + image so Android
 * heads-up / Samsung "brief" style shows a card, not sound-only.
 */
function showAdminNotification(title, options) {
  const opts = options || {};
  const icon = opts.icon ? absoluteUrl(opts.icon) : absoluteUrl("/gt-icon-192.png");
  const image = opts.image ? absoluteUrl(opts.image) : icon;
  const kind = (opts.data && opts.data.type) || "new_order";
  const finalOpts = {
    body: opts.body || "اعلان جدید از پنل مدیریت",
    dir: "rtl",
    lang: "fa",
    tag: opts.tag || `admin-alert-${Date.now()}`,
    renotify: true,
    // Helps Android show a persistent/heads-up card instead of sound-only.
    requireInteraction: true,
    // When a client will play our custom WAV, suppress the OS default ding.
    silent: opts.silent === true,
    vibrate: opts.vibrate || (kind === "new_kyc"
      ? [160, 80, 160, 80, 280]
      : [280, 120, 180, 120, 280, 120, 400]),
    icon,
    badge: opts.badge ? absoluteUrl(opts.badge) : icon,
    image,
    actions: opts.actions || [
      { action: "open", title: "مشاهده" },
      { action: "dismiss", title: "بستن" },
    ],
    data: { url: ADMIN_PATH, kind, ...(opts.data || {}) },
    timestamp: Date.now(),
  };
  // Non-standard; ignored on most Android builds, harmless elsewhere.
  if (opts.sound) finalOpts.sound = absoluteUrl(opts.sound);
  return self.registration.showNotification(title || "آبشده قصر طلا", finalOpts);
}

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "SKIP_WAITING" || data.type === "DISMISS_APP_UPDATE") {
    if (data.type === "SKIP_WAITING") self.skipWaiting();
    event.waitUntil(closeUpdateNotices());
    return;
  }
  if (data.type === "SHOW_NOTIFICATION") {
    event.waitUntil(showAdminNotification(data.title, data.options));
  }
});

self.addEventListener("push", (event) => {
  let payload = {
    title: "آبشده قصر طلا",
    body: "اعلان جدید",
    tag: "admin-alert",
    type: "new_order",
    data: { url: ADMIN_PATH, type: "new_order" },
  };
  try {
    if (event.data) {
      const parsed = event.data.json();
      payload = { ...payload, ...parsed, data: { ...payload.data, ...(parsed.data || {}) } };
    }
  } catch {
    try {
      payload.body = event.data ? event.data.text() : payload.body;
    } catch {
      /* ignore */
    }
  }

  const kind = payload.type || payload.data?.type || "new_order";
  const soundPath = kind === "new_kyc" ? "/notify-kyc.wav" : "/notify-order.wav";

  event.waitUntil(
    (async () => {
      const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      // The open panel already shows its own alert. A Chrome card in the
      // corner is the second notification. Keep the card for a minimized
      // or closed window, where that panel is not on screen.
      const onScreen = adminPanelIsOnScreen(clients);
      if (!onScreen) {
        await showAdminNotification(payload.title || "آبشده قصر طلا", {
          body: payload.body || "اعلان جدید از پنل مدیریت",
          tag: payload.tag || `${kind}-audible-${Date.now()}`,
          icon: payload.icon || "/gt-icon-192.png",
          badge: payload.badge || "/gt-icon-192.png",
          image: payload.image || payload.icon || "/gt-icon-192.png",
          vibrate: payload.vibrate,
          data: { ...(payload.data || {}), type: kind, url: ADMIN_PATH },
          silent: false,
          sound: soundPath,
          requireInteraction: true,
          renotify: true,
        });
      }
      for (const client of clients) {
        try {
          client.postMessage({
            type: "ADMIN_PUSH_ALERT",
            kind,
            title: payload.title,
            body: payload.body,
            data: payload.data,
            panelOnScreen: onScreen,
          });
        } catch {
          /* ignore */
        }
      }
    })()
  );
});

function openFreshWindow(url) {
  const target = absoluteUrl(url || "/");
  return self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async (all) => {
    const wantedAdmin = target.includes("/admin");
    for (const client of all) {
      const href = client.url || "";
      const isAdmin = href.includes("/admin");
      if (wantedAdmin !== isAdmin) continue;
      if ("focus" in client) await client.focus();
      if ("navigate" in client) {
        try {
          await client.navigate(target);
          return;
        } catch {
          /* fall through */
        }
      }
    }
    if (self.clients.openWindow) await self.clients.openWindow(target);
  });
}

self.addEventListener("notificationclick", (event) => {
  const action = event.action;
  if (action === "dismiss") {
    event.notification.close();
    return;
  }
  event.notification.close();
  const data = event.notification.data || {};
  if (data.kind === "app_update" || action === "update") {
    const raw = data.url || "/";
    event.waitUntil((async () => {
      const dest = new URL(raw, self.location.origin);
      dest.searchParams.set("_upd", String(Date.now()));
      const wanted = dest.pathname.includes("admin") ? "admin" : "client";
      const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      for (const client of all) {
        if (clientAppKind(client) !== wanted) continue;
        try {
          client.postMessage({ type: "APPLY_APP_UPDATE", url: dest.href, app: wanted });
        } catch {
          /* ignore */
        }
      }
      await openFreshWindow(dest.href);
    })());
    return;
  }
  const url = data.url || ADMIN_PATH;
  event.waitUntil(openAdminPanel(url));
});

self.addEventListener("notificationclose", () => {});
