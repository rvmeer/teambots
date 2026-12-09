// TeamBots service worker: makes the app installable (Android/iOS home screen) and shows
// a friendly page when there is no network. It caches nothing else: chats are live data
// and the static files already revalidate on every load.
const OFFLINE = '<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8">'
  + '<meta name="viewport" content="width=device-width, initial-scale=1">'
  + '<title>TeamBots</title><style>body{margin:0;height:100vh;display:grid;place-items:center;'
  + 'background:#0c0c0d;color:#eee;font:15px/1.5 system-ui,sans-serif;text-align:center}'
  + 'button{margin-top:12px;padding:8px 16px;border-radius:999px;border:1px solid #444;background:none;color:inherit;font:inherit}</style>'
  + '</head><body><div><p>Geen verbinding met TeamBots.</p>'
  + '<button onclick="location.reload()">Opnieuw proberen</button></div></body></html>';

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;  // API, events and assets go straight to the network
  event.respondWith(fetch(event.request).catch(() =>
    new Response(OFFLINE, { headers: { 'Content-Type': 'text/html; charset=utf-8' } })));
});
