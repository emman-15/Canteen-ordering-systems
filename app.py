import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import smtplib
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage
from functools import wraps

import jinja2
from dotenv import load_dotenv
from flask import (
    Flask, Response, abort, flash, jsonify, redirect, render_template,
    has_request_context, request, send_from_directory, session, url_for,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from dish_photos import CMDI_LOGO_B64, DISH_PHOTOS
except ImportError:
    CMDI_LOGO_B64 = ''
    DISH_PHOTOS = {}

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Support both flat repo (templates at root) and subfolder structure
app = Flask(
    __name__,
    template_folder='templates' if os.path.isdir(os.path.join(BASE_DIR, 'templates')) else '.',
    static_folder='static' if os.path.isdir(os.path.join(BASE_DIR, 'static')) else '.'
)

# Search templates in both /templates subfolder AND root directory
_loaders = []
_tmpl_path = os.path.join(BASE_DIR, 'templates')
if os.path.isdir(_tmpl_path):
    _loaders.append(jinja2.FileSystemLoader(_tmpl_path))
_loaders.append(jinja2.FileSystemLoader(BASE_DIR))
app.jinja_loader = jinja2.ChoiceLoader(_loaders)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'canteen-super-secret-key-2026')
app.config['MAX_CONTENT_LENGTH'] = 4 * 1024 * 1024

# ---------------------------------------------------------------------------
# DATABASE CONFIGURATION
# ---------------------------------------------------------------------------
raw_db_url = os.environ.get('DATABASE_URL', '').strip()

if raw_db_url:
    if raw_db_url.startswith('postgres://'):
        raw_db_url = raw_db_url.replace('postgres://', 'postgresql://', 1)
    if raw_db_url.startswith('postgresql://') and 'sslmode=' not in raw_db_url:
        sep = '&' if '?' in raw_db_url else '?'
        raw_db_url = f"{raw_db_url}{sep}sslmode=require"
    app.config['SQLALCHEMY_DATABASE_URI'] = raw_db_url
    app.config['DB_TYPE'] = 'Neon PostgreSQL'
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{os.path.join(BASE_DIR, 'canteen.db')}"
    app.config['DB_TYPE'] = 'Local SQLite'

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 300}

db = SQLAlchemy(app)


def _ctx_canteen_id():
    # Default canteen for new rows: the canteen the customer selected / the admin is assigned to.
    try:
        if has_request_context():
            return session.get('canteen_id')
    except Exception:
        pass
    return None


# Serve style.css from root or static/ folder
@app.route('/style.css')
@app.route('/static/style.css')
def serve_css():
    if os.path.exists(os.path.join(BASE_DIR, 'static', 'style.css')):
        return send_from_directory(os.path.join(BASE_DIR, 'static'), 'style.css')
    return send_from_directory(BASE_DIR, 'style.css')


@app.route('/cmdi_logo.png')
@app.route('/static/cmdi_logo.png')
def serve_logo():
    static_logo = os.path.join(BASE_DIR, 'static', 'cmdi_logo.png')
    root_logo = os.path.join(BASE_DIR, 'cmdi_logo.png')
    if os.path.exists(static_logo):
        return send_from_directory(os.path.join(BASE_DIR, 'static'), 'cmdi_logo.png')
    if os.path.exists(root_logo):
        return send_from_directory(BASE_DIR, 'cmdi_logo.png')
    if CMDI_LOGO_B64:
        return Response(
            base64.b64decode(CMDI_LOGO_B64),
            mimetype='image/png',
            headers={'Cache-Control': 'public, max-age=604800'},
        )
    abort(404)


@app.route('/dish-photo/<slug>.jpg')
def serve_dish_photo(slug):
    b64 = DISH_PHOTOS.get(slug)
    if not b64:
        abort(404)
    return Response(
        base64.b64decode(b64),
        mimetype='image/jpeg',
        headers={'Cache-Control': 'public, max-age=604800'},
    )


# ---------------------------------------------------------------------------
# OFFLINE / WEAK-SIGNAL SUPPORT (service worker, helper script, manifest)
# ---------------------------------------------------------------------------

SW_JS = r'''/* CMDI Canteen Portal - service worker (offline / weak-signal support) */
const VERSION = 'v1';
const PAGES = 'cmdi-pages-' + VERSION;
const ASSETS = 'cmdi-assets-' + VERSION;
const PAGE_PATHS = ['/menu', '/orders', '/wallet', '/cook-to-order'];
const NETWORK_TIMEOUT = 5000;   // weak signal: after 5s show the saved copy instead of waiting forever
const MAX_PAGES = 30;
const PRECACHE = [
  '/offline', '/offline.js', '/static/style.css', '/static/cmdi_logo.png'
];
const PRECACHE_CROSS_ORIGIN = [
  'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css',
  'https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js',
  'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap'
];

self.addEventListener('install', function (event) {
  event.waitUntil((async function () {
    const cache = await caches.open(ASSETS);
    await Promise.allSettled(PRECACHE.map(function (u) { return cache.add(u); }));
    await Promise.allSettled(PRECACHE_CROSS_ORIGIN.map(async function (u) {
      const res = await fetch(new Request(u, { mode: 'no-cors' }));
      await cache.put(u, res);
    }));
    self.skipWaiting();
  })());
});

self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    const keep = [PAGES, ASSETS];
    const names = await caches.keys();
    await Promise.all(names.filter(function (n) { return keep.indexOf(n) === -1; }).map(function (n) { return caches.delete(n); }));
    await self.clients.claim();
  })());
});

function offlinePage() {
  return caches.match('/offline').then(function (r) {
    return r || new Response('You are offline.', { status: 503, headers: { 'Content-Type': 'text/plain' } });
  });
}

function postFailedResponse() {
  const html = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>Connection problem</title><body style="font-family:system-ui,sans-serif;background:#F5F7FA;margin:0;padding:24px">' +
    '<div style="max-width:460px;margin:8vh auto;background:#fff;border-radius:16px;padding:28px;box-shadow:0 4px 16px rgba(0,0,0,.08);text-align:center;border-top:6px solid #E87722">' +
    '<h2 style="color:#003087;margin-top:0">Connection problem</h2>' +
    '<p>Your signal dropped while sending. <strong>Your action may or may not have gone through.</strong></p>' +
    '<p>Please check <a href="/orders">My Orders</a> or <a href="/wallet">Wallet</a> before trying again, so you do not order or pay twice.</p>' +
    '<p><a href="javascript:history.back()" style="display:inline-block;background:#003087;color:#fff;text-decoration:none;padding:10px 22px;border-radius:10px;font-weight:600">Go Back</a></p>' +
    '</div></body>';
  return new Response(html, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

async function cachePage(key, res) {
  const body = await res.blob();
  const headers = new Headers(res.headers);
  headers.set('x-sw-cached-at', String(Date.now()));
  const cache = await caches.open(PAGES);
  await cache.put(key, new Response(body, { status: 200, statusText: 'OK', headers: headers }));
  const keys = await cache.keys();
  if (keys.length > MAX_PAGES) {
    await Promise.all(keys.slice(0, keys.length - MAX_PAGES).map(function (k) { return cache.delete(k); }));
  }
}

async function markCached(res) {
  const at = Number(res.headers.get('x-sw-cached-at')) || Date.now();
  const text = await res.text();
  const tag = '<script>window.__SW_CACHED_AT=' + at + ';</script>';
  const html = text.indexOf('</head>') !== -1 ? text.replace('</head>', tag + '</head>') : tag + text;
  const headers = new Headers(res.headers);
  headers.set('content-type', 'text/html; charset=utf-8');
  headers.delete('content-length');
  return new Response(html, { status: 200, headers: headers });
}

function networkFirstPage(event) {
  const req = event.request;
  const key = req.url;
  const net = fetch(req).then(function (res) {
    if (res && res.ok && res.status === 200 && !res.redirected) {
      event.waitUntil(cachePage(key, res.clone()));
    }
    return res;
  });
  net.catch(function () {});
  const timer = new Promise(function (resolve) { setTimeout(function () { resolve('timeout'); }, NETWORK_TIMEOUT); });
  return Promise.race([net.catch(function () { return null; }), timer]).then(async function (first) {
    if (first && first !== 'timeout') return first;
    const cache = await caches.open(PAGES);
    const cached = await cache.match(key);
    if (cached) return markCached(cached);
    if (first === 'timeout') {
      try { return await net; } catch (e) { /* fall through */ }
    }
    return offlinePage();
  });
}

function staleWhileRevalidate(event) {
  const req = event.request;
  return caches.open(ASSETS).then(async function (cache) {
    const cached = await cache.match(req);
    const net = fetch(req).then(function (res) {
      if (res && (res.ok || res.type === 'opaque')) cache.put(req, res.clone());
      return res;
    }).catch(function () { return null; });
    if (cached) { event.waitUntil(net); return cached; }
    const res = await net;
    return res || Response.error();
  });
}

self.addEventListener('fetch', function (event) {
  const req = event.request;
  const url = new URL(req.url);
  const sameOrigin = url.origin === self.location.origin;
  const isNav = req.mode === 'navigate';

  // A form POST whose connection drops: show a clear message instead of a browser error page
  if (req.method === 'POST' && isNav && sameOrigin) {
    event.respondWith(fetch(req).catch(postFailedResponse));
    return;
  }
  if (req.method !== 'GET') return;

  if (sameOrigin) {
    const path = url.pathname;
    if (path === '/logout') { event.waitUntil(caches.delete(PAGES)); return; }   // never keep a signed-out user's pages
    if (path === '/ping' || path === '/sw.js' || path.indexOf('/api/') === 0 ||
        path.indexOf('/xendit') === 0 || path.indexOf('/admin') === 0) {
      if (isNav) event.respondWith(fetch(req).catch(offlinePage));
      return;
    }
    const wantsHtml = isNav || (req.headers.get('accept') || '').indexOf('text/html') !== -1;
    if (wantsHtml) {
      if (PAGE_PATHS.indexOf(path) !== -1) { event.respondWith(networkFirstPage(event)); }
      else if (isNav) { event.respondWith(fetch(req).catch(offlinePage)); }
      return;
    }
  }
  if (['style', 'script', 'image', 'font'].indexOf(req.destination) !== -1) {
    event.respondWith(staleWhileRevalidate(event));
  }
});
'''

OFFLINE_JS = r'''/* CMDI Canteen Portal - offline / weak-signal helper */
(function () {
  if (window.__cmdiOfflineInit) return;
  window.__cmdiOfflineInit = true;

  var QKEY = 'cmdi_offline_queue_v1';
  var status = navigator.onLine ? 'online' : 'offline';
  var flushing = false;

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function () {});
    });
  }

  /* ---------- tiny UI: status bar + toast ---------- */
  function el(tag, css, text) {
    var e = document.createElement(tag);
    if (css) e.style.cssText = css;
    if (text) e.textContent = text;
    return e;
  }
  var bar = el('div', 'position:fixed;left:0;right:0;bottom:0;z-index:2000;display:none;padding:8px 14px calc(8px + env(safe-area-inset-bottom,0px));font:600 0.85rem system-ui,sans-serif;color:#fff;text-align:center;box-shadow:0 -2px 10px rgba(0,0,0,.2)');
  var toastBox = el('div', 'position:fixed;left:50%;transform:translateX(-50%);bottom:64px;z-index:2001;display:none;max-width:92vw;padding:10px 16px;border-radius:12px;background:#003087;color:#fff;font:600 0.88rem system-ui,sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.3);text-align:center');
  function mount() { document.body.appendChild(bar); document.body.appendChild(toastBox); render(); }
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);

  var toastTimer = null;
  function toast(msg, linkHref, linkLabel) {
    toastBox.textContent = msg;
    if (linkHref) {
      var a = el('a', 'color:#FFD9B3;margin-left:10px;text-decoration:underline', linkLabel || 'Open');
      a.href = linkHref;
      toastBox.appendChild(a);
    }
    toastBox.style.display = 'block';
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastBox.style.display = 'none'; }, 6000);
  }

  function loadQ() { try { return JSON.parse(localStorage.getItem(QKEY) || '[]'); } catch (e) { return []; } }
  function saveQ(q) { try { localStorage.setItem(QKEY, JSON.stringify(q)); } catch (e) {} }

  function render() {
    if (!bar.parentNode) return;
    var q = loadQ().length;
    var parts = [];
    var bg = '';
    if (status === 'offline') {
      bg = '#B42318';
      parts.push('No signal. Browsing saved pages. Orders and payments need a connection.');
    } else if (status === 'weak') {
      bg = '#B54708';
      parts.push('Weak signal. Pages may load slowly. Please tap buttons only once.');
    }
    if (q) { bg = bg || '#003087'; parts.push(q + ' item(s) waiting to be added to your cart.'); }
    if (window.__SW_CACHED_AT) {
      bg = bg || '#475467';
      var t = new Date(window.__SW_CACHED_AT);
      parts.push('Showing a saved copy from ' + t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) + '.');
    }
    if (!parts.length) { bar.style.display = 'none'; document.body.style.paddingBottom = ''; return; }
    bar.style.background = bg;
    bar.textContent = parts.join(' ');
    if (window.__SW_CACHED_AT && status !== 'offline') {
      var r = el('a', 'color:#fff;margin-left:10px;text-decoration:underline;cursor:pointer', 'Refresh');
      r.addEventListener('click', function () { location.reload(); });
      bar.appendChild(r);
    }
    bar.style.display = 'block';
    document.body.style.paddingBottom = bar.offsetHeight + 'px';   // keep page content clear of the bar
  }

  /* ---------- connection check (navigator.onLine lies on weak signal) ---------- */
  function ping() {
    var t0 = performance.now();
    var ctl = ('AbortController' in window) ? new AbortController() : null;
    var to = setTimeout(function () { if (ctl) ctl.abort(); }, 4000);
    return fetch('/ping?_=' + Date.now(), { cache: 'no-store', credentials: 'same-origin', signal: ctl ? ctl.signal : undefined })
      .then(function (r) {
        clearTimeout(to);
        if (!(r.ok || r.status === 204)) return 'offline';
        return (performance.now() - t0) > 2500 ? 'weak' : 'online';
      })
      .catch(function () { clearTimeout(to); return 'offline'; });
  }
  function check() {
    return ping().then(function (s) {
      var was = status;
      status = s;
      render();
      if (s !== 'offline' && was === 'offline') { flushQueue(); }
      if (s !== 'offline' && loadQ().length) flushQueue();
    });
  }
  window.addEventListener('online', check);
  window.addEventListener('offline', function () { status = 'offline'; render(); });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) check(); });
  setInterval(function () { if (!document.hidden) check(); }, 15000);
  check();

  /* ---------- queue "Add to Cart" taps made without signal ---------- */
  function flushQueue() {
    if (flushing) return;
    var q = loadQ();
    if (!q.length) return;
    flushing = true;
    var done = 0, signedOut = false;
    (function next() {
      var item = loadQ()[0];
      if (!item) return finish();
      fetch(item.path, {
        method: 'POST', credentials: 'same-origin', redirect: 'follow',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: item.body
      }).then(function (r) {
        if (r.redirected && /\/login/.test(r.url)) { signedOut = true; saveQ([]); return finish(); }
        var rest = loadQ(); rest.shift(); saveQ(rest); done++; next();
      }).catch(function () { finish(); });
    })();
    function finish() {
      flushing = false;
      render();
      if (signedOut) toast('Please sign in again. Your saved items could not be added.', '/login', 'Sign In');
      else if (done) toast(done + ' saved item(s) added to your cart.', '/cart', 'View Cart');
    }
  }

  /* ---------- forms: block double taps, handle no-signal submits ---------- */
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!(f instanceof HTMLFormElement) || e.defaultPrevented) return;
    if ((f.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
    var action = (e.submitter && e.submitter.getAttribute('formaction')) || f.getAttribute('action') || location.href;
    var url;
    try { url = new URL(action, location.href); } catch (err) { return; }
    if (url.origin !== location.origin) return;

    if (status === 'offline') {
      e.preventDefault();
      var m = url.pathname.match(/^\/cart\/add\/(\d+)$/);
      if (m) {
        var card = f.closest('.card');
        var titleEl = card && card.querySelector('.card-title');
        var q = loadQ();
        q.push({ path: url.pathname, body: new URLSearchParams(new FormData(f)).toString(), name: titleEl ? titleEl.textContent.trim() : '', ts: Date.now() });
        saveQ(q);
        render();
        toast('No signal. Saved' + (titleEl ? ' "' + titleEl.textContent.trim() + '"' : '') + '. It will be added to your cart when your signal returns.');
      } else {
        toast('No signal. This needs a connection, so it was not sent. Please try again when your signal returns.');
      }
      return;
    }

    if (f.dataset.submitting === '1') { e.preventDefault(); return; }
    f.dataset.submitting = '1';
    var btns = f.querySelectorAll('button[type=submit], button:not([type]), input[type=submit]');
    setTimeout(function () { btns.forEach(function (b) { b.disabled = true; }); }, 0);
    setTimeout(function () { f.dataset.submitting = '0'; btns.forEach(function (b) { b.disabled = false; }); }, 15000);
  });
  window.addEventListener('pageshow', function (ev) {
    if (!ev.persisted) return;
    document.querySelectorAll('form[data-submitting="1"]').forEach(function (f) {
      f.dataset.submitting = '0';
      f.querySelectorAll('button, input[type=submit]').forEach(function (b) { b.disabled = false; });
    });
  });

  /* ---------- warm the cache so these pages open without signal ---------- */
  window.addEventListener('load', function () {
    if (status === 'offline' || window.__SW_CACHED_AT) return;
    if (!(navigator.serviceWorker && navigator.serviceWorker.controller)) return;   // not controlled yet: try on the next page
    if (!document.querySelector('a[href*="/logout"]') || document.querySelector('a[href*="/admin"]')) return;
    var last = 0;
    try { last = Number(sessionStorage.getItem('cmdi_warm') || 0); } catch (e) {}
    if (Date.now() - last < 600000) return;
    setTimeout(function () {
      var jobs = ['/menu', '/orders', '/wallet', '/cook-to-order'].filter(function (p) { return p !== location.pathname; })
        .map(function (p) {
          return fetch(p, { credentials: 'same-origin', headers: { 'Accept': 'text/html' } }).then(function (r) { return r.ok; });
        });
      // only remember that we warmed the cache once every page really arrived
      Promise.all(jobs).then(function (oks) {
        if (oks.every(Boolean)) { try { sessionStorage.setItem('cmdi_warm', String(Date.now())); } catch (e) {} }
      }).catch(function () {});
    }, 1500);
  });
})();
'''

OFFLINE_HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>No Signal - CMDI Canteen Portal</title>
<style>
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#F5F7FA;margin:0;padding:24px;color:#2D3748}
.card{max-width:460px;margin:10vh auto;background:#fff;border-radius:16px;padding:32px 28px;box-shadow:0 4px 16px rgba(0,0,0,.08);text-align:center;border-top:6px solid #E87722}
img{width:76px;height:76px;object-fit:contain;border-radius:50%;border:1px solid #e2e8f0;padding:4px;background:#fff}
h1{color:#003087;font-size:1.5rem;margin:14px 0 6px}
p{color:#64748b;line-height:1.5}
a,button{display:inline-block;margin:6px 4px 0;padding:10px 22px;border-radius:10px;font-weight:600;font-size:1rem;text-decoration:none;cursor:pointer;border:0}
.primary{background:#E87722;color:#fff}.secondary{background:#E3F2FD;color:#003087}
</style></head><body>
<div class="card">
  <img src="/static/cmdi_logo.png" alt="CMDI">
  <h1>No signal right now</h1>
  <p>This page is not saved on your phone yet. Move to a spot with better signal and try again.<br>
  Pages you opened earlier (like the menu) may still open offline.</p>
  <button class="primary" onclick="location.reload()">Try Again</button>
  <a class="secondary" href="/menu">Open Saved Menu</a>
</div>
<script>window.addEventListener('online',function(){location.reload()});</script>
</body></html>
'''

WEB_MANIFEST = {
    "name": "CMDI Canteen Portal",
    "short_name": "CMDI Canteen",
    "description": "Order ahead from the CMDI canteens. Works with weak signal.",
    "start_url": "/menu",
    "scope": "/",
    "display": "standalone",
    "background_color": "#F5F7FA",
    "theme_color": "#003087",
    "icons": [
        {
            "src": "/static/cmdi_logo.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any"
        },
        {
            "src": "/static/cmdi_logo.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any"
        }
    ]
}


@app.route('/sw.js')
def service_worker():
    return Response(SW_JS, mimetype='application/javascript',
                    headers={'Cache-Control': 'no-cache', 'Service-Worker-Allowed': '/'})


@app.route('/offline.js')
def offline_js():
    return Response(OFFLINE_JS, mimetype='application/javascript', headers={'Cache-Control': 'no-cache'})


@app.route('/manifest.webmanifest')
def web_manifest():
    return Response(json.dumps(WEB_MANIFEST), mimetype='application/manifest+json',
                    headers={'Cache-Control': 'public, max-age=3600'})


@app.route('/offline')
def offline_page():
    return Response(OFFLINE_HTML, mimetype='text/html', headers={'Cache-Control': 'no-cache'})


@app.route('/ping')
def ping():
    return Response(status=204, headers={'Cache-Control': 'no-store'})


# ---------------------------------------------------------------------------
# MODELS
# ---------------------------------------------------------------------------

class Canteen(db.Model):
    __tablename__ = 'canteen'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    is_online = db.Column(db.Boolean, nullable=False, default=True)


class User(db.Model):
    __tablename__ = 'user'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='user')
    wallet_balance = db.Column(db.Float, nullable=False, default=0.0)
    school_id = db.Column(db.String(60), nullable=True, default='')
    phone = db.Column(db.String(50), nullable=True, default='')
    profile_image = db.Column(db.Text, nullable=True, default='')
    canteen_id = db.Column(db.Integer, db.ForeignKey('canteen.id'), nullable=True)
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())
    orders = db.relationship('Order', backref='user', lazy=True, cascade='all, delete-orphan')
    wallet_transactions = db.relationship('WalletTransaction', backref='user', lazy=True, cascade='all, delete-orphan')
    notifications = db.relationship('Notification', backref='user', lazy=True, cascade='all, delete-orphan')
    cook_to_order_requests = db.relationship('CookToOrderRequest', backref='user', lazy=True, cascade='all, delete-orphan')


class Notification(db.Model):
    __tablename__ = 'notification'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    message = db.Column(db.Text, nullable=False)
    link = db.Column(db.String(255), default='')
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())


class WalletTransaction(db.Model):
    __tablename__ = 'wallet_transaction'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    provider = db.Column(db.String(50), nullable=False, default='GCash')
    reference_number = db.Column(db.String(100), unique=True, nullable=False)
    xendit_invoice_id = db.Column(db.String(100), nullable=True, default='', index=True)
    status = db.Column(db.String(20), nullable=False, default='pending')
    canteen_id = db.Column(db.Integer, db.ForeignKey('canteen.id'), nullable=True, index=True, default=_ctx_canteen_id)
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())


class MenuItem(db.Model):
    __tablename__ = 'menu_item'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default='')
    price = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(50), default='General')
    available = db.Column(db.Boolean, default=True)
    stock = db.Column(db.Integer, nullable=False, default=20)
    prep_status = db.Column(db.String(20), nullable=False, default='ready')
    image_url = db.Column(db.Text, default='')
    prep_time = db.Column(db.String(30), default='15 mins')
    canteen_id = db.Column(db.Integer, db.ForeignKey('canteen.id'), nullable=True, index=True, default=_ctx_canteen_id)


class PaymentSetting(db.Model):
    __tablename__ = 'payment_setting'
    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(30), unique=True, nullable=False)
    account_name = db.Column(db.String(120), default='CMDI Canteen')
    account_number = db.Column(db.String(60), default='')
    qr_image = db.Column(db.Text, default='')
    updated_at = db.Column(db.String(50), default=lambda: datetime.utcnow().isoformat())


class Order(db.Model):
    __tablename__ = 'order'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    order_type = db.Column(db.String(30), default='pickup')
    total = db.Column(db.Float, nullable=False, default=0.0)
    payment_method = db.Column(db.String(30), default='wallet')
    payment_status = db.Column(db.String(30), default='paid')
    payment_reference = db.Column(db.String(100), default='')
    xendit_invoice_id = db.Column(db.String(100), nullable=True, default='', index=True)
    status = db.Column(db.String(30), default='pending')
    pickup_time = db.Column(db.String(60), default='ASAP')
    delivery_location = db.Column(db.String(255), default='')
    special_instructions = db.Column(db.Text, default='')
    cook_to_order = db.Column(db.Boolean, nullable=False, default=False)
    canteen_id = db.Column(db.Integer, db.ForeignKey('canteen.id'), nullable=True, index=True, default=_ctx_canteen_id)
    proof_of_delivery = db.Column(db.Text, nullable=True, default='')
    proof_note = db.Column(db.String(255), nullable=True, default='')
    delivered_at = db.Column(db.String(50), nullable=True, default='')
    created_at = db.Column(db.String(50), default=lambda: datetime.utcnow().isoformat())
    items = db.relationship('OrderItem', backref='order', lazy=True, cascade='all, delete-orphan')


class CookToOrderRequest(db.Model):
    __tablename__ = 'cook_to_order_request'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True)
    dish_name = db.Column(db.String(150), nullable=False)
    servings = db.Column(db.Integer, nullable=False, default=1)
    cooking_style = db.Column(db.Text, nullable=False, default='')
    order_type = db.Column(db.String(30), nullable=False, default='pickup')
    delivery_location = db.Column(db.String(255), nullable=True, default='')
    preferred_time = db.Column(db.String(60), nullable=False, default='ASAP')
    quoted_price = db.Column(db.Float, nullable=True, default=0.0)
    payment_method = db.Column(db.String(30), nullable=False, default='wallet')
    payment_status = db.Column(db.String(30), nullable=False, default='unpaid')
    payment_reference = db.Column(db.String(100), nullable=True, default='')
    xendit_invoice_id = db.Column(db.String(100), nullable=True, default='', index=True)
    status = db.Column(db.String(30), nullable=False, default='requested')
    admin_note = db.Column(db.String(255), nullable=True, default='')
    canteen_id = db.Column(db.Integer, db.ForeignKey('canteen.id'), nullable=True, index=True, default=_ctx_canteen_id)
    proof_of_delivery = db.Column(db.Text, nullable=True, default='')
    proof_note = db.Column(db.String(255), nullable=True, default='')
    delivered_at = db.Column(db.String(50), nullable=True, default='')
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())


class OrderItem(db.Model):
    __tablename__ = 'order_item'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_item.id', ondelete='SET NULL'), nullable=True)
    item_name = db.Column(db.String(120), nullable=False)
    price = db.Column(db.Float, nullable=False)
    qty = db.Column(db.Integer, nullable=False, default=1)


class PasswordResetCode(db.Model):
    __tablename__ = 'password_reset_code'
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    code_hash = db.Column(db.String(256), nullable=False)
    expires_at = db.Column(db.String(50), nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    used = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.String(50), nullable=False, default=lambda: datetime.utcnow().isoformat())


# ---------------------------------------------------------------------------
# DB INIT & SEED
# ---------------------------------------------------------------------------

def init_db():
    db.create_all()

    inspector = db.inspect(db.engine)
    tables = inspector.get_table_names()
    for _tbl, _qtbl in (('user', '"user"'), ('menu_item', 'menu_item'), ('order', '"order"'),
                        ('cook_to_order_request', 'cook_to_order_request'),
                        ('wallet_transaction', 'wallet_transaction')):
        if _tbl in tables and 'canteen_id' not in [c['name'] for c in inspector.get_columns(_tbl)]:
            db.session.execute(db.text(f'ALTER TABLE {_qtbl} ADD COLUMN canteen_id INTEGER'))
            db.session.commit()
    if 'canteen' in tables and 'is_online' not in [c['name'] for c in inspector.get_columns('canteen')]:
        db.session.execute(db.text('ALTER TABLE canteen ADD COLUMN is_online BOOLEAN NOT NULL DEFAULT TRUE'))
        db.session.commit()
    if 'user' in tables:
        user_cols = [c['name'] for c in inspector.get_columns('user')]
        if 'school_id' not in user_cols:
            db.session.execute(db.text(
                'ALTER TABLE "user" ADD COLUMN school_id VARCHAR(60) DEFAULT \'\''
            ))
            db.session.commit()
        if 'profile_image' not in user_cols:
            db.session.execute(db.text(
                'ALTER TABLE "user" ADD COLUMN profile_image TEXT DEFAULT \'\''
            ))
            db.session.commit()
    if 'wallet_transaction' in tables:
        cols = [c['name'] for c in inspector.get_columns('wallet_transaction')]
        if 'status' not in cols:
            db.session.execute(db.text(
                "ALTER TABLE wallet_transaction ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'approved'"
            ))
            db.session.commit()
        if 'xendit_invoice_id' not in cols:
            db.session.execute(db.text(
                "ALTER TABLE wallet_transaction ADD COLUMN xendit_invoice_id VARCHAR(100) DEFAULT ''"
            ))
            db.session.commit()
    if 'order' in tables:
        order_cols = [c['name'] for c in inspector.get_columns('order')]
        if 'delivery_location' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN delivery_location VARCHAR(255) DEFAULT \'\''
            ))
            db.session.commit()
        if 'payment_reference' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN payment_reference VARCHAR(100) DEFAULT \'\''
            ))
            db.session.commit()
        if 'xendit_invoice_id' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN xendit_invoice_id VARCHAR(100) DEFAULT \'\''
            ))
            db.session.commit()
        if 'proof_of_delivery' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN proof_of_delivery TEXT DEFAULT \'\''
            ))
            db.session.commit()
        if 'proof_note' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN proof_note VARCHAR(255) DEFAULT \'\''
            ))
            db.session.commit()
        if 'delivered_at' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN delivered_at VARCHAR(50) DEFAULT \'\''
            ))
            db.session.commit()
        if 'cook_to_order' not in order_cols:
            db.session.execute(db.text(
                'ALTER TABLE "order" ADD COLUMN cook_to_order BOOLEAN NOT NULL DEFAULT FALSE'
            ))
            db.session.commit()
    if 'menu_item' in tables:
        menu_cols = [c['name'] for c in inspector.get_columns('menu_item')]
        if 'stock' not in menu_cols:
            db.session.execute(db.text(
                'ALTER TABLE menu_item ADD COLUMN stock INTEGER NOT NULL DEFAULT 20'
            ))
            db.session.commit()
        if 'prep_status' not in menu_cols:
            db.session.execute(db.text(
                "ALTER TABLE menu_item ADD COLUMN prep_status VARCHAR(20) NOT NULL DEFAULT 'ready'"
            ))
            db.session.commit()
        if db.engine.dialect.name == 'postgresql':
            for tbl_name, col_names in (
                ('menu_item', ('image_url', 'description')),
                ('payment_setting', ('qr_image',)),
                ('user', ('profile_image',)),
                ('order', ('special_instructions', 'proof_of_delivery')),
                ('cook_to_order_request', ('cooking_style', 'proof_of_delivery')),
            ):
                if tbl_name in tables:
                    for col in inspector.get_columns(tbl_name):
                        col_type = str(col['type']).upper()
                        if col['name'] in col_names and 'TEXT' not in col_type:
                            quoted_tbl = f'"{tbl_name}"' if tbl_name in ('user', 'order') else tbl_name
                            db.session.execute(db.text(
                                f'ALTER TABLE {quoted_tbl} ALTER COLUMN {col["name"]} TYPE TEXT'
                            ))
                            db.session.commit()

    PaymentSetting.query.filter(
        PaymentSetting.provider.notin_(['gcash', 'maya'])
    ).delete(synchronize_session=False)
    for prov in ('gcash', 'maya'):
        if not PaymentSetting.query.filter_by(provider=prov).first():
            db.session.add(PaymentSetting(
                provider=prov,
                account_name='CMDI Canteen',
                account_number='',
                qr_image='',
                updated_at=datetime.utcnow().isoformat(),
            ))

    admin_u = User.query.filter_by(email='admin@canteen.com').first()
    if not admin_u:
        db.session.add(User(
            name='Canteen Admin', email='admin@canteen.com',
            password_hash=generate_password_hash('admin123'),
            role='admin', wallet_balance=0.0, school_id='ADMIN-001', phone='0917-111-2222',
            created_at=datetime.utcnow().isoformat()
        ))
    elif not admin_u.school_id:
        admin_u.school_id = 'ADMIN-001'

    # --- Multi-canteen setup: Canteen 1 and Canteen 2 ---
    db.session.flush()
    if Canteen.query.count() == 0:
        db.session.add(Canteen(name='Canteen 1'))
        db.session.add(Canteen(name='Canteen 2'))
        db.session.flush()
    canteen_rows = Canteen.query.order_by(Canteen.id).all()
    first_cid = canteen_rows[0].id
    second_cid = canteen_rows[1].id if len(canteen_rows) > 1 else first_cid
    for _model in (MenuItem, Order, CookToOrderRequest, WalletTransaction):
        _model.query.filter(_model.canteen_id.is_(None)).update({'canteen_id': first_cid}, synchronize_session=False)
    User.query.filter(User.role == 'admin', User.canteen_id.is_(None)).update(
        {'canteen_id': first_cid}, synchronize_session=False)
    if not User.query.filter_by(email='admin2@canteen.com').first():
        db.session.add(User(
            name='Canteen 2 Admin', email='admin2@canteen.com',
            password_hash=generate_password_hash(os.environ.get('ADMIN2_PASSWORD', 'admin123')),
            role='admin', wallet_balance=0.0, school_id='ADMIN-002', phone='',
            canteen_id=second_cid, created_at=datetime.utcnow().isoformat()
        ))
    db.session.flush()

    legacy_placeholder = User.query.filter_by(email='student@canteen.com', name='Demo Student').first()
    if legacy_placeholder:
        if not legacy_placeholder.orders and not legacy_placeholder.wallet_transactions:
            db.session.delete(legacy_placeholder)
        else:
            legacy_placeholder.name = 'CMDI Student'

    for u in User.query.all():
        if not (u.school_id or '').strip():
            u.school_id = 'ADMIN-001' if u.role == 'admin' else f'CMDI-{u.id:04d}'

    default_dishes = [
        ('Chicken Adobo Rice Bowl', 'Savory tender chicken braised in garlic, soy sauce, vinegar, with hot steamed rice.', 65.0, 'Meals', '/dish-photo/adobo.jpg', '15 mins', 'ready'),
        ('Sizzling Pork Sisig with Rice', 'Crispy, seasoned minced pork with onions, calamansi, egg, and steamed rice.', 75.0, 'Meals', '/dish-photo/sisig.jpg', '15 mins', 'cooking'),
        ('Beef Caldereta Rice Bowl', 'Hearty beef stew in rich tomato gravy with bell peppers and potatoes.', 85.0, 'Meals', '/dish-photo/caldereta.jpg', '20 mins', 'ready'),
        ('Crispy Lechon Kawali', 'Golden deep-fried pork belly with signature spiced liver dipping sauce and rice.', 90.0, 'Meals', '/dish-photo/lechon.jpg', '15 mins', 'cooking'),
        ('Sinigang na Baboy Soup', 'Pork ribs in sour tamarind broth with kangkong, radish, and tomato.', 80.0, 'Meals', '/dish-photo/sinigang.jpg', '20 mins', 'ready'),
        ('Crispy Veggie Lumpia (5pcs)', 'Golden-fried vegetable spring rolls served with homemade sweet chili dip.', 40.0, 'Snacks', '/dish-photo/lumpia.jpg', '10 mins', 'ready'),
        ('Filipino Sweet Spaghetti', 'Classic sweet tomato sauce with savory hotdog slices and grated melted cheese.', 45.0, 'Snacks', '/dish-photo/spaghetti.jpg', '10 mins', 'ready'),
        ('Cheesy Burger with Fries', 'Juicy beef patty with melted cheddar, lettuce, and crispy golden potato fries.', 60.0, 'Snacks', '/dish-photo/burger.jpg', '12 mins', 'cooking'),
        ('Clubhouse Sandwich', 'Triple-decker sandwich with ham, egg, cheese, and crunchy vegetable slaw.', 50.0, 'Snacks', '/dish-photo/clubhouse.jpg', '10 mins', 'cooking'),
        ('Signature House Iced Tea (16oz)', 'Refreshing freshly brewed black tea with calamansi and honey.', 20.0, 'Drinks', '/dish-photo/icedtea.jpg', '5 mins', 'ready'),
        ('Fresh Calamansi Juice (16oz)', 'Natural vitamin C packed citrus cooler served chilled.', 25.0, 'Drinks', '/dish-photo/calamansi.jpg', '5 mins', 'ready'),
        ('Iced Caramel Macchiato', 'Cold espresso layered with fresh milk and sweet caramel drizzle.', 45.0, 'Drinks', '/dish-photo/macchiato.jpg', '5 mins', 'cooking'),
        ('Bottled Spring Water (500ml)', 'Purified and chilled drinking water.', 15.0, 'Drinks', '/dish-photo/water.jpg', '2 mins', 'ready'),
        ('Special Halo-Halo Supreme', 'Shaved ice with ube halaya, leche flan, nata de coco, pinipig, and milk.', 55.0, 'Desserts', '/dish-photo/halohalo.jpg', '8 mins', 'cooking'),
        ('Creamy Leche Flan Slice', 'Silky smooth baked caramel custard dessert slice.', 35.0, 'Desserts', '/dish-photo/lecheflan.jpg', '5 mins', 'ready'),
        ('Crispy Banana Turon (3pcs)', 'Sweet banana and jackfruit wrapped and glazed in melted brown sugar.', 25.0, 'Desserts', '/dish-photo/turon.jpg', '5 mins', 'ready'),
    ]
    dish_photo_map = {name.lower(): photo for name, _, _, _, photo, _, _ in default_dishes}
    cat_default_photo = {
        'meals': '/dish-photo/adobo.jpg',
        'snacks': '/dish-photo/spaghetti.jpg',
        'drinks': '/dish-photo/icedtea.jpg',
        'desserts': '/dish-photo/halohalo.jpg',
    }
    if MenuItem.query.count() == 0:
        for name, desc, price, cat, photo, prep, pstatus in default_dishes:
            db.session.add(MenuItem(name=name, description=desc, price=price,
                                    category=cat, available=True, image_url=photo,
                                    prep_time=prep, prep_status=pstatus,
                                    canteen_id=first_cid))
    else:
        for item in MenuItem.query.all():
            cur = (item.image_url or '').strip()
            if not cur.startswith(('http://', 'https://', '/', 'data:image/')):
                item.image_url = dish_photo_map.get(
                    (item.name or '').strip().lower(),
                    cat_default_photo.get((item.category or '').strip().lower(), '/dish-photo/adobo.jpg'),
                )
    db.session.flush()
    for _cn in canteen_rows:
        if MenuItem.query.filter_by(canteen_id=_cn.id).count() == 0:
            for name, desc, price, cat, photo, prep, pstatus in default_dishes:
                db.session.add(MenuItem(name=name, description=desc, price=price,
                                        category=cat, available=True, image_url=photo,
                                        prep_time=prep, prep_status=pstatus,
                                        canteen_id=_cn.id))
    # Remove stale used or expired password reset codes on startup
    now_iso = datetime.utcnow().isoformat()
    PasswordResetCode.query.filter(
        db.or_(PasswordResetCode.used == True, PasswordResetCode.expires_at < now_iso)
    ).delete(synchronize_session=False)
    db.session.commit()

    # Drop legacy PayMongo / Paluto tables or columns if they still exist in an older database
    try:
        if db.engine.dialect.name == 'postgresql':
            for stmt in (
                'DROP TABLE IF EXISTS paluto_request',
                'ALTER TABLE "order" DROP COLUMN IF EXISTS paymongo_session_id',
                'ALTER TABLE "order" DROP COLUMN IF EXISTS paluto_request',
                'ALTER TABLE wallet_transaction DROP COLUMN IF EXISTS paymongo_session_id',
                'ALTER TABLE cook_to_order_request DROP COLUMN IF EXISTS paymongo_session_id',
            ):
                db.session.execute(db.text(stmt))
        else:
            db.session.execute(db.text('DROP TABLE IF EXISTS paluto_request'))
        db.session.commit()
    except Exception:
        db.session.rollback()


with app.app_context():
    try:
        init_db()
    except Exception as e:
        print(f"DB init: {e}")


@app.errorhandler(500)
def handle_500(e):
    import traceback
    return f"<pre style='padding:20px;'>{traceback.format_exc()}</pre>", 500


# ---------------------------------------------------------------------------
# DECORATORS
# ---------------------------------------------------------------------------

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Administrator access required.', 'danger')
            return redirect(url_for('menu'))
        return f(*args, **kwargs)
    return wrapper


def current_user():
    uid = session.get('user_id')
    return User.query.get(uid) if uid else None


def current_canteen_id():
    # Admin: fixed to their assigned canteen. Customer: the canteen they selected.
    cid = session.get('canteen_id')
    if cid:
        return cid
    if session.get('role') == 'admin':
        u = current_user()
        cid = u.canteen_id if u else None
    if not cid:
        first = Canteen.query.order_by(Canteen.id).first()
        cid = first.id if first else None
    if cid:
        session['canteen_id'] = cid
    return cid


def canteen_is_online(cid=None):
    cn = Canteen.query.get(cid or current_canteen_id())
    return bool(cn and cn.is_online)


@app.before_request
def _ensure_canteen_selected():
    if request.endpoint in (None, 'static', 'serve_css', 'serve_logo', 'serve_dish_photo',
                            'service_worker', 'offline_js', 'web_manifest', 'offline_page', 'ping'):
        return
    try:
        current_canteen_id()
    except Exception:
        db.session.rollback()


def get_cart():
    return session.get('cart', {})


def save_cart(cart):
    session['cart'] = cart
    session.modified = True


def is_image_src(val):
    v = (val or '').strip()
    return v.startswith(('http://', 'https://', '/', 'data:image/'))


def validate_password_strength(pw):
    if not pw or len(pw) < 8:
        return False, 'Password must be at least 8 characters long.'
    if not any(c.isupper() for c in pw):
        return False, 'Password must contain at least one uppercase letter (A-Z).'
    if not any(c.islower() for c in pw):
        return False, 'Password must contain at least one lowercase letter (a-z).'
    if not any(c.isdigit() for c in pw):
        return False, 'Password must contain at least one number (0-9).'
    if not any(not c.isalnum() for c in pw):
        return False, 'Password must contain at least one symbol (e.g. !@#$%).'
    return True, ''


def extract_uploaded_image(req):
    image_data = req.form.get('image_data', '').strip()
    if image_data.startswith((
        'data:image/jpeg;base64,',
        'data:image/png;base64,',
        'data:image/webp;base64,',
        'data:image/gif;base64,',
    )):
        if len(image_data) <= 1_500_000:
            return image_data
    file_obj = req.files.get('image_file')
    if file_obj and file_obj.filename:
        raw = file_obj.read(1_048_577)
        if 0 < len(raw) <= 1_048_576:
            mime = (file_obj.mimetype or '').lower()
            if mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif'):
                ext = os.path.splitext(file_obj.filename)[1].lower()
                mime = {
                    '.jpg': 'image/jpeg',
                    '.jpeg': 'image/jpeg',
                    '.png': 'image/png',
                    '.webp': 'image/webp',
                    '.gif': 'image/gif',
                }.get(ext, '')
            if mime:
                b64 = base64.b64encode(raw).decode('ascii')
                return f'data:{mime};base64,{b64}'
    image_url = req.form.get('image_url', '').strip()
    if image_url.startswith(('http://', 'https://', '/')):
        return image_url
    return ''


def get_payment_settings():
    settings = {}
    try:
        for row in PaymentSetting.query.all():
            settings[row.provider] = row
    except Exception:
        pass
    for prov in ('gcash', 'maya'):
        if prov not in settings:
            settings[prov] = PaymentSetting(provider=prov, account_name='CMDI Canteen', account_number='', qr_image='')
    return settings


def restore_order_stock(order):
    for oi in order.items:
        if oi.menu_item_id:
            m = MenuItem.query.get(oi.menu_item_id)
            if m:
                m.stock += oi.qty


def is_xendit_enabled():
    return bool(os.environ.get('XENDIT_SECRET_KEY', '').strip())


def get_active_gateway():
    if is_xendit_enabled():
        return 'xendit'
    return 'manual'


def _xendit_request(method, path, payload=None):
    secret_key = os.environ.get('XENDIT_SECRET_KEY', '').strip()
    if not secret_key:
        return None, 'Xendit secret key is not configured.'
    token = base64.b64encode(f'{secret_key}:'.encode('utf-8')).decode('ascii')
    headers = {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Authorization': f'Basic {token}',
        'User-Agent': 'CMDI-Canteen-Portal/1.0',
    }
    data_bytes = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(
        f'https://api.xendit.co{path}',
        data=data_bytes,
        headers=headers,
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode('utf-8', errors='ignore')
            return json.loads(raw), None
    except urllib.error.HTTPError as e:
        raw_err = e.read().decode('utf-8', errors='ignore')
        try:
            err_json = json.loads(raw_err)
            msg = err_json.get('message') or err_json.get('error_code') or raw_err
            return None, f'Xendit error ({e.code}): {msg}'
        except Exception:
            pass
        return None, f'Xendit HTTP {e.code}: {raw_err[:180] if raw_err else e.reason}'
    except Exception as e:
        return None, f'Xendit connection error: {e}'


def _create_xendit_invoice(external_id, amount, payer_email, description, method_choice, success_url, cancel_url, items=None):
    mc = (method_choice or '').strip().lower()
    payload = {
        'external_id': external_id,
        'amount': round(float(amount), 2),
        'currency': 'PHP',
        'payer_email': payer_email,
        'description': description,
        'success_redirect_url': success_url,
        'failure_redirect_url': cancel_url,
    }
    if mc == 'gcash':
        payload['payment_methods'] = ['GCASH']
    elif mc == 'maya':
        payload['payment_methods'] = ['PAYMAYA']
    if items:
        payload['items'] = items

    res, err = _xendit_request('POST', '/v2/invoices', payload)
    # If account config rejects explicit payment_methods filter, retry without restricting channel list
    if err and ('payment_method' in err.lower() or 'channel' in err.lower() or 'available' in err.lower()):
        payload.pop('payment_methods', None)
        res, err = _xendit_request('POST', '/v2/invoices', payload)

    if err or not res or 'id' not in res or 'invoice_url' not in res:
        return None, None, err or 'Unexpected Xendit response.'
    return res['id'], res['invoice_url'], None


def _fulfill_xendit_invoice(inv_data):
    inv_id = inv_data.get('id', '')
    status = (inv_data.get('status') or '').upper()
    if not inv_id or status not in ('PAID', 'SETTLED'):
        return False, None, None

    tx = WalletTransaction.query.filter_by(xendit_invoice_id=inv_id).first()
    if tx:
        if tx.status == 'pending':
            tx.status = 'approved'
            tx.reference_number = inv_data.get('payment_id') or inv_id
            tx.user.wallet_balance += tx.amount
            add_notification(
                tx.user_id,
                f'Top-Up Credited (+P{tx.amount:.2f})',
                f'Your Xendit {tx.provider} top-up of P{tx.amount:.2f} (Ref: {tx.reference_number}) was credited automatically.',
                url_for('wallet'),
            )
            notify_admins(
                f'Xendit Top-Up (+P{tx.amount:.2f})',
                f'{tx.user.name} topped up P{tx.amount:.2f} via Xendit {tx.provider} (Ref: {tx.reference_number}).',
                url_for('admin_topups', tab='history'),
                canteen_id=tx.canteen_id,
            )
            db.session.commit()
        return True, 'wallet', tx

    order = Order.query.filter_by(xendit_invoice_id=inv_id).first()
    if order:
        if order.payment_status != 'paid' and order.status != 'cancelled':
            order.payment_status = 'paid'
            order.payment_reference = inv_data.get('payment_id') or inv_id
            add_notification(
                order.user_id,
                f'Payment Confirmed for Order #{order.id}',
                f'Your Xendit {order.payment_method.upper()} payment of P{order.total:.2f} (Ref: {order.payment_reference}) succeeded.',
                url_for('orders'),
            )
            notify_admins(
                f'Xendit Paid Order #{order.id}',
                f'{order.user.name} paid Order #{order.id} (P{order.total:.2f}) via Xendit {order.payment_method.upper()}.',
                url_for('admin_orders'),
                canteen_id=order.canteen_id,
            )
            db.session.commit()
        return True, 'order', order

    cook_req = CookToOrderRequest.query.filter_by(xendit_invoice_id=inv_id).first()
    if cook_req:
        if cook_req.payment_status != 'paid' and cook_req.status not in ('declined', 'cancelled'):
            cook_req.payment_status = 'paid'
            cook_req.payment_reference = inv_data.get('payment_id') or inv_id
            add_notification(
                cook_req.user_id,
                f'Cook-to-Order #{cook_req.id} Payment Confirmed',
                f'Your Xendit {cook_req.payment_method.upper()} payment of P{cook_req.quoted_price:.2f} (Ref: {cook_req.payment_reference}) succeeded.',
                url_for('cook_to_order'),
            )
            notify_admins(
                f'Xendit Paid Cook-to-Order #{cook_req.id}',
                f'{cook_req.user.name} paid Cook-to-Order #{cook_req.id} "{cook_req.dish_name}" (P{cook_req.quoted_price:.2f}) via Xendit {cook_req.payment_method.upper()}.',
                url_for('admin_cook_to_order'),
                canteen_id=cook_req.canteen_id,
            )
            db.session.commit()
        return True, 'cook_to_order', cook_req

    return False, None, None


def add_notification(user_id, title, message, link=''):
    db.session.add(Notification(
        user_id=user_id,
        title=title,
        message=message,
        link=link,
        is_read=False,
        created_at=datetime.utcnow().isoformat(),
    ))


def notify_admins(title, message, link='', canteen_id=None):
    # Only the admin of the relevant canteen is notified.
    if canteen_id is None and has_request_context() and session.get('role') != 'admin':
        canteen_id = session.get('canteen_id')
    for adm in User.query.filter_by(role='admin').all():
        if canteen_id is not None and adm.canteen_id not in (None, canteen_id):
            continue
        add_notification(adm.id, title, message, link)


@app.context_processor
def inject_globals():
    cart = get_cart()
    user = current_user()
    pending_topups_count = 0
    pending_cook_orders_count = 0
    notifications = []
    unread_notifications_count = 0
    if session.get('role') == 'admin':
        try:
            _cid = current_canteen_id()
            pending_topups_count = WalletTransaction.query.filter_by(status='pending', canteen_id=_cid).count()
            pending_cook_orders_count = CookToOrderRequest.query.filter(
                CookToOrderRequest.status.in_(['requested', 'quoted', 'cooking', 'ready']),
                CookToOrderRequest.canteen_id == _cid,
            ).count()
        except Exception:
            pending_topups_count = 0
            pending_cook_orders_count = 0
    if user:
        try:
            notifications = Notification.query.filter_by(user_id=user.id).order_by(Notification.id.desc()).limit(10).all()
            unread_notifications_count = Notification.query.filter_by(user_id=user.id, is_read=False).count()
        except Exception:
            notifications = []
            unread_notifications_count = 0
    canteens = []
    active_canteen = None
    try:
        canteens = Canteen.query.order_by(Canteen.id).all()
        _acid = current_canteen_id()
        active_canteen = next((c for c in canteens if c.id == _acid), None)
    except Exception:
        pass
    active_gw = get_active_gateway()
    if active_gw == 'xendit':
        gw_label = 'Xendit'
        gw_mode = 'test' if os.environ.get('XENDIT_SECRET_KEY', '').strip().startswith('xnd_development_') else 'live'
    else:
        gw_label = 'Manual QR'
        gw_mode = 'manual'
    return dict(
        current_user=user,
        cart_count=sum(cart.values()) if cart else 0,
        pending_topups_count=pending_topups_count,
        pending_cook_orders_count=pending_cook_orders_count,
        notifications=notifications,
        unread_notifications_count=unread_notifications_count,
        is_image_src=is_image_src,
        active_gateway=active_gw,
        gateway_label=gw_label,
        gateway_enabled=(active_gw == 'xendit'),
        gateway_mode=gw_mode,
        db_type=app.config.get('DB_TYPE', 'Database'),
        canteens=canteens,
        active_canteen=active_canteen,
        now_year=datetime.utcnow().year,
    )


# ---------------------------------------------------------------------------
# AUTH ROUTES
# ---------------------------------------------------------------------------

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('admin_dashboard') if session.get('role') == 'admin' else url_for('menu'))
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        school_id = request.form.get('school_id', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        phone = request.form.get('phone', '').strip()
        if not name or not school_id or not email or not password:
            flash('Full name, User ID (School ID), email, and password are required.', 'danger')
            return redirect(url_for('register'))
        pw_ok, pw_err = validate_password_strength(password)
        if not pw_ok:
            flash(pw_err, 'danger')
            return redirect(url_for('register'))
        if User.query.filter_by(email=email).first():
            flash('An account with that email already exists.', 'danger')
            return redirect(url_for('register'))
        if User.query.filter(db.func.lower(User.school_id) == school_id.lower()).first():
            flash('An account with that User ID / School ID is already registered.', 'danger')
            return redirect(url_for('register'))
        db.session.add(User(
            name=name, school_id=school_id, email=email,
            password_hash=generate_password_hash(password),
            role='user', wallet_balance=0.0, phone=phone,
            created_at=datetime.utcnow().isoformat()
        ))
        db.session.commit()
        flash(f'Account created successfully! Please sign in using your User ID ({school_id}).', 'success')
        return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    user = current_user()
    if request.method == 'POST':
        action = request.form.get('action', 'update_profile').strip()
        if action == 'change_password':
            cur_pw = request.form.get('current_password', '')
            new_pw = request.form.get('new_password', '')
            conf_pw = request.form.get('confirm_password', '')
            pw_ok, pw_err = validate_password_strength(new_pw)
            if not check_password_hash(user.password_hash, cur_pw):
                flash('Current password is incorrect.', 'danger')
            elif not pw_ok:
                flash(pw_err, 'danger')
            elif new_pw != conf_pw:
                flash('New passwords do not match.', 'danger')
            else:
                user.password_hash = generate_password_hash(new_pw)
                db.session.commit()
                flash('Password updated successfully!', 'success')
            return redirect(url_for('profile'))

        name = request.form.get('name', '').strip()
        school_id = request.form.get('school_id', '').strip()
        phone = request.form.get('phone', '').strip()
        if not name:
            flash('Full name is required.', 'danger')
            return redirect(url_for('profile'))
        if user.role != 'admin' and not school_id:
            flash('School ID is required.', 'danger')
            return redirect(url_for('profile'))
        if school_id:
            dup_sid = User.query.filter(
                User.id != user.id,
                db.func.lower(User.school_id) == school_id.lower(),
            ).first()
            if dup_sid:
                flash('That School ID is already used by another account.', 'danger')
                return redirect(url_for('profile'))

        user.name = name
        user.school_id = school_id
        user.phone = phone
        img = extract_uploaded_image(request)
        if img:
            user.profile_image = img
        elif request.form.get('clear_photo') == '1':
            user.profile_image = ''
        session['name'] = user.name
        db.session.commit()
        flash('Profile updated successfully!', 'success')
        return redirect(url_for('profile'))

    orders_count = Order.query.filter_by(user_id=user.id).count()
    completed_orders_count = Order.query.filter_by(user_id=user.id, status='completed').count()
    return render_template('profile.html', orders_count=orders_count,
                           completed_orders_count=completed_orders_count)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        login_id = (request.form.get('user_id') or request.form.get('school_id') or '').strip()
        password = request.form.get('password', '')
        user = User.query.filter(db.func.lower(User.school_id) == login_id.lower()).first() if login_id else None
        if user and check_password_hash(user.password_hash, password):
            session['user_id'] = user.id
            session['role'] = user.role
            session['name'] = user.name
            # Admin is locked to their assigned canteen; customers start on the default canteen
            session['canteen_id'] = user.canteen_id if user.role == 'admin' else session.get('canteen_id')
            flash(f'Welcome back, {user.name}!', 'success')
            return redirect(url_for('admin_dashboard') if user.role == 'admin' else url_for('menu'))
        flash('Invalid User ID or password.', 'danger')
        return redirect(url_for('login'))
    return render_template('login.html')


def is_email_configured():
    return bool(
        os.environ.get('GMAIL_WEBHOOK_URL', '').strip()
        or os.environ.get('RESEND_API_KEY', '').strip()
        or os.environ.get('BREVO_API_KEY', '').strip()
        or (os.environ.get('MAIL_USERNAME', '').strip() and os.environ.get('MAIL_PASSWORD', '').strip())
    )


def _post_json(url, payload_dict, extra_headers=None):
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    }
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload_dict).encode('utf-8'),
        headers=headers,
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw_body = resp.read().decode('utf-8', errors='ignore').strip()
            if 200 <= resp.status < 300:
                if raw_body.startswith('{'):
                    parsed = json.loads(raw_body)
                    if parsed.get('ok') is False:
                        return False, parsed.get('error', 'Email service rejected the request.')
                return True, None
        return False, 'Email service rejected the request.'
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', errors='ignore').strip()
        return False, f'HTTP {e.code} ({e.url}): {detail[:150] if detail else e.reason}'
    except Exception as e:
        return False, str(e)


def send_reset_email(to_email, user_name, code):
    subject = 'CMDI Canteen Portal - Password Reset Code'
    body_text = (
        f"Hello {user_name},\n\n"
        f"Your CMDI Canteen Portal password reset verification code is:\n\n"
        f"    {code}\n\n"
        f"This code will expire in 10 minutes.\n"
        f"If you did not request a password reset, please ignore this email."
    )
    body_html = f"""
    <div style="font-family:Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
      <h2 style="color:#003087;margin-top:0;">CMDI Canteen Portal</h2>
      <p>Hello <strong>{html.escape(user_name)}</strong>,</p>
      <p>Use the 6-digit verification code below to reset your password:</p>
      <div style="background:#FFF3E0;border:2px solid #E87722;border-radius:10px;padding:16px;text-align:center;margin:20px 0;">
        <span style="font-size:28px;font-weight:bold;letter-spacing:6px;color:#003087;">{code}</span>
      </div>
      <p style="color:#64748b;font-size:13px;">This code expires in 10 minutes. If you did not request this, you can safely ignore this email.</p>
    </div>
    """

    errors = []

    webhook_url = os.environ.get('GMAIL_WEBHOOK_URL', '').strip()
    if webhook_url:
        if '/macros/s/' not in webhook_url or not webhook_url.endswith('/exec'):
            errors.append('GMAIL_WEBHOOK_URL must be the Web App URL ending in /exec (not the /edit URL).')
        else:
            payload_dict = {
                'to': to_email,
                'subject': subject,
                'text': body_text,
                'html': body_html,
            }
            webhook_secret = os.environ.get('GMAIL_WEBHOOK_SECRET', '').strip()
            if webhook_secret:
                payload_dict['secret'] = webhook_secret
            ok, err = _post_json(webhook_url, payload_dict)
            if ok:
                return True, None
            errors.append(f'Webhook: {err}')

    mail_user = os.environ.get('MAIL_USERNAME', '').strip()
    mail_pass = os.environ.get('MAIL_PASSWORD', '').strip().replace(' ', '')
    if mail_user and mail_pass:
        smtp_server = os.environ.get('MAIL_SERVER', 'smtp.gmail.com').strip()
        custom_port = os.environ.get('MAIL_PORT', '').strip()
        ports_to_try = [int(custom_port)] if custom_port else [587, 465]
        sender = os.environ.get('MAIL_FROM', mail_user).strip()
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = sender
        msg['To'] = to_email
        msg.set_content(body_text)
        msg.add_alternative(body_html, subtype='html')
        context = ssl.create_default_context()
        for port in ports_to_try:
            try:
                if port == 465:
                    with smtplib.SMTP_SSL(smtp_server, port, context=context, timeout=8) as server:
                        server.login(mail_user, mail_pass)
                        server.send_message(msg)
                else:
                    with smtplib.SMTP(smtp_server, port, timeout=8) as server:
                        server.starttls(context=context)
                        server.login(mail_user, mail_pass)
                        server.send_message(msg)
                return True, None
            except Exception as e:
                errors.append(f'SMTP({port}): {e}')

    brevo_key = os.environ.get('BREVO_API_KEY', '').strip()
    if brevo_key:
        sender_email = os.environ.get('MAIL_FROM_EMAIL', mail_user).strip()
        sender_name = os.environ.get('MAIL_FROM_NAME', 'CMDI Canteen Portal').strip()
        if not sender_email:
            errors.append('Brevo: MAIL_FROM_EMAIL is required.')
        else:
            ok, err = _post_json(
                'https://api.brevo.com/v3/smtp/email',
                {
                    'sender': {'name': sender_name, 'email': sender_email},
                    'to': [{'email': to_email, 'name': user_name}],
                    'subject': subject,
                    'textContent': body_text,
                    'htmlContent': body_html,
                },
                {'api-key': brevo_key},
            )
            if ok:
                return True, None
            errors.append(f'Brevo: {err}')

    resend_key = os.environ.get('RESEND_API_KEY', '').strip()
    if resend_key:
        sender = os.environ.get('MAIL_FROM', 'CMDI Canteen <onboarding@resend.dev>').strip()
        ok, err = _post_json(
            'https://api.resend.com/emails',
            {
                'from': sender,
                'to': [to_email],
                'subject': subject,
                'text': body_text,
                'html': body_html,
            },
            {'Authorization': f'Bearer {resend_key}'},
        )
        if ok:
            return True, None
        errors.append(f'Resend: {err}')

    return False, ' | '.join(errors) if errors else 'Email service is not configured.'


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('login'))


@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if not email:
            flash('Please enter your email address.', 'danger')
            return redirect(url_for('forgot_password'))
        if not is_email_configured():
            flash('Email service is not configured on the server yet. Please contact the canteen admin.', 'danger')
            return redirect(url_for('forgot_password'))

        user = User.query.filter_by(email=email).first()
        if user:
            PasswordResetCode.query.filter_by(email=email, used=False).update({'used': True})
            code = f"{secrets.randbelow(1000000):06d}"
            expires_at = (datetime.utcnow() + timedelta(minutes=10)).isoformat()
            reset_entry = PasswordResetCode(
                email=email,
                code_hash=generate_password_hash(code),
                expires_at=expires_at,
                attempts=0,
                used=False,
                created_at=datetime.utcnow().isoformat()
            )
            db.session.add(reset_entry)
            sent, err = send_reset_email(user.email, user.name, code)
            if not sent:
                db.session.rollback()
                flash(f'Unable to send verification email: {err}', 'danger')
                return redirect(url_for('forgot_password'))
            db.session.commit()

        session['reset_email'] = email
        flash('If an account with that email exists, a 6-digit verification code has been sent. Please check your inbox.', 'info')
        return redirect(url_for('reset_password'))
    return render_template('forgot_password.html')


@app.route('/reset-password', methods=['GET', 'POST'])
def reset_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        code = request.form.get('code', '').strip()
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')
        session['reset_email'] = email

        if not email or not code or not new_password:
            flash('All fields are required.', 'danger')
            return redirect(url_for('reset_password'))
        pw_ok, pw_err = validate_password_strength(new_password)
        if not pw_ok:
            flash(pw_err, 'danger')
            return redirect(url_for('reset_password'))
        if new_password != confirm_password:
            flash('Passwords do not match.', 'danger')
            return redirect(url_for('reset_password'))

        reset_rec = PasswordResetCode.query.filter_by(email=email, used=False).order_by(PasswordResetCode.id.desc()).first()
        if not reset_rec:
            flash('No active verification code found for this email. Please request a new code.', 'danger')
            return redirect(url_for('forgot_password'))

        if datetime.utcnow() > datetime.fromisoformat(reset_rec.expires_at):
            reset_rec.used = True
            db.session.commit()
            flash('Your verification code has expired. Please request a new one.', 'danger')
            return redirect(url_for('forgot_password'))

        if reset_rec.attempts >= 5:
            reset_rec.used = True
            db.session.commit()
            flash('Too many invalid attempts. Please request a new verification code.', 'danger')
            return redirect(url_for('forgot_password'))

        if not check_password_hash(reset_rec.code_hash, code):
            reset_rec.attempts += 1
            if reset_rec.attempts >= 5:
                reset_rec.used = True
            db.session.commit()
            flash('Invalid verification code. Please check your email and try again.', 'danger')
            return redirect(url_for('reset_password'))

        user = User.query.filter_by(email=email).first()
        if not user:
            flash('Account not found.', 'danger')
            return redirect(url_for('forgot_password'))

        user.password_hash = generate_password_hash(new_password)
        reset_rec.used = True
        db.session.commit()
        session.pop('reset_email', None)
        flash('Password reset successful! You can now log in with your new password.', 'success')
        return redirect(url_for('login'))

    return render_template('reset_password.html', email=session.get('reset_email', ''))


# ---------------------------------------------------------------------------
# MENU & DIRECT ORDERING
# ---------------------------------------------------------------------------

@app.route('/menu')
def menu():
    category_filter = request.args.get('category', '').strip()
    search_query = request.args.get('q', '').strip()
    append_mode = request.args.get('add') == '1'
    ready_only = request.args.get('ready') == '1'
    cid = current_canteen_id()
    query = MenuItem.query.filter_by(canteen_id=cid)
    if category_filter and category_filter != 'All':
        query = query.filter_by(category=category_filter)
    if ready_only:
        query = query.filter_by(prep_status='ready')
    if search_query:
        query = query.filter(MenuItem.name.ilike(f'%{search_query}%'))
    items = query.order_by(
        MenuItem.available.desc(),
        db.case((MenuItem.stock > 0, 0), else_=1),
        db.case((MenuItem.prep_status == 'ready', 0), else_=1),
        MenuItem.category,
        MenuItem.name
    ).all()
    all_categories = [c[0] for c in db.session.query(MenuItem.category).filter(MenuItem.canteen_id == cid).distinct().order_by(MenuItem.category).all()]
    return render_template('menu.html', items=items, categories=all_categories,
                           active_category=category_filter or 'All', search_query=search_query,
                           append_mode=append_mode, ready_only=ready_only)


@app.route('/switch-canteen/<int:canteen_id>', methods=['POST'])
def switch_canteen(canteen_id):
    # Only customers can switch canteens. Canteen admins stay on their own canteen.
    if session.get('role') == 'admin':
        flash('Canteen admins are assigned to one canteen only.', 'warning')
        return redirect(url_for('admin_dashboard'))
    cn = Canteen.query.get(canteen_id)
    if not cn:
        flash('Canteen not found.', 'danger')
        return redirect(url_for('menu'))
    if session.get('canteen_id') != cn.id:
        session['canteen_id'] = cn.id
        if get_cart():
            save_cart({})
            flash(f'Switched to {cn.name}. Your cart was cleared because items belong to one canteen at a time.', 'info')
        else:
            flash(f'Now ordering from {cn.name}.', 'success')
    return redirect(url_for('menu'))


def _add_item_to_cart(item_id, qty, reset_cart=False):
    item = MenuItem.query.get(item_id)
    if not canteen_is_online():
        return False, None, 'This canteen is currently OFFLINE and not accepting orders. You can still browse the menu.'
    if not item or not item.available or item.stock <= 0 or item.canteen_id != current_canteen_id():
        return False, None, 'That item is currently out of stock or unavailable in this canteen.'
    cart = {} if reset_cart else get_cart()
    key = str(item_id)
    new_qty = cart.get(key, 0) + qty
    warning_msg = ''
    if new_qty > item.stock:
        warning_msg = f'Only {item.stock} left in stock for "{item.name}".'
        new_qty = item.stock
    cart[key] = new_qty
    save_cart(cart)
    return True, item, warning_msg


@app.route('/cart/add/<int:item_id>', methods=['POST'])
@login_required
def add_to_cart(item_id):
    try:
        qty = max(1, int(request.form.get('qty', 1)))
    except ValueError:
        qty = 1
    ok, item, warn = _add_item_to_cart(item_id, qty, reset_cart=False)
    if not ok:
        flash(warn, 'warning')
    elif warn:
        flash(warn, 'warning')
    else:
        flash(f'Added {qty} x "{item.name}" to your cart.', 'success')
    next_url = request.referrer
    if next_url and '/menu' in next_url:
        return redirect(next_url)
    return redirect(url_for('menu'))


@app.route('/order-now/<int:item_id>', methods=['POST'])
@login_required
def order_now(item_id):
    try:
        qty = max(1, int(request.form.get('qty', 1)))
    except ValueError:
        qty = 1
    append_mode = request.form.get('append') == '1'
    ok, _, warn = _add_item_to_cart(item_id, qty, reset_cart=not append_mode)
    if not ok:
        flash(warn, 'warning')
        return redirect(url_for('menu'))
    if warn:
        flash(warn, 'warning')
    return redirect(url_for('checkout'))


@app.route('/cart')
@login_required
def cart():
    return checkout()


@app.route('/checkout/update/<int:item_id>', methods=['POST'])
@login_required
def update_checkout_item(item_id):
    try:
        qty = int(request.form.get('qty', 1))
    except ValueError:
        qty = 1
    cart = get_cart()
    key = str(item_id)
    if qty <= 0:
        cart.pop(key, None)
    else:
        item = MenuItem.query.get(item_id)
        if not item or not item.available or item.stock <= 0:
            cart.pop(key, None)
            flash('That item is no longer available.', 'warning')
        else:
            if qty > item.stock:
                flash(f'Only {item.stock} left in stock for "{item.name}".', 'warning')
                qty = item.stock
            cart[key] = qty
    save_cart(cart)
    return redirect(url_for('checkout') if cart else url_for('menu'))


@app.route('/checkout/update-all', methods=['POST'])
@login_required
def update_checkout_all():
    cart = get_cart()
    cid = current_canteen_id()
    changed = 0
    for key, raw in request.form.items():
        if not key.startswith('qty_'):
            continue
        item_key = key[4:]
        if item_key not in cart:
            continue
        try:
            qty = int(raw)
            item = MenuItem.query.get(int(item_key))
        except ValueError:
            continue
        if qty <= 0:
            cart.pop(item_key, None)
            changed += 1
            continue
        if not item or not item.available or item.stock <= 0 or item.canteen_id != cid:
            cart.pop(item_key, None)
            flash('An item is no longer available and was removed.', 'warning')
            changed += 1
            continue
        if qty > item.stock:
            flash(f'Only {item.stock} left in stock for "{item.name}".', 'warning')
            qty = item.stock
        if cart.get(item_key) != qty:
            cart[item_key] = qty
            changed += 1
    save_cart(cart)
    if changed:
        flash('Quantities updated.', 'success')
    else:
        flash('No quantity changes to save.', 'info')
    return redirect(url_for('checkout') if cart else url_for('menu'))


@app.route('/checkout/remove/<int:item_id>', methods=['POST'])
@login_required
def remove_checkout_item(item_id):
    cart = get_cart()
    cart.pop(str(item_id), None)
    save_cart(cart)
    flash('Item removed from order.', 'info')
    return redirect(url_for('checkout') if cart else url_for('menu'))


@app.route('/checkout', methods=['GET', 'POST'])
@login_required
def checkout():
    user = current_user()
    cart_data = get_cart()
    if request.method == 'GET':
        line_items = []
        total = 0.0
        for item_id_str, qty in list(cart_data.items()):
            item = MenuItem.query.get(int(item_id_str))
            if not item or not item.available or item.stock <= 0 or item.canteen_id != current_canteen_id():
                continue
            qty = min(qty, item.stock)
            subtotal = item.price * qty
            total += subtotal
            line_items.append({'item': item, 'qty': qty, 'subtotal': subtotal})
        return render_template('cart.html', line_items=line_items, total=total,
                               payment_settings=get_payment_settings())

    if not cart_data:
        flash('Please select an item from the menu first.', 'warning')
        return redirect(url_for('menu'))
    if not canteen_is_online():
        flash('This canteen is currently OFFLINE and not accepting orders. Please try again later.', 'warning')
        return redirect(url_for('checkout'))
    order_type = request.form.get('order_type', 'pickup')
    if order_type not in ('pickup', 'delivery'):
        order_type = 'pickup'
    delivery_location = request.form.get('delivery_location', '').strip()
    if order_type == 'delivery' and not delivery_location:
        flash('Please enter your delivery location or room.', 'danger')
        return redirect(url_for('checkout'))
    pickup_time = request.form.get('pickup_time', 'ASAP').strip() or 'ASAP'
    payment_method = request.form.get('payment_method', 'wallet').strip().lower()
    if payment_method not in ('wallet', 'gcash', 'maya', 'cash'):
        payment_method = 'wallet'
    payment_reference = request.form.get('payment_reference', '').strip()
    special_instructions = request.form.get('special_instructions', '').strip()
    cook_to_order = request.form.get('cook_to_order') in ('1', 'on', 'true', 'yes')
    total = 0.0
    order_items_to_create = []
    menu_items_to_deduct = []
    for item_id_str, qty in cart_data.items():
        item = MenuItem.query.get(int(item_id_str))
        if not item or not item.available or item.stock <= 0 or item.canteen_id != current_canteen_id():
            continue
        if qty > item.stock:
            flash(f'Insufficient stock for "{item.name}" ({item.stock} remaining).', 'danger')
            return redirect(url_for('checkout'))
        total += item.price * qty
        order_items_to_create.append((item.id, item.name, item.price, qty))
        menu_items_to_deduct.append((item, qty))
    if not order_items_to_create:
        flash('Selected items are out of stock or unavailable.', 'danger')
        save_cart({})
        return redirect(url_for('menu'))
    total = round(total, 2)

    payment_status = 'paid'
    active_gw = get_active_gateway()
    use_gateway_checkout = payment_method in ('gcash', 'maya') and active_gw == 'xendit'
    if payment_method == 'wallet':
        if user.wallet_balance < total:
            flash(f'Insufficient balance! Need P{total - user.wallet_balance:.2f} more.', 'danger')
            return redirect(url_for('wallet'))
        payment_reference = ''
    elif use_gateway_checkout:
        payment_status = 'awaiting_payment'
        payment_reference = ''
    elif payment_method in ('gcash', 'maya'):
        if payment_reference:
            if len(payment_reference) < 4:
                flash(f'Please enter a valid {payment_method.upper()} reference number (at least 4 characters).', 'danger')
                return redirect(url_for('checkout'))
            dup_order = Order.query.filter(
                db.func.lower(Order.payment_reference) == payment_reference.lower(),
                Order.status != 'cancelled',
            ).first()
            dup_tx = WalletTransaction.query.filter(
                db.func.lower(WalletTransaction.reference_number) == payment_reference.lower(),
                WalletTransaction.status != 'rejected',
            ).first()
            if dup_order or dup_tx:
                flash('This payment reference number has already been used. Please enter a new reference number.', 'danger')
                return redirect(url_for('checkout'))
            payment_status = 'paid'
        else:
            payment_status = 'awaiting_payment'
            payment_reference = ''
    elif payment_method == 'cash':
        payment_status = 'pending'
        payment_reference = ''

    # Atomic conditional stock deduction sorted by item ID to prevent overselling and deadlocks
    for m_item, qty in sorted(menu_items_to_deduct, key=lambda pair: pair[0].id):
        updated = db.session.query(MenuItem).filter(
            MenuItem.id == m_item.id,
            MenuItem.available == True,
            MenuItem.stock >= qty,
        ).update(
            {MenuItem.stock: MenuItem.stock - qty},
            synchronize_session=False,
        )
        if updated == 0:
            db.session.rollback()
            fresh_item = MenuItem.query.get(m_item.id)
            rem = fresh_item.stock if (fresh_item and fresh_item.available) else 0
            flash(f'Sorry, "{m_item.name}" only has {rem} serving(s) left. Please review your cart.', 'danger')
            return redirect(url_for('checkout'))
        db.session.refresh(m_item)
        if not use_gateway_checkout and m_item.stock <= 5:
            notify_admins(
                f'Low Stock: {m_item.name}',
                f'"{m_item.name}" now has {m_item.stock} serving(s) left.',
                url_for('admin_menu'),
            )

    if payment_method == 'wallet':
        wallet_updated = db.session.query(User).filter(
            User.id == user.id,
            User.wallet_balance >= total,
        ).update(
            {User.wallet_balance: User.wallet_balance - total},
            synchronize_session=False,
        )
        if wallet_updated == 0:
            db.session.rollback()
            fresh_user = User.query.get(user.id)
            cur_bal = fresh_user.wallet_balance if fresh_user else 0.0
            flash(f'Insufficient balance! Need P{max(0.0, total - cur_bal):.2f} more.', 'danger')
            return redirect(url_for('wallet'))
        db.session.refresh(user)

    new_order = Order(
        user_id=user.id, order_type=order_type,
        total=total, payment_method=payment_method,
        payment_status=payment_status,
        payment_reference=payment_reference,
        status='pending', pickup_time=pickup_time,
        delivery_location=delivery_location if order_type == 'delivery' else '',
        special_instructions=special_instructions,
        cook_to_order=cook_to_order,
        created_at=datetime.utcnow().isoformat()
    )
    db.session.add(new_order)
    db.session.flush()
    for m_id, name, price, qty in order_items_to_create:
        db.session.add(OrderItem(order_id=new_order.id, menu_item_id=m_id,
                                  item_name=name, price=price, qty=qty))

    if use_gateway_checkout:
        xd_items = [
            {'name': name, 'quantity': qty, 'price': round(float(price), 2)}
            for _, name, price, qty in order_items_to_create
        ]
        inv_id, inv_url, xd_err = _create_xendit_invoice(
            external_id=f'cmdi-order-{new_order.id}-{secrets.token_hex(2)}',
            amount=total,
            payer_email=user.email,
            description=f'CMDI Canteen Order #{new_order.id}',
            method_choice=payment_method,
            success_url=url_for('xendit_success', kind='order', item_id=new_order.id, _external=True),
            cancel_url=url_for('xendit_cancel', kind='order', item_id=new_order.id, _external=True),
            items=xd_items,
        )
        if xd_err:
            db.session.rollback()
            flash(xd_err, 'danger')
            return redirect(url_for('checkout'))
        new_order.xendit_invoice_id = inv_id
        redirect_url = inv_url

        for m_item, _ in menu_items_to_deduct:
            if m_item.stock <= 5:
                notify_admins(
                    f'Low Stock: {m_item.name}',
                    f'"{m_item.name}" now has {m_item.stock} serving(s) left.',
                    url_for('admin_menu'),
                )
        db.session.commit()
        save_cart({})
        return redirect(redirect_url)

    service_label = 'Delivery' if order_type == 'delivery' else 'Takeout / Pickup'
    ref_note = f' via {payment_method.upper()} (Ref: {payment_reference})' if payment_reference else f' via {payment_method.upper()}'
    add_notification(
        user.id,
        f'Order #{new_order.id} Placed',
        f'Your {service_label} order totaling P{total:.2f}{ref_note} has been received.',
        url_for('orders'),
    )
    notify_admins(
        f'New Order #{new_order.id}',
        f'{user.name} placed a {service_label} order (P{total:.2f}{ref_note}).',
        url_for('admin_orders'),
    )
    db.session.commit()
    save_cart({})
    if payment_status == 'awaiting_payment':
        flash(f'Order #{new_order.id} placed! Scan the Canteen {payment_method.upper()} QR or send to the account number below, then submit your Reference Number.', 'info')
        return redirect(url_for('order_pay', order_id=new_order.id))
    flash(f'Order #{new_order.id} placed successfully!', 'success')
    return redirect(url_for('orders'))


@app.route('/orders/<int:order_id>/pay', methods=['GET', 'POST'])
@login_required
def order_pay(order_id):
    user = current_user()
    order = Order.query.filter_by(id=order_id, user_id=user.id).first()
    if not order:
        flash('Order not found.', 'danger')
        return redirect(url_for('orders'))
    if order.payment_method not in ('gcash', 'maya'):
        return redirect(url_for('orders'))

    active_gw = get_active_gateway()
    if order.payment_method in ('gcash', 'maya') and active_gw == 'xendit':
        if order.status == 'cancelled':
            flash('This order was cancelled.', 'warning')
            return redirect(url_for('orders'))
        if order.payment_status == 'paid':
            flash(f'Order #{order.id} is already paid.', 'info')
            return redirect(url_for('orders'))
        xd_items = [
            {'name': oi.item_name, 'quantity': oi.qty, 'price': round(float(oi.price), 2)}
            for oi in order.items
        ] or [{'name': f'CMDI Canteen Order #{order.id}', 'quantity': 1, 'price': round(float(order.total), 2)}]
        inv_id, inv_url, xd_err = _create_xendit_invoice(
            external_id=f'cmdi-order-{order.id}-{secrets.token_hex(2)}',
            amount=order.total,
            payer_email=user.email,
            description=f'CMDI Canteen Order #{order.id}',
            method_choice=order.payment_method,
            success_url=url_for('xendit_success', kind='order', item_id=order.id, _external=True),
            cancel_url=url_for('xendit_cancel', kind='order', item_id=order.id, _external=True),
            items=xd_items,
        )
        if xd_err:
            flash(xd_err, 'danger')
            return redirect(url_for('orders'))
        order.xendit_invoice_id = inv_id
        db.session.commit()
        return redirect(inv_url)

    setting = get_payment_settings().get(order.payment_method)
    if request.method == 'POST':
        if order.status == 'cancelled':
            flash('This order was cancelled.', 'warning')
            return redirect(url_for('orders'))
        if order.payment_status == 'paid':
            flash(f'Order #{order.id} is already paid.', 'info')
            return redirect(url_for('orders'))
        payment_reference = request.form.get('payment_reference', '').strip()
        if not payment_reference or len(payment_reference) < 4:
            flash(f'Please enter a valid {order.payment_method.upper()} reference number (at least 4 characters).', 'danger')
            return redirect(url_for('order_pay', order_id=order.id))
        dup_order = Order.query.filter(
            Order.id != order.id,
            db.func.lower(Order.payment_reference) == payment_reference.lower(),
            Order.status != 'cancelled',
        ).first()
        dup_tx = WalletTransaction.query.filter(
            db.func.lower(WalletTransaction.reference_number) == payment_reference.lower(),
            WalletTransaction.status != 'rejected',
        ).first()
        if dup_order or dup_tx:
            flash('This payment reference number has already been used. Please enter a new reference number.', 'danger')
            return redirect(url_for('order_pay', order_id=order.id))
        order.payment_reference = payment_reference
        order.payment_status = 'paid'
        notify_admins(
            f'Payment Received for Order #{order.id}',
            f'{user.name} paid Order #{order.id} (P{order.total:.2f}) via {order.payment_method.upper()} (Ref: {payment_reference}).',
            url_for('admin_orders'),
        )
        db.session.commit()
        flash(f'{order.payment_method.upper()} payment confirmed (Ref: {payment_reference}) for Order #{order.id}!', 'success')
        return redirect(url_for('orders'))
    return render_template('order_pay.html', order=order, setting=setting)


@app.route('/orders')
@login_required
def orders():
    user = current_user()
    tab = request.args.get('tab', 'active').strip().lower()
    if tab not in ('active', 'history'):
        tab = 'active'
    if tab == 'active':
        query = Order.query.filter_by(user_id=user.id).filter(Order.status.in_(['pending', 'preparing', 'ready']))
    else:
        query = Order.query.filter_by(user_id=user.id).filter(Order.status.in_(['completed', 'cancelled']))
    active_count = Order.query.filter_by(user_id=user.id).filter(Order.status.in_(['pending', 'preparing', 'ready'])).count()
    history_count = Order.query.filter_by(user_id=user.id).filter(Order.status.in_(['completed', 'cancelled'])).count()
    return render_template('orders.html',
                           orders=query.order_by(Order.created_at.desc()).all(),
                           active_tab=tab,
                           active_count=active_count,
                           history_count=history_count)


@app.route('/api/my-orders-status')
@login_required
def api_my_orders_status():
    user = current_user()
    rows = Order.query.filter_by(user_id=user.id).order_by(Order.id.desc()).limit(20).all()
    return jsonify({
        'orders': [
            {'id': o.id, 'status': o.status, 'payment_status': o.payment_status}
            for o in rows
        ]
    })


@app.route('/orders/cancel/<int:order_id>', methods=['POST'])
@login_required
def cancel_order(order_id):
    user = current_user()
    order = Order.query.filter_by(id=order_id, user_id=user.id).first()
    if not order:
        flash('Order not found.', 'danger')
        return redirect(url_for('orders'))
    if order.status != 'pending':
        flash('Only pending orders (before preparing) can be cancelled.', 'warning')
        return redirect(url_for('orders'))
    if order.payment_method == 'wallet' and order.payment_status == 'paid':
        user.wallet_balance += order.total
        order.payment_status = 'refunded'
        flash(f'Order #{order.id} cancelled. P{order.total:.2f} refunded.', 'success')
    else:
        flash(f'Order #{order.id} cancelled.', 'info')
    order.status = 'cancelled'
    restore_order_stock(order)
    notify_admins(
        f'Order #{order.id} Cancelled',
        f'{user.name} cancelled Order #{order.id}.',
        url_for('admin_orders'),
    )
    db.session.commit()
    return redirect(url_for('orders'))


# ---------------------------------------------------------------------------
# COOK-TO-ORDER REQUESTS
# ---------------------------------------------------------------------------

@app.route('/cook-to-order', methods=['GET', 'POST'])
@login_required
def cook_to_order():
    user = current_user()
    cook_cid = current_canteen_id()
    if request.method == 'POST':
        if not canteen_is_online():
            flash('This canteen is currently OFFLINE and not accepting requests. Please try again later.', 'warning')
            return redirect(url_for('cook_to_order'))
        dish_name = request.form.get('dish_name', '').strip()[:150]
        cooking_style = request.form.get('cooking_style', '').strip()
        try:
            servings = max(1, min(50, int(request.form.get('servings', 1))))
        except ValueError:
            servings = 1
        order_type = request.form.get('order_type', 'pickup').strip().lower()
        if order_type not in ('pickup', 'delivery'):
            order_type = 'pickup'
        delivery_location = request.form.get('delivery_location', '').strip()[:255]
        preferred_time = request.form.get('preferred_time', 'ASAP').strip()[:60] or 'ASAP'

        if not dish_name:
            flash('Please enter the dish or meal you want cooked.', 'danger')
            return redirect(url_for('cook_to_order'))
        if order_type == 'delivery' and not delivery_location:
            flash('Please enter your delivery location or room.', 'danger')
            return redirect(url_for('cook_to_order'))

        pr = CookToOrderRequest(
            user_id=user.id,
            dish_name=dish_name,
            servings=servings,
            cooking_style=cooking_style,
            order_type=order_type,
            delivery_location=delivery_location if order_type == 'delivery' else '',
            preferred_time=preferred_time,
            quoted_price=0.0,
            payment_method='wallet',
            payment_status='unpaid',
            status='requested',
            created_at=datetime.utcnow().isoformat(),
        )
        db.session.add(pr)
        db.session.flush()
        notify_admins(
            f'New Cook-to-Order Request #{pr.id}',
            f'{user.name} requested "{dish_name}" x{servings} ({preferred_time}).',
            url_for('admin_cook_to_order'),
        )
        db.session.commit()
        flash(f'Cook-to-Order Request #{pr.id} submitted! Wait for the kitchen price quote before paying.', 'success')
        return redirect(url_for('cook_to_order'))

    tab = request.args.get('tab', 'active').strip().lower()
    if tab not in ('active', 'history'):
        tab = 'active'
    active_statuses = ['requested', 'quoted', 'cooking', 'ready']
    history_statuses = ['completed', 'declined', 'cancelled']
    if tab == 'active':
        query = CookToOrderRequest.query.filter_by(user_id=user.id, canteen_id=cook_cid).filter(CookToOrderRequest.status.in_(active_statuses))
    else:
        query = CookToOrderRequest.query.filter_by(user_id=user.id, canteen_id=cook_cid).filter(CookToOrderRequest.status.in_(history_statuses))
    active_count = CookToOrderRequest.query.filter_by(user_id=user.id, canteen_id=cook_cid).filter(CookToOrderRequest.status.in_(active_statuses)).count()
    history_count = CookToOrderRequest.query.filter_by(user_id=user.id, canteen_id=cook_cid).filter(CookToOrderRequest.status.in_(history_statuses)).count()
    return render_template('cook_to_order.html',
                           requests_list=query.order_by(CookToOrderRequest.id.desc()).all(),
                           active_tab=tab,
                           active_count=active_count,
                           history_count=history_count,
                           payment_settings=get_payment_settings())


@app.route('/cook-to-order/<int:req_id>/pay', methods=['POST'])
@login_required
def cook_to_order_pay(req_id):
    user = current_user()
    pr = CookToOrderRequest.query.filter_by(id=req_id, user_id=user.id).first()
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('cook_to_order'))
    if pr.status in ('declined', 'cancelled'):
        flash('This Cook-to-Order request is no longer active.', 'warning')
        return redirect(url_for('cook_to_order'))
    if (pr.quoted_price or 0.0) <= 0:
        flash('Please wait for the canteen admin to set the price quote first.', 'warning')
        return redirect(url_for('cook_to_order'))
    if pr.payment_status == 'paid':
        flash(f'Cook-to-Order #{pr.id} is already paid.', 'info')
        return redirect(url_for('cook_to_order'))

    payment_method = request.form.get('payment_method', 'wallet').strip().lower()
    if payment_method not in ('wallet', 'gcash', 'maya', 'cash'):
        payment_method = 'wallet'
    payment_reference = request.form.get('payment_reference', '').strip()
    active_gw = get_active_gateway()
    amount = round(float(pr.quoted_price), 2)

    if payment_method == 'wallet':
        if user.wallet_balance < amount:
            flash(f'Insufficient wallet balance! Need P{amount - user.wallet_balance:.2f} more.', 'danger')
            return redirect(url_for('wallet'))
        pr_locked = db.session.query(CookToOrderRequest).filter(
            CookToOrderRequest.id == pr.id,
            CookToOrderRequest.user_id == user.id,
            CookToOrderRequest.payment_status != 'paid',
            CookToOrderRequest.status.notin_(['declined', 'cancelled']),
        ).update(
            {
                CookToOrderRequest.payment_method: 'wallet',
                CookToOrderRequest.payment_status: 'paid',
                CookToOrderRequest.payment_reference: '',
            },
            synchronize_session=False,
        )
        if pr_locked == 0:
            db.session.rollback()
            flash(f'Cook-to-Order #{pr.id} has already been paid or closed.', 'info')
            return redirect(url_for('cook_to_order'))
        wallet_updated = db.session.query(User).filter(
            User.id == user.id,
            User.wallet_balance >= amount,
        ).update(
            {User.wallet_balance: User.wallet_balance - amount},
            synchronize_session=False,
        )
        if wallet_updated == 0:
            db.session.rollback()
            fresh_user = User.query.get(user.id)
            cur_bal = fresh_user.wallet_balance if fresh_user else 0.0
            flash(f'Insufficient wallet balance! Need P{max(0.0, amount - cur_bal):.2f} more.', 'danger')
            return redirect(url_for('wallet'))
        db.session.refresh(pr)
        db.session.refresh(user)
        notify_admins(
            f'Cook-to-Order #{pr.id} Paid (Wallet)',
            f'{user.name} paid P{amount:.2f} via Wallet for Cook-to-Order #{pr.id} "{pr.dish_name}".',
            url_for('admin_cook_to_order'),
        )
        db.session.commit()
        flash(f'Cook-to-Order #{pr.id} paid via CMDI Wallet (P{amount:.2f})!', 'success')
        return redirect(url_for('cook_to_order'))

    if payment_method in ('gcash', 'maya') and active_gw == 'xendit':
        pr.payment_method = payment_method
        pr.payment_status = 'awaiting_payment'
        inv_id, inv_url, xd_err = _create_xendit_invoice(
            external_id=f'cmdi-custom-{pr.id}-{secrets.token_hex(2)}',
            amount=amount,
            payer_email=user.email,
            description=f'CMDI Cook-to-Order #{pr.id}: {pr.dish_name} x{pr.servings}',
            method_choice=payment_method,
            success_url=url_for('xendit_success', kind='cook_to_order', item_id=pr.id, _external=True),
            cancel_url=url_for('xendit_cancel', kind='cook_to_order', item_id=pr.id, _external=True),
            items=[{'name': f'Cook-to-Order: {pr.dish_name}', 'quantity': pr.servings, 'price': round(amount / max(1, pr.servings), 2)}],
        )
        if xd_err:
            db.session.rollback()
            flash(xd_err, 'danger')
            return redirect(url_for('cook_to_order'))
        pr.xendit_invoice_id = inv_id
        db.session.commit()
        return redirect(inv_url)

    if payment_method in ('gcash', 'maya'):
        if not payment_reference or len(payment_reference) < 4:
            flash(f'Please enter a valid {payment_method.upper()} reference number (at least 4 characters).', 'danger')
            return redirect(url_for('cook_to_order'))
        dup_order = Order.query.filter(
            db.func.lower(Order.payment_reference) == payment_reference.lower(),
            Order.status != 'cancelled',
        ).first()
        dup_tx = WalletTransaction.query.filter(
            db.func.lower(WalletTransaction.reference_number) == payment_reference.lower(),
            WalletTransaction.status != 'rejected',
        ).first()
        dup_custom = CookToOrderRequest.query.filter(
            CookToOrderRequest.id != pr.id,
            db.func.lower(CookToOrderRequest.payment_reference) == payment_reference.lower(),
            CookToOrderRequest.status.notin_(['cancelled', 'declined']),
        ).first()
        if dup_order or dup_tx or dup_custom:
            flash('This payment reference number has already been used. Please enter a new reference number.', 'danger')
            return redirect(url_for('cook_to_order'))
        pr.payment_method = payment_method
        pr.payment_reference = payment_reference
        pr.payment_status = 'paid'
        notify_admins(
            f'Cook-to-Order #{pr.id} Paid ({payment_method.upper()})',
            f'{user.name} paid P{amount:.2f} via {payment_method.upper()} (Ref: {payment_reference}) for "{pr.dish_name}".',
            url_for('admin_cook_to_order'),
        )
        db.session.commit()
        flash(f'Cook-to-Order #{pr.id} payment confirmed (Ref: {payment_reference})!', 'success')
        return redirect(url_for('cook_to_order'))

    pr.payment_method = 'cash'
    pr.payment_status = 'unpaid'
    notify_admins(
        f'Cook-to-Order #{pr.id} Confirmed (Cash)',
        f'{user.name} confirmed Cash on Pickup/Delivery for Cook-to-Order #{pr.id} "{pr.dish_name}" (P{amount:.2f}).',
        url_for('admin_cook_to_order'),
    )
    db.session.commit()
    flash(f'Cook-to-Order #{pr.id} set to Cash on Pickup / Delivery.', 'info')
    return redirect(url_for('cook_to_order'))


@app.route('/cook-to-order/<int:req_id>/cancel', methods=['POST'])
@login_required
def cook_to_order_cancel(req_id):
    user = current_user()
    pr = CookToOrderRequest.query.filter_by(id=req_id, user_id=user.id).first()
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('cook_to_order'))
    if pr.status not in ('requested', 'quoted'):
        flash('Only requested or quoted Cook-to-Order requests (before cooking) can be cancelled.', 'warning')
        return redirect(url_for('cook_to_order'))
    if pr.payment_method == 'wallet' and pr.payment_status == 'paid':
        user.wallet_balance += float(pr.quoted_price or 0.0)
        pr.payment_status = 'refunded'
        flash(f'Cook-to-Order #{pr.id} cancelled and P{pr.quoted_price:.2f} refunded to your wallet.', 'success')
    else:
        flash(f'Cook-to-Order #{pr.id} cancelled.', 'info')
    pr.status = 'cancelled'
    notify_admins(
        f'Cook-to-Order #{pr.id} Cancelled',
        f'{user.name} cancelled Cook-to-Order Request #{pr.id} "{pr.dish_name}".',
        url_for('admin_cook_to_order', tab='history'),
    )
    db.session.commit()
    return redirect(url_for('cook_to_order'))


# ---------------------------------------------------------------------------
# WALLET
# ---------------------------------------------------------------------------

@app.route('/wallet', methods=['GET', 'POST'])
@login_required
def wallet():
    user = current_user()
    if request.method == 'POST':
        try:
            amount = float(request.form.get('amount', 0))
        except ValueError:
            amount = 0.0
        raw_prov = (request.form.get('provider', 'GCash') or 'GCash').strip()
        prov_map = {
            'gcash': 'GCash',
            'maya': 'Maya',
            'cash': 'Cash',
        }
        provider = prov_map.get(raw_prov.lower(), 'GCash')
        reference_number = request.form.get('reference_number', '').strip()

        active_gw = get_active_gateway()
        if amount <= 0 or amount > 10000:
            flash('Please enter a valid amount between P1.00 and P10,000.00.', 'danger')
        elif provider in ('GCash', 'Maya') and active_gw == 'xendit':
            tx = WalletTransaction(
                user_id=user.id,
                amount=amount,
                provider=provider,
                reference_number=f'PM-PENDING-{secrets.token_hex(4).upper()}',
                xendit_invoice_id='',
                status='pending',
                created_at=datetime.utcnow().isoformat()
            )
            db.session.add(tx)
            db.session.flush()
            inv_id, inv_url, xd_err = _create_xendit_invoice(
                external_id=f'cmdi-wallet-{tx.id}-{secrets.token_hex(2)}',
                amount=amount,
                payer_email=user.email,
                description=f'CMDI Canteen Wallet Top-Up #{tx.id} ({provider})',
                method_choice=provider,
                success_url=url_for('xendit_success', kind='wallet', item_id=tx.id, _external=True),
                cancel_url=url_for('xendit_cancel', kind='wallet', item_id=tx.id, _external=True),
                items=[{'name': f'CMDI Canteen Wallet Top-Up ({provider})', 'quantity': 1, 'price': round(float(amount), 2)}],
            )
            if xd_err:
                db.session.rollback()
                flash(xd_err, 'danger')
            else:
                tx.xendit_invoice_id = inv_id
                db.session.commit()
                return redirect(inv_url)
        elif provider in ('GCash', 'Maya'):
            if not reference_number or len(reference_number) < 4:
                flash(f'Please enter a valid {provider} payment reference number (at least 4 characters).', 'danger')
            elif WalletTransaction.query.filter(
                db.func.lower(WalletTransaction.reference_number) == reference_number.lower(),
                WalletTransaction.status != 'rejected',
            ).first() or Order.query.filter(
                db.func.lower(Order.payment_reference) == reference_number.lower(),
                Order.status != 'cancelled',
            ).first():
                flash('This reference number has already been used. Please enter a new reference number.', 'danger')
            else:
                user.wallet_balance += amount
                db.session.add(WalletTransaction(
                    user_id=user.id,
                    amount=amount,
                    provider=provider,
                    reference_number=reference_number,
                    status='approved',
                    created_at=datetime.utcnow().isoformat()
                ))
                add_notification(
                    user.id,
                    f'Top-Up Credited (+P{amount:.2f})',
                    f'Your {provider} top-up (Ref: {reference_number}) was automatically credited to your wallet.',
                    url_for('wallet'),
                )
                notify_admins(
                    f'Wallet Top-Up (+P{amount:.2f})',
                    f'{user.name} topped up P{amount:.2f} via {provider} (Ref: {reference_number}).',
                    url_for('admin_topups', tab='history'),
                )
                db.session.commit()
                flash(f'Top-up of P{amount:.2f} via {provider} (Ref: {reference_number}) credited automatically to your wallet!', 'success')
        else:
            # Cash top-up: reference number is not required; wait for cashier/admin counter confirmation
            if reference_number and len(reference_number) < 4:
                flash('Receipt reference number must be at least 4 characters if provided.', 'danger')
            elif reference_number and WalletTransaction.query.filter(
                db.func.lower(WalletTransaction.reference_number) == reference_number.lower()
            ).first():
                flash('This reference number has already been used. Please leave it blank for Cash or use another.', 'danger')
            else:
                db_ref = reference_number if reference_number else f'CASH-{secrets.token_hex(4).upper()}'
                db.session.add(WalletTransaction(
                    user_id=user.id,
                    amount=amount,
                    provider='Cash',
                    reference_number=db_ref,
                    status='pending',
                    created_at=datetime.utcnow().isoformat()
                ))
                notify_admins(
                    'New Cash Top-Up Request',
                    f'{user.name} requested P{amount:.2f} via Cash (Counter).',
                    url_for('admin_topups'),
                )
                db.session.commit()
                flash(f'Cash top-up request for P{amount:.2f} submitted! Please pay at the canteen counter for approval.', 'info')
        return redirect(url_for('wallet'))
    transactions = WalletTransaction.query.filter_by(user_id=user.id).order_by(WalletTransaction.created_at.desc()).all()
    return render_template('wallet.html', transactions=transactions,
                           payment_settings=get_payment_settings())


# ---------------------------------------------------------------------------
# XENDIT CALLBACKS & WEBHOOK
# ---------------------------------------------------------------------------

@app.route('/xendit/success')
@login_required
def xendit_success():
    user = current_user()
    kind = request.args.get('kind', '').strip().lower()
    try:
        item_id = int(request.args.get('item_id', 0))
    except ValueError:
        item_id = 0

    inv_id = ''
    if kind == 'wallet' and item_id:
        tx = WalletTransaction.query.filter_by(id=item_id, user_id=user.id).first()
        if tx and tx.status == 'approved':
            flash(f'Top-up of P{tx.amount:.2f} via {tx.provider} is already credited!', 'success')
            return redirect(url_for('wallet'))
        inv_id = tx.xendit_invoice_id if tx else ''
    elif kind == 'order' and item_id:
        order = Order.query.filter_by(id=item_id, user_id=user.id).first()
        if order and order.payment_status == 'paid':
            flash(f'Order #{order.id} is paid and confirmed!', 'success')
            return redirect(url_for('orders'))
        inv_id = order.xendit_invoice_id if order else ''
    elif kind == 'cook_to_order' and item_id:
        pr = CookToOrderRequest.query.filter_by(id=item_id, user_id=user.id).first()
        if pr and pr.payment_status == 'paid':
            flash(f'Cook-to-Order Request #{pr.id} is paid and confirmed!', 'success')
            return redirect(url_for('cook_to_order'))
        inv_id = pr.xendit_invoice_id if pr else ''

    if not inv_id:
        flash('Xendit invoice not found.', 'warning')
        fallback = 'wallet' if kind == 'wallet' else ('cook_to_order' if kind == 'cook_to_order' else 'orders')
        return redirect(url_for(fallback))

    res, err = _xendit_request('GET', f'/v2/invoices/{inv_id}')
    if err or not res or 'id' not in res:
        flash(err or 'Unable to verify Xendit payment yet. Please refresh shortly.', 'warning')
        fallback = 'wallet' if kind == 'wallet' else ('cook_to_order' if kind == 'cook_to_order' else 'orders')
        return redirect(url_for(fallback))

    paid, fulfilled_kind, obj = _fulfill_xendit_invoice(res)
    if paid and fulfilled_kind == 'wallet':
        flash(f'Xendit {obj.provider} payment successful! +P{obj.amount:.2f} credited to your wallet.', 'success')
        return redirect(url_for('wallet'))
    if paid and fulfilled_kind == 'order':
        flash(f'Order #{obj.id} paid via Xendit {obj.payment_method.upper()}! Your meal is now queued.', 'success')
        return redirect(url_for('orders'))
    if paid and fulfilled_kind == 'cook_to_order':
        flash(f'Cook-to-Order Request #{obj.id} paid via Xendit {obj.payment_method.upper()}! The kitchen will cook it shortly.', 'success')
        return redirect(url_for('cook_to_order'))

    flash('Payment is still being processed by Xendit. Please refresh in a moment.', 'info')
    fallback = 'wallet' if kind == 'wallet' else ('cook_to_order' if kind == 'cook_to_order' else 'orders')
    return redirect(url_for(fallback))


@app.route('/xendit/cancel')
@login_required
def xendit_cancel():
    user = current_user()
    kind = request.args.get('kind', '').strip().lower()
    try:
        item_id = int(request.args.get('item_id', 0))
    except ValueError:
        item_id = 0

    if kind == 'wallet' and item_id:
        tx = WalletTransaction.query.filter_by(id=item_id, user_id=user.id).first()
        if tx and tx.status == 'pending' and tx.xendit_invoice_id:
            db.session.delete(tx)
            db.session.commit()
        flash('Xendit wallet top-up was cancelled.', 'info')
        return redirect(url_for('wallet'))

    if kind == 'order' and item_id:
        flash('Xendit payment was cancelled or failed. Click "Pay via Xendit" to retry or cancel the order.', 'warning')
        return redirect(url_for('orders'))
    if kind == 'cook_to_order' and item_id:
        flash('Xendit payment was cancelled or failed. You can retry paying from Cook-to-Order Requests.', 'warning')
        return redirect(url_for('cook_to_order'))

    return redirect(url_for('menu'))


@app.route('/xendit/webhook', methods=['POST'])
def xendit_webhook():
    cb_token = os.environ.get('XENDIT_CALLBACK_TOKEN', '').strip()
    if cb_token:
        req_token = request.headers.get('x-callback-token', '').strip()
        if not req_token or not hmac.compare_digest(cb_token, req_token):
            return jsonify({'error': 'Invalid callback token'}), 401
    try:
        payload = request.get_json(force=True, silent=False) or {}
    except Exception:
        return jsonify({'error': 'Invalid JSON'}), 400

    if isinstance(payload, dict) and payload.get('id'):
        _fulfill_xendit_invoice(payload)
    return jsonify({'received': True}), 200


# ---------------------------------------------------------------------------
# ADMIN ROUTES
# ---------------------------------------------------------------------------

@app.route('/admin')
@login_required
@admin_required
def admin_dashboard():
    cid = current_canteen_id()
    total_users = User.query.filter_by(role='user').count()
    total_items = MenuItem.query.filter_by(canteen_id=cid).count()
    total_orders = Order.query.filter_by(canteen_id=cid).count()
    pending_orders = Order.query.filter(Order.status.in_(['pending', 'preparing']), Order.canteen_id == cid).count()
    total_topups = WalletTransaction.query.filter_by(canteen_id=cid).count()
    pending_topups = WalletTransaction.query.filter_by(status='pending', canteen_id=cid).count()
    total_topup_amount = float(
        db.session.query(db.func.coalesce(db.func.sum(WalletTransaction.amount), 0.0))
        .filter(WalletTransaction.status == 'approved', WalletTransaction.canteen_id == cid).scalar() or 0.0
    )
    revenue = float(db.session.query(db.func.coalesce(db.func.sum(Order.total), 0.0)).filter(Order.status != 'cancelled', Order.canteen_id == cid).scalar() or 0.0)
    recent_orders = Order.query.filter(Order.status.in_(['pending', 'preparing', 'ready']), Order.canteen_id == cid).order_by(Order.created_at.desc()).limit(8).all()
    recent_topups = WalletTransaction.query.filter_by(status='pending', canteen_id=cid).order_by(WalletTransaction.created_at.desc()).limit(6).all()
    return render_template('admin_dashboard.html',
                           total_users=total_users, total_items=total_items,
                           total_orders=total_orders, pending_orders=pending_orders,
                           total_topups=total_topups, pending_topups=pending_topups,
                           total_topup_amount=total_topup_amount,
                           revenue=revenue, recent_orders=recent_orders,
                           recent_topups=recent_topups)


@app.route('/admin/topups')
@login_required
@admin_required
def admin_topups():
    cid = current_canteen_id()
    tab = request.args.get('tab', '').strip().lower()
    status_filter = request.args.get('status', 'all').strip().lower()
    if not tab:
        tab = 'history' if status_filter in ('approved', 'rejected') else 'pending'
    if tab not in ('pending', 'history'):
        tab = 'pending'

    if tab == 'pending':
        query = WalletTransaction.query.filter_by(status='pending')
        status_filter = 'pending'
    else:
        if status_filter in ('approved', 'rejected'):
            query = WalletTransaction.query.filter_by(status=status_filter)
        else:
            query = WalletTransaction.query.filter(WalletTransaction.status.in_(['approved', 'rejected']))
            status_filter = 'all'

    transactions = query.filter(WalletTransaction.canteen_id == cid).order_by(WalletTransaction.created_at.desc()).all()
    pending_count = WalletTransaction.query.filter_by(status='pending', canteen_id=cid).count()
    history_count = WalletTransaction.query.filter(
        WalletTransaction.status.in_(['approved', 'rejected']), WalletTransaction.canteen_id == cid).count()
    return render_template('admin_topups.html',
                           transactions=transactions,
                           active_tab=tab,
                           active_status=status_filter,
                           pending_count=pending_count,
                           history_count=history_count,
                           payment_settings=get_payment_settings())


@app.route('/admin/payment-settings', methods=['POST'])
@login_required
@admin_required
def admin_payment_settings():
    provider = request.form.get('provider', '').strip().lower()
    if provider not in ('gcash', 'maya'):
        flash('Invalid payment provider.', 'danger')
        return redirect(url_for('admin_topups'))
    setting = PaymentSetting.query.filter_by(provider=provider).first()
    if not setting:
        setting = PaymentSetting(provider=provider)
        db.session.add(setting)
    setting.account_name = request.form.get('account_name', '').strip() or 'CMDI Canteen'
    setting.account_number = request.form.get('account_number', '').strip()
    img = extract_uploaded_image(request)
    if img:
        setting.qr_image = img
    elif request.form.get('clear_qr') == '1':
        setting.qr_image = ''
    setting.updated_at = datetime.utcnow().isoformat()
    db.session.commit()
    flash(f'Saved {provider.upper()} QR & account details!', 'success')
    return redirect(request.referrer or url_for('admin_topups'))


@app.route('/admin/topups/approve/<int:tx_id>', methods=['POST'])
@login_required
@admin_required
def admin_topup_approve(tx_id):
    tx = WalletTransaction.query.get(tx_id)
    if not tx or tx.canteen_id not in (None, current_canteen_id()):
        flash('Top-up request not found.', 'danger')
    elif tx.status != 'pending':
        flash('This top-up request has already been processed.', 'warning')
    else:
        tx.status = 'approved'
        tx.user.wallet_balance += tx.amount
        add_notification(
            tx.user_id,
            f'Top-Up Approved (+P{tx.amount:.2f})',
            f'Your {tx.provider} top-up (Ref: {tx.reference_number}) was approved and credited to your wallet.',
            url_for('wallet'),
        )
        db.session.commit()
        flash(f'Approved top-up #{tx.id}. Added P{tx.amount:.2f} to {tx.user.name}\'s wallet (Ref: {tx.reference_number}).', 'success')
    return redirect(request.referrer or url_for('admin_topups'))


@app.route('/admin/topups/reject/<int:tx_id>', methods=['POST'])
@login_required
@admin_required
def admin_topup_reject(tx_id):
    tx = WalletTransaction.query.get(tx_id)
    if not tx or tx.canteen_id not in (None, current_canteen_id()):
        flash('Top-up request not found.', 'danger')
    elif tx.status != 'pending':
        flash('This top-up request has already been processed.', 'warning')
    else:
        tx.status = 'rejected'
        add_notification(
            tx.user_id,
            'Top-Up Request Rejected',
            f'Your {tx.provider} top-up request for P{tx.amount:.2f} (Ref: {tx.reference_number}) was rejected.',
            url_for('wallet'),
        )
        db.session.commit()
        flash(f'Rejected top-up #{tx.id} (Ref: {tx.reference_number}) for {tx.user.name}.', 'info')
    return redirect(request.referrer or url_for('admin_topups'))


@app.route('/admin/orders')
@login_required
@admin_required
def admin_orders():
    cid = current_canteen_id()
    tab = request.args.get('tab', '').strip().lower()
    status_filter = request.args.get('status', 'all').strip().lower()
    type_filter = request.args.get('type', 'all').strip().lower()
    if not tab:
        tab = 'history' if status_filter in ('completed', 'cancelled') else 'active'
    if tab not in ('active', 'history'):
        tab = 'active'

    if tab == 'active':
        query = Order.query.filter(Order.status.in_(['pending', 'preparing', 'ready']))
        if status_filter in ('pending', 'preparing', 'ready'):
            query = query.filter_by(status=status_filter)
        else:
            status_filter = 'all'
    else:
        query = Order.query.filter(Order.status.in_(['completed', 'cancelled']))
        if status_filter in ('completed', 'cancelled'):
            query = query.filter_by(status=status_filter)
        else:
            status_filter = 'all'

    if type_filter in ('pickup', 'delivery'):
        query = query.filter_by(order_type=type_filter)
    else:
        type_filter = 'all'

    active_count = Order.query.filter(Order.status.in_(['pending', 'preparing', 'ready']), Order.canteen_id == cid).count()
    history_count = Order.query.filter(Order.status.in_(['completed', 'cancelled']), Order.canteen_id == cid).count()
    order_list = query.filter(Order.canteen_id == cid).order_by(Order.created_at.desc()).all()
    return render_template('admin_orders.html',
                           orders=order_list,
                           active_tab=tab,
                           active_status=status_filter,
                           active_type=type_filter,
                           active_count=active_count,
                           history_count=history_count)


@app.route('/api/admin-orders-summary')
@login_required
@admin_required
def api_admin_orders_summary():
    cid = current_canteen_id()
    active = Order.query.filter(Order.status.in_(['pending', 'preparing', 'ready']), Order.canteen_id == cid).order_by(Order.id.desc()).all()
    pending_topups = WalletTransaction.query.filter_by(status='pending', canteen_id=cid).count()
    return jsonify({
        'active_count': len(active),
        'pending_topups': pending_topups,
        'snapshot': [{'id': o.id, 'status': o.status, 'payment_status': o.payment_status} for o in active],
    })


@app.route('/admin/orders/status/<int:order_id>', methods=['POST'])
@login_required
@admin_required
def admin_order_status(order_id):
    order = Order.query.get(order_id)
    if order and order.canteen_id not in (None, current_canteen_id()):
        order = None
    new_status = request.form.get('status')
    if order and new_status in ('pending', 'preparing', 'ready', 'completed', 'cancelled'):
        if new_status == 'cancelled' and order.status in ('ready', 'completed'):
            flash('Cannot cancel an order that is already Ready or Completed.', 'warning')
            return redirect(request.referrer or url_for('admin_orders'))
        if new_status == 'cancelled' and order.status != 'cancelled':
            restore_order_stock(order)
            if order.payment_method == 'wallet' and order.payment_status == 'paid':
                order.user.wallet_balance += order.total
                order.payment_status = 'refunded'
                flash(f'Order #{order.id} cancelled. P{order.total:.2f} refunded to {order.user.name}.', 'info')
        order.status = new_status
        status_messages = {
            'pending': ('Order Status: Pending', f'Order #{order.id} is pending confirmation.'),
            'preparing': (f'Order #{order.id} is Preparing', f'The kitchen is now preparing your Order #{order.id}.'),
            'ready': (f'Order #{order.id} is Ready!', f'Your Order #{order.id} is ready for {"delivery" if order.order_type == "delivery" else "pickup"}!'),
            'completed': (f'Order #{order.id} Completed', f'Your Order #{order.id} has been completed. Moved to Order History.'),
            'cancelled': (f'Order #{order.id} Cancelled', f'Your Order #{order.id} was cancelled by the canteen admin.'),
        }
        n_title, n_msg = status_messages[new_status]
        add_notification(order.user_id, n_title, n_msg, url_for('orders', tab='history' if new_status in ('completed', 'cancelled') else 'active'))
        db.session.commit()
        flash(f'Order #{order_id} marked as {new_status.upper()}.', 'success')
    return redirect(request.referrer or url_for('admin_orders'))


@app.route('/admin/orders/verify-payment/<int:order_id>', methods=['POST'])
@login_required
@admin_required
def admin_order_verify_payment(order_id):
    order = Order.query.get(order_id)
    if order and order.canteen_id not in (None, current_canteen_id()):
        order = None
    if not order:
        flash('Order not found.', 'danger')
    elif order.status == 'cancelled':
        flash('Cannot verify payment for a cancelled order.', 'warning')
    elif order.payment_status == 'paid':
        flash(f'Order #{order.id} is already marked as paid.', 'info')
    else:
        order.payment_status = 'paid'
        ref_txt = f' (Ref: {order.payment_reference})' if order.payment_reference else ''
        add_notification(
            order.user_id,
            f'Payment Verified for Order #{order.id}',
            f'Your {order.payment_method.upper()} payment of P{order.total:.2f}{ref_txt} has been verified.',
            url_for('orders'),
        )
        db.session.commit()
        flash(f'Verified payment for Order #{order.id}{ref_txt}.', 'success')
    return redirect(request.referrer or url_for('admin_orders'))


@app.route('/admin/orders/proof/<int:order_id>', methods=['POST'])
@login_required
@admin_required
def admin_order_proof(order_id):
    order = Order.query.get(order_id)
    if order and order.canteen_id not in (None, current_canteen_id()):
        order = None
    if not order:
        flash('Order not found.', 'danger')
        return redirect(url_for('admin_orders'))
    if order.status == 'cancelled':
        flash('Cannot attach proof of delivery to a cancelled order.', 'warning')
        return redirect(url_for('admin_orders'))
    if order.order_type != 'delivery':
        flash('Proof of delivery is only for Delivery orders.', 'warning')
        return redirect(request.referrer or url_for('admin_orders'))
    if order.status not in ('ready', 'completed'):
        flash('Mark the order as Ready before uploading proof of delivery.', 'warning')
        return redirect(request.referrer or url_for('admin_orders'))
    img_src = extract_uploaded_image(request)
    if not img_src:
        flash('Please upload a valid proof of delivery image (JPG, PNG, WEBP, GIF).', 'danger')
        return redirect(request.referrer or url_for('admin_orders'))
    note = request.form.get('proof_note', '').strip()[:255]
    order.proof_of_delivery = img_src
    order.proof_note = note
    order.delivered_at = datetime.utcnow().isoformat()
    if order.status in ('pending', 'preparing', 'ready'):
        order.status = 'completed'
    add_notification(
        order.user_id,
        f'Proof of Delivery Uploaded (#{order.id})',
        f'Order #{order.id} has been delivered{" (" + note + ")" if note else ""} with photo proof attached.',
        url_for('orders', tab='history'),
    )
    db.session.commit()
    flash(f'Proof of delivery saved for Order #{order.id}.', 'success')
    return redirect(request.referrer or url_for('admin_orders'))


@app.route('/admin/menu')
@login_required
@admin_required
def admin_menu():
    cid = current_canteen_id()
    items = MenuItem.query.filter_by(canteen_id=cid).order_by(MenuItem.category, MenuItem.name).all()
    categories = [c[0] for c in db.session.query(MenuItem.category).filter(MenuItem.canteen_id == cid).distinct().all()]
    return render_template('admin_menu.html', items=items, categories=categories)


@app.route('/admin/menu/add', methods=['POST'])
@login_required
@admin_required
def admin_menu_add():
    name = request.form.get('name', '').strip()[:120]
    description = request.form.get('description', '').strip()
    category = (request.form.get('category', 'General').strip() or 'General')[:50]
    image_src = extract_uploaded_image(request)
    prep_time = (request.form.get('prep_time', '15 mins').strip() or '15 mins')[:30]
    prep_status = request.form.get('prep_status', 'ready').strip().lower()
    if prep_status not in ('ready', 'cooking'):
        prep_status = 'ready'
    try:
        price = float(request.form.get('price', 0))
    except ValueError:
        price = 0.0
    try:
        stock = max(0, int(request.form.get('stock', 20)))
    except ValueError:
        stock = 20
    if not name or price <= 0:
        flash('Name and valid price are required.', 'danger')
        return redirect(url_for('admin_menu'))
    default_cat_img = {
        'meals': '/dish-photo/adobo.jpg',
        'snacks': '/dish-photo/spaghetti.jpg',
        'drinks': '/dish-photo/icedtea.jpg',
        'desserts': '/dish-photo/halohalo.jpg',
    }.get(category.lower(), '/dish-photo/adobo.jpg')
    db.session.add(MenuItem(name=name, description=description, price=price,
                             category=category, available=True, stock=stock,
                             prep_status=prep_status,
                             image_url=image_src or default_cat_img, prep_time=prep_time))
    db.session.commit()
    flash(f'Added "{name}" (Stock: {stock}) to the menu.', 'success')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/prep-status/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_prep_status(item_id):
    item = MenuItem.query.get(item_id)
    if item and item.canteen_id not in (None, current_canteen_id()):
        item = None
    if not item:
        flash('Menu item not found.', 'danger')
        return redirect(url_for('admin_menu'))
    new_ps = request.form.get('prep_status', '').strip().lower()
    if new_ps not in ('ready', 'cooking'):
        new_ps = 'cooking' if item.prep_status == 'ready' else 'ready'
    item.prep_status = new_ps
    db.session.commit()
    label = 'Ready Now (Express)' if new_ps == 'ready' else 'Still Cooking'
    flash(f'"{item.name}" marked as {label}.', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/stock/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_stock(item_id):
    item = MenuItem.query.get(item_id)
    if item and item.canteen_id not in (None, current_canteen_id()):
        item = None
    if not item:
        flash('Menu item not found.', 'danger')
        return redirect(url_for('admin_menu'))
    try:
        stock = max(0, int(request.form.get('stock', 0)))
    except ValueError:
        flash('Invalid stock quantity.', 'danger')
        return redirect(url_for('admin_menu'))
    item.stock = stock
    db.session.commit()
    flash(f'Updated stock for "{item.name}" to {stock}.', 'success')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/stock-bulk', methods=['POST'])
@login_required
@admin_required
def admin_menu_stock_bulk():
    cid = current_canteen_id()
    updated = 0
    for key, raw in request.form.items():
        if not key.startswith('stock_'):
            continue
        try:
            item_id = int(key[6:])
            stock = max(0, int(raw))
        except ValueError:
            continue
        item = MenuItem.query.get(item_id)
        if not item or item.canteen_id != cid:
            continue
        if item.stock != stock:
            item.stock = stock
            updated += 1
    db.session.commit()
    if updated:
        flash(f'Updated stock quantity for {updated} item(s).', 'success')
    else:
        flash('No stock changes to save.', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/image/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_image(item_id):
    item = MenuItem.query.get(item_id)
    if item and item.canteen_id not in (None, current_canteen_id()):
        item = None
    if not item:
        flash('Menu item not found.', 'danger')
        return redirect(url_for('admin_menu'))
    image_src = extract_uploaded_image(request)
    if not image_src:
        flash('Please upload a valid image (JPG, PNG, WEBP, GIF) or paste a valid image URL.', 'danger')
        return redirect(url_for('admin_menu'))
    item.image_url = image_src
    db.session.commit()
    flash(f'Updated image for "{item.name}".', 'success')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/toggle/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_toggle(item_id):
    item = MenuItem.query.get(item_id)
    if item and item.canteen_id not in (None, current_canteen_id()):
        item = None
    if item:
        status = request.form.get('status', '').strip().lower()
        if status == 'available':
            item.available = True
        elif status == 'unavailable':
            item.available = False
        else:
            item.available = not item.available
        db.session.commit()
        flash(f'"{item.name}" is now {"Available" if item.available else "Not Available"}.', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/menu/delete/<int:item_id>', methods=['POST'])
@login_required
@admin_required
def admin_menu_delete(item_id):
    item = MenuItem.query.get(item_id)
    if item and item.canteen_id not in (None, current_canteen_id()):
        item = None
    if item:
        OrderItem.query.filter_by(menu_item_id=item.id).update({'menu_item_id': None})
        db.session.delete(item)
        db.session.commit()
        flash(f'Deleted "{item.name}".', 'info')
    return redirect(url_for('admin_menu'))


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    tab = request.args.get('tab', 'students').strip().lower()
    if tab not in ('students', 'history'):
        tab = 'students'
    users = User.query.filter_by(role='user').order_by(User.name).all()
    latest_txs = {}
    for u in users:
        latest_tx = WalletTransaction.query.filter_by(user_id=u.id).order_by(WalletTransaction.id.desc()).first()
        latest_txs[u.id] = latest_tx
    history_txs = WalletTransaction.query.filter(
        WalletTransaction.status.in_(['approved', 'rejected']),
        WalletTransaction.canteen_id == current_canteen_id(),
    ).order_by(WalletTransaction.id.desc()).all()
    return render_template('admin_users.html',
                           users=users,
                           latest_txs=latest_txs,
                           history_txs=history_txs,
                           active_tab=tab,
                           history_count=len(history_txs))


@app.route('/admin/users/topup/<int:user_id>', methods=['POST'])
@login_required
@admin_required
def admin_user_topup(user_id):
    user = User.query.get(user_id)
    try:
        amount = float(request.form.get('amount', 0))
    except ValueError:
        amount = 0.0
    reference_number = request.form.get('reference_number', '').strip()
    if not user or amount <= 0 or amount > 10000:
        flash('Invalid user or amount.', 'danger')
    elif reference_number and len(reference_number) < 4:
        flash('Reference number must be at least 4 characters if provided.', 'danger')
    elif reference_number and WalletTransaction.query.filter(
        db.func.lower(WalletTransaction.reference_number) == reference_number.lower()
    ).first():
        flash('This reference number has already been used.', 'danger')
    else:
        db_ref = reference_number if reference_number else f'CASH-{secrets.token_hex(4).upper()}'
        user.wallet_balance += amount
        db.session.add(WalletTransaction(
            user_id=user.id,
            amount=amount,
            provider='Admin Counter',
            reference_number=db_ref,
            status='approved',
            created_at=datetime.utcnow().isoformat()
        ))
        ref_note = f' (Ref: {reference_number})' if reference_number else ' (Counter Cash)'
        add_notification(
            user.id,
            f'Wallet Credited (+P{amount:.2f})',
            f'Admin added P{amount:.2f} to your wallet{ref_note}.',
            url_for('wallet'),
        )
        db.session.commit()
        flash(f'Added P{amount:.2f} to {user.name}\'s wallet{ref_note}. Recorded in Top-Up History.', 'success')
    return redirect(url_for('admin_users'))


@app.route('/admin/cook-to-order')
@login_required
@admin_required
def admin_cook_to_order():
    cid = current_canteen_id()
    tab = request.args.get('tab', 'active').strip().lower()
    if tab not in ('active', 'history'):
        tab = 'active'
    active_statuses = ['requested', 'quoted', 'cooking', 'ready']
    history_statuses = ['completed', 'declined', 'cancelled']
    if tab == 'active':
        query = CookToOrderRequest.query.filter(CookToOrderRequest.status.in_(active_statuses), CookToOrderRequest.canteen_id == cid)
    else:
        query = CookToOrderRequest.query.filter(CookToOrderRequest.status.in_(history_statuses), CookToOrderRequest.canteen_id == cid)
    active_count = CookToOrderRequest.query.filter(CookToOrderRequest.status.in_(active_statuses), CookToOrderRequest.canteen_id == cid).count()
    history_count = CookToOrderRequest.query.filter(CookToOrderRequest.status.in_(history_statuses), CookToOrderRequest.canteen_id == cid).count()
    return render_template('admin_cook_to_order.html',
                           requests_list=query.order_by(CookToOrderRequest.id.desc()).all(),
                           active_tab=tab,
                           active_count=active_count,
                           history_count=history_count)


@app.route('/admin/cook-to-order/quote/<int:req_id>', methods=['POST'])
@login_required
@admin_required
def admin_cook_to_order_quote(req_id):
    pr = CookToOrderRequest.query.get(req_id)
    if pr and pr.canteen_id not in (None, current_canteen_id()):
        pr = None
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('admin_cook_to_order'))
    if pr.status in ('declined', 'cancelled', 'completed'):
        flash('Cannot quote a closed Cook-to-Order request.', 'warning')
        return redirect(url_for('admin_cook_to_order'))
    try:
        quoted_price = round(float(request.form.get('quoted_price', 0)), 2)
    except ValueError:
        quoted_price = 0.0
    if quoted_price <= 0:
        flash('Please enter a valid price quote greater than P0.00.', 'danger')
        return redirect(url_for('admin_cook_to_order'))
    admin_note = request.form.get('admin_note', '').strip()[:255]
    pr.quoted_price = quoted_price
    if admin_note:
        pr.admin_note = admin_note
    if pr.status == 'requested':
        pr.status = 'quoted'
    add_notification(
        pr.user_id,
        f'Cook-to-Order Quote Ready: P{quoted_price:.2f}',
        f'Kitchen quoted P{quoted_price:.2f} for "{pr.dish_name}" x{pr.servings}. Open Cook-to-Order to confirm & pay.',
        url_for('cook_to_order'),
    )
    db.session.commit()
    flash(f'Sent P{quoted_price:.2f} quote for Cook-to-Order #{pr.id}.', 'success')
    return redirect(url_for('admin_cook_to_order'))


@app.route('/admin/cook-to-order/status/<int:req_id>', methods=['POST'])
@login_required
@admin_required
def admin_cook_to_order_status(req_id):
    pr = CookToOrderRequest.query.get(req_id)
    if pr and pr.canteen_id not in (None, current_canteen_id()):
        pr = None
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('admin_cook_to_order'))
    new_status = request.form.get('status', '').strip().lower()
    admin_note = request.form.get('admin_note', '').strip()[:255]
    if admin_note:
        pr.admin_note = admin_note
    if new_status in ('requested', 'quoted', 'cooking', 'ready', 'completed', 'declined', 'cancelled'):
        if new_status in ('declined', 'cancelled') and pr.status in ('ready', 'completed'):
            flash('Cannot cancel or decline a Cook-to-Order request once it is already Ready or Completed.', 'warning')
            return redirect(request.referrer or url_for('admin_cook_to_order'))
        was_closed = pr.status in ('declined', 'cancelled')
        pr.status = new_status
        if new_status in ('declined', 'cancelled') and not was_closed:
            if pr.payment_method == 'wallet' and pr.payment_status == 'paid':
                pr.user.wallet_balance += float(pr.quoted_price or 0.0)
                pr.payment_status = 'refunded'
                add_notification(
                    pr.user_id,
                    f'Cook-to-Order #{pr.id} {new_status.capitalize()} (Refunded)',
                    f'Your Cook-to-Order request "{pr.dish_name}" was {new_status} and P{pr.quoted_price:.2f} was refunded to your wallet.',
                    url_for('cook_to_order', tab='history'),
                )
            else:
                add_notification(
                    pr.user_id,
                    f'Cook-to-Order #{pr.id} {new_status.capitalize()}',
                    f'Your Cook-to-Order request "{pr.dish_name}" was {new_status}. {pr.admin_note or ""}'.strip(),
                    url_for('cook_to_order', tab='history'),
                )
        elif new_status == 'cooking':
            add_notification(
                pr.user_id,
                f'Cook-to-Order #{pr.id} Now Cooking!',
                f'The canteen kitchen is now cooking "{pr.dish_name}" x{pr.servings}.',
                url_for('cook_to_order'),
            )
        elif new_status == 'ready':
            add_notification(
                pr.user_id,
                f'Cook-to-Order #{pr.id} is Ready!',
                f'Your freshly cooked "{pr.dish_name}" is ready for pickup / delivery!',
                url_for('cook_to_order'),
            )
        elif new_status == 'completed':
            if pr.payment_status != 'paid':
                pr.payment_status = 'paid'
            add_notification(
                pr.user_id,
                f'Cook-to-Order #{pr.id} Completed',
                f'Cook-to-Order #{pr.id} "{pr.dish_name}" has been completed.',
                url_for('cook_to_order', tab='history'),
            )
        db.session.commit()
        flash(f'Cook-to-Order #{pr.id} marked as {new_status.upper()}.', 'success')
    return redirect(request.referrer or url_for('admin_cook_to_order'))


@app.route('/admin/cook-to-order/verify-payment/<int:req_id>', methods=['POST'])
@login_required
@admin_required
def admin_cook_to_order_verify_payment(req_id):
    pr = CookToOrderRequest.query.get(req_id)
    if pr and pr.canteen_id not in (None, current_canteen_id()):
        pr = None
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('admin_cook_to_order'))
    if pr.status in ('declined', 'cancelled'):
        flash('Cannot verify payment for a closed Cook-to-Order request.', 'warning')
        return redirect(url_for('admin_cook_to_order'))
    pr.payment_status = 'paid'
    add_notification(
        pr.user_id,
        f'Cook-to-Order #{pr.id} Payment Verified',
        f'Payment of P{pr.quoted_price:.2f} for "{pr.dish_name}" was confirmed by Canteen Staff.',
        url_for('cook_to_order'),
    )
    db.session.commit()
    flash(f'Verified payment for Cook-to-Order #{pr.id}.', 'success')
    return redirect(request.referrer or url_for('admin_cook_to_order'))


@app.route('/admin/cook-to-order/proof/<int:req_id>', methods=['POST'])
@login_required
@admin_required
def admin_cook_to_order_proof(req_id):
    pr = CookToOrderRequest.query.get(req_id)
    if pr and pr.canteen_id not in (None, current_canteen_id()):
        pr = None
    if not pr:
        flash('Cook-to-Order request not found.', 'danger')
        return redirect(url_for('admin_cook_to_order'))
    if pr.status in ('declined', 'cancelled'):
        flash('Cannot attach proof of delivery to a closed Cook-to-Order request.', 'warning')
        return redirect(url_for('admin_cook_to_order'))
    if pr.order_type != 'delivery':
        flash('Proof of delivery is only for Delivery requests.', 'warning')
        return redirect(request.referrer or url_for('admin_cook_to_order'))
    if pr.status not in ('ready', 'completed'):
        flash('Mark the request as Ready before uploading proof of delivery.', 'warning')
        return redirect(request.referrer or url_for('admin_cook_to_order'))
    img_src = extract_uploaded_image(request)
    if not img_src:
        flash('Please upload a valid proof of delivery image (JPG, PNG, WEBP, GIF).', 'danger')
        return redirect(request.referrer or url_for('admin_cook_to_order'))
    note = request.form.get('proof_note', '').strip()[:255]
    pr.proof_of_delivery = img_src
    pr.proof_note = note
    pr.delivered_at = datetime.utcnow().isoformat()
    if pr.status in ('requested', 'quoted', 'cooking', 'ready'):
        pr.status = 'completed'
        if pr.payment_status != 'paid':
            pr.payment_status = 'paid'
    add_notification(
        pr.user_id,
        f'Cook-to-Order #{pr.id} Proof of Delivery Uploaded',
        f'Custom meal "{pr.dish_name}" has been delivered{" (" + note + ")" if note else ""} with photo proof.',
        url_for('cook_to_order', tab='history'),
    )
    db.session.commit()
    flash(f'Proof of delivery saved for Cook-to-Order #{pr.id}.', 'success')
    return redirect(request.referrer or url_for('admin_cook_to_order'))


@app.route('/admin/qr')
@login_required
@admin_required
def admin_qr():
    default_url = request.url_root.rstrip('/')
    return render_template('qr_poster.html', default_url=default_url)


@app.route('/admin/canteen/rename', methods=['POST'])
@login_required
@admin_required
def admin_canteen_rename():
    cn = Canteen.query.get(current_canteen_id())
    name = ' '.join(request.form.get('name', '').split())[:40]
    if not cn:
        flash('Canteen not found.', 'danger')
    elif len(name) < 2:
        flash('Canteen name must be at least 2 characters.', 'danger')
    elif Canteen.query.filter(db.func.lower(Canteen.name) == name.lower(), Canteen.id != cn.id).first():
        flash('Another canteen already uses that name.', 'danger')
    else:
        old = cn.name
        cn.name = name
        db.session.commit()
        flash(f'Canteen renamed from "{old}" to "{name}".', 'success')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/canteen/online', methods=['POST'])
@login_required
@admin_required
def admin_canteen_online():
    cn = Canteen.query.get(current_canteen_id())
    if cn:
        cn.is_online = request.form.get('online') == '1'
        db.session.commit()
        if cn.is_online:
            flash(f'{cn.name} is now ONLINE and accepting orders.', 'success')
        else:
            flash(f'{cn.name} is now OFFLINE. Customers can browse but cannot place orders.', 'warning')
    return redirect(url_for('admin_dashboard'))


@app.route('/admin/maintenance', methods=['POST'])
@login_required
@admin_required
def admin_maintenance():
    action = request.form.get('action', '').strip().lower()
    if action == 'cleanup_logs':
        now_iso = datetime.utcnow().isoformat()
        removed_codes = PasswordResetCode.query.filter(
            db.or_(PasswordResetCode.used == True, PasswordResetCode.expires_at < now_iso)
        ).delete(synchronize_session=False)
        removed_notifs = Notification.query.filter_by(is_read=True).delete(synchronize_session=False)
        db.session.commit()
        flash(
            f'Database logs cleaned: {removed_codes} expired reset code(s) and {removed_notifs} read notification(s) removed.',
            'success',
        )
    elif action == 'repair_photos':
        default_map = {
            'chicken adobo rice bowl': '/dish-photo/adobo.jpg',
            'sizzling pork sisig with rice': '/dish-photo/sisig.jpg',
            'beef caldereta rice bowl': '/dish-photo/caldereta.jpg',
            'crispy lechon kawali': '/dish-photo/lechon.jpg',
            'sinigang na baboy soup': '/dish-photo/sinigang.jpg',
            'crispy veggie lumpia (5pcs)': '/dish-photo/lumpia.jpg',
            'filipino sweet spaghetti': '/dish-photo/spaghetti.jpg',
            'cheesy burger with fries': '/dish-photo/burger.jpg',
            'clubhouse sandwich': '/dish-photo/clubhouse.jpg',
            'signature house iced tea (16oz)': '/dish-photo/icedtea.jpg',
            'fresh calamansi juice (16oz)': '/dish-photo/calamansi.jpg',
            'iced caramel macchiato': '/dish-photo/macchiato.jpg',
            'bottled spring water (500ml)': '/dish-photo/water.jpg',
            'special halo-halo supreme': '/dish-photo/halohalo.jpg',
            'creamy leche flan slice': '/dish-photo/lecheflan.jpg',
            'crispy banana turon (3pcs)': '/dish-photo/turon.jpg',
        }
        cat_map = {
            'meals': '/dish-photo/adobo.jpg',
            'snacks': '/dish-photo/spaghetti.jpg',
            'drinks': '/dish-photo/icedtea.jpg',
            'desserts': '/dish-photo/halohalo.jpg',
        }
        updated = 0
        for item in MenuItem.query.filter_by(canteen_id=current_canteen_id()).all():
            target = default_map.get((item.name or '').strip().lower())
            if target:
                if item.image_url != target:
                    item.image_url = target
                    updated += 1
            elif not is_image_src(item.image_url):
                item.image_url = cat_map.get((item.category or '').strip().lower(), '/dish-photo/adobo.jpg')
                updated += 1
        db.session.commit()
        flash(f'Repaired {updated} dish image(s) to official server photos.', 'success')
    elif action == 'clear_transactions':
        # Only clears THIS canteen's records. Student wallets, accounts and the other canteen are untouched.
        cid = current_canteen_id()
        order_ids = [o.id for o in Order.query.filter_by(canteen_id=cid).all()]
        if order_ids:
            OrderItem.query.filter(OrderItem.order_id.in_(order_ids)).delete(synchronize_session=False)
        Order.query.filter_by(canteen_id=cid).delete(synchronize_session=False)
        CookToOrderRequest.query.filter_by(canteen_id=cid).delete(synchronize_session=False)
        WalletTransaction.query.filter_by(canteen_id=cid).delete(synchronize_session=False)
        for item in MenuItem.query.filter_by(canteen_id=cid).all():
            item.stock = 20
            item.available = True
        db.session.commit()
        flash(
            'Transaction records of this canteen cleared (orders, cook-to-order requests, top-up history); menu stock restored to 20.',
            'success',
        )
    else:
        flash('Unknown maintenance action.', 'warning')
    return redirect(url_for('admin_dashboard'))


# ---------------------------------------------------------------------------
# NOTIFICATIONS
# ---------------------------------------------------------------------------

@app.route('/api/notifications')
@login_required
def api_notifications():
    user = current_user()
    items = Notification.query.filter_by(user_id=user.id).order_by(Notification.id.desc()).limit(10).all()
    unread_count = Notification.query.filter_by(user_id=user.id, is_read=False).count()
    return jsonify({
        'unread_count': unread_count,
        'items': [
            {
                'id': n.id,
                'title': n.title,
                'message': n.message,
                'link': n.link or url_for('index'),
                'is_read': n.is_read,
                'created_at': n.created_at[:16].replace('T', ' '),
            }
            for n in items
        ],
    })


@app.route('/notifications/read/<int:notif_id>')
@login_required
def read_notification(notif_id):
    user = current_user()
    notif = Notification.query.filter_by(id=notif_id, user_id=user.id).first()
    if notif:
        notif.is_read = True
        db.session.commit()
        if notif.link and notif.link.startswith('/'):
            return redirect(notif.link)
    return redirect(url_for('admin_dashboard' if user.role == 'admin' else 'menu'))


@app.route('/notifications/read-all', methods=['POST'])
@login_required
def read_all_notifications():
    user = current_user()
    Notification.query.filter_by(user_id=user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return redirect(request.referrer or url_for('admin_dashboard' if user.role == 'admin' else 'menu'))


if __name__ == '__main__':
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
