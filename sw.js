// Service worker : l'appli s'ouvre même hors connexion (les prévisions, elles, viennent du réseau).
const VERSION = 'pluie-v11';
const FICHIERS = [
  './',
  'index.html',
  'css/style.css?v=11',
  'js/app.js?v=11',
  'js/meteo.js',
  'js/radar.js',
  'js/config.js',
  'js/nowcast.js',
  'js/semaine.js',
  'manifest.webmanifest',
  'icons/icon.svg',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'vendor/leaflet/leaflet.js',
  'vendor/leaflet/leaflet.css',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(FICHIERS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((cles) => Promise.all(cles.filter((c) => c !== VERSION).map((c) => caches.delete(c))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return; // API et tuiles : réseau direct
  // réseau d'abord (pour avoir les mises à jour), cache en secours
  e.respondWith(
    fetch(e.request, { cache: 'no-cache' }) // revalide auprès du serveur (GitHub Pages met 10 min en cache)
      .then((rep) => {
        const copie = rep.clone();
        caches.open(VERSION).then((c) => c.put(e.request, copie));
        return rep;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  e.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((fenetres) => {
      for (const f of fenetres) if ('focus' in f) return f.focus();
      return self.clients.openWindow('./');
    })
  );
});
