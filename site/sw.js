// Always tries the network first. The saved copy is only for when there is no connection.
const C='mytube-2';
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(['./','manifest.webmanifest','icon-180.png'])).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.delete('mytube-1').then(()=>clients.claim())));
async function prune(c,res){ // drop saved days that are no longer in the feed
  const {days}=await res.json();
  for(const k of await c.keys()){const m=k.url.match(/\/data\/feed\/(.+)\.json$/);if(m&&!days.includes(m[1]))await c.delete(k)}
}
self.addEventListener('fetch',e=>{
  const r=e.request; if(r.method!=='GET'||!r.url.startsWith(self.registration.scope))return;
  e.respondWith((async()=>{
    const c=await caches.open(C);
    try{
      const res=await fetch(r);
      if(res.ok){const a=res.clone(),b=res.clone();e.waitUntil(c.put(r,a).then(()=>r.url.endsWith('/data/feed.json')&&prune(c,b)).catch(()=>{}))}
      return res;
    }catch(x){const old=await c.match(r,{ignoreSearch:true});if(old)return old;throw x}
  })());
});
