// Minimal service worker: makes the app installable; network-only (the app needs the live server).
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => { e.respondWith(fetch(e.request)); });
// Clicking a "chat finished" notification focuses the app and opens that chat.
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const cid = e.notification.data && e.notification.data.cid;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((cs) => {
    const url = "/simple/" + (cid ? "#" + cid : "");
    for (const c of cs) { if (c.url.includes("/simple/")) { if (cid) c.navigate(url).catch(() => {}); return c.focus(); } }
    return self.clients.openWindow(url);
  }));
});
