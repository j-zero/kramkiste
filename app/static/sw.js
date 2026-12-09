// Minimal service worker: makes the app installable. Nothing is cached, the inventory
// lives on the server and every page needs a fresh answer.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
