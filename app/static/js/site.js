// Small enhancements only: every page and form works without this file.
const menuBtn = document.querySelector('.menu-btn');
menuBtn?.addEventListener('click', () => {
  const open = menuBtn.getAttribute('aria-expanded') !== 'true';
  menuBtn.setAttribute('aria-expanded', open);
  document.getElementById('menu').classList.toggle('open', open);
});

const tabs = [...document.querySelectorAll('[data-tab]')];
if (tabs.length) {
  tabs[0].parentElement.hidden = false;
  const choose = (tab) => {
    for (const t of tabs) {
      t.setAttribute('aria-selected', t === tab);
      t.tabIndex = t === tab ? 0 : -1;
    }
    document.querySelectorAll('[data-for]').forEach((el) => { el.hidden = el.dataset.for !== tab.dataset.tab; });
  };
  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => choose(tab));
    tab.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      const next = tabs[(i + 1) % tabs.length];
      choose(next);
      next.focus();
    });
  });
}

document.querySelectorAll('.reveal').forEach((button) => {
  const input = button.previousElementSibling;
  button.hidden = false;
  button.addEventListener('click', () => {
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    button.textContent = show ? 'Hide' : 'Show';
  });
});

document.addEventListener('submit', (e) => {
  const question = e.target.dataset.confirm;
  if (question && !window.confirm(question)) e.preventDefault();
});

// Warn before losing edits to an event.
const editor = document.querySelector('[data-unsaved]');
if (editor) {
  let dirty = false;
  editor.addEventListener('input', () => { dirty = true; });
  editor.addEventListener('submit', () => { dirty = false; });
  window.addEventListener('beforeunload', (e) => { if (dirty) e.preventDefault(); });
}

// Gallery: queue several photos, each with its own description, and send them one at a time.
const galleryForm = document.getElementById('gallery-form');
if (galleryForm) {
  const picker = document.getElementById('gallery-file');
  const drop = galleryForm.querySelector('.drop');
  const queue = document.getElementById('queue');
  const send = document.getElementById('gallery-send');
  const same = document.getElementById('same');
  const refresh = () => { send.disabled = !waiting.size; same.hidden = waiting.size < 2; };
  const event = document.getElementById('event-id');
  let nextId = 0;
  const waiting = new Map();
  galleryForm.querySelector('.no-js').remove();
  picker.multiple = true;
  picker.required = false;
  send.disabled = true;

  const field = (id, label, name, max, required) => {
    const wrap = document.createElement('div');
    const l = document.createElement('label');
    const i = document.createElement('input');
    i.value = same.querySelector(`[data-same="${name}"]`).value;
    l.textContent = label;
    l.htmlFor = i.id = `${name}-${id}`;
    i.dataset.field = name;
    i.maxLength = max;
    i.required = required;
    wrap.append(l, i);
    return wrap;
  };
  const add = (files) => {
    for (const file of files) {
      const id = nextId++;
      const row = document.createElement('div');
      const img = document.createElement('img');
      const status = document.createElement('p');
      const remove = document.createElement('button');
      row.className = 'queued';
      img.alt = '';
      const reader = new FileReader();
      reader.onload = () => { img.src = reader.result; };
      if (file.type.startsWith('image/')) reader.readAsDataURL(file);
      status.className = 'hint';
      status.textContent = file.name;
      remove.type = 'button';
      remove.className = 'btn btn-small btn-quiet';
      remove.textContent = 'Remove';
      remove.onclick = () => { waiting.delete(id); row.remove(); refresh(); };
      row.append(img, field(id, 'Describe the photo', 'alt_text', 250, true), field(id, 'Caption (optional)', 'caption', 300, false), remove, status);
      queue.append(row);
      waiting.set(id, { file, row, status });
    }
    refresh();
  };
  // One description or caption for every photo that hasn't been given its own.
  same.addEventListener('input', (e) => {
    queue.querySelectorAll(`[data-field="${e.target.dataset.same}"]`).forEach((i) => { if (!i.dataset.own) i.value = e.target.value; });
  });
  queue.addEventListener('input', (e) => { e.target.dataset.own = e.target.value ? '1' : ''; });
  picker.addEventListener('change', () => { add(picker.files); picker.value = ''; });
  for (const type of ['dragover', 'dragleave', 'drop']) {
    drop.addEventListener(type, (e) => {
      e.preventDefault();
      drop.classList.toggle('over', type === 'dragover');
      if (type === 'drop') add(e.dataTransfer.files);
    });
  }
  galleryForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    send.disabled = true;
    for (const [id, item] of [...waiting]) {
      const body = new FormData();
      body.set('csrf_token', galleryForm.elements.csrf_token.value);
      body.set('kind', 'gallery');
      if (event) body.set('event_id', event.value);
      body.set('file', item.file);
      item.row.querySelectorAll('[data-field]').forEach((i) => body.set(i.dataset.field, i.value));
      item.status.textContent = 'Uploading…';
      try {
        const r = await fetch(galleryForm.action, { method: 'POST', body, headers: { accept: 'application/json' } });
        if (r.ok) { waiting.delete(id); item.row.remove(); } else {
          item.status.textContent = (await r.json()).error || 'That upload failed.';
          item.status.className = 'error';
        }
      } catch {
        item.status.textContent = 'The connection dropped. Try again.';
        item.status.className = 'error';
      }
    }
    if (waiting.size) refresh(); else if (event) window.location = galleryForm.dataset.done + event.value; else window.location.reload();
  });
}

const grid = document.getElementById('photo-grid');
if (grid) {
  let held = null;
  let before = '';
  const order = () => [...grid.children].map((c) => c.dataset.id).join(',');
  grid.addEventListener('dragstart', (e) => {
    if (e.target.closest('input')) return;
    held = e.target.closest('.photo');
    before = order();
    held.classList.add('held');
  });
  grid.addEventListener('dragover', (e) => {
    const over = e.target.closest('.photo');
    if (!held) return;
    e.preventDefault();
    if (!over || over === held) return;
    const box = over.getBoundingClientRect();
    grid.insertBefore(held, e.clientX > box.left + box.width / 2 ? over.nextSibling : over);
  });
  grid.addEventListener('drop', (e) => e.preventDefault());
  grid.addEventListener('dragend', async () => {
    held?.classList.remove('held');
    held = null;
    if (order() === before) return;
    const body = new FormData();
    body.set('csrf_token', grid.dataset.csrf);
    body.set('ids', order());
    const status = document.getElementById('order-status');
    try {
      const r = await fetch(grid.dataset.url, { method: 'POST', body, headers: { accept: 'application/json' } });
      status.textContent = r.ok ? 'New order saved.' : (await r.json()).error;
    } catch { status.textContent = 'The new order was not saved. Refresh and try again.'; }
  });
}

const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// Rows on a curve: each item learns how far it is from the middle (--d), and site.css turns it to match.
document.querySelectorAll('[data-depth]').forEach((row) => {
  const items = [...row.children];
  const faces = items.map((item) => item.firstElementChild);
  let spots = [];
  const nav = row.parentElement.querySelector('.slide-nav');
  const count = nav?.querySelector('[data-count]');
  let current = 0;
  let queued = false;
  const place = () => {
    queued = false;
    const middle = row.scrollLeft + spots.row / 2;
    let nearest = Infinity;
    items.forEach((item, i) => {
      const d = Math.max(-2.5, Math.min(2.5, (spots[i] - middle) / spots.item));
      faces[i].style.setProperty('--d', d.toFixed(3));
      faces[i].style.setProperty('--away', Math.abs(d).toFixed(3));
      item.style.zIndex = 10 - Math.round(Math.abs(d) * 3);
      if (Math.abs(d) < nearest) { nearest = Math.abs(d); current = i; }
    });
    const text = `${current + 1} of ${items.length}`;
    if (count && count.textContent !== text) count.textContent = text;
  };
  const show = (i, behavior) => row.scrollTo({ left: items[i].offsetLeft + items[i].offsetWidth / 2 - row.clientWidth / 2, behavior });
  if (row.dataset.start) show(Math.min(Number(row.dataset.start), items.length - 1), 'instant');
  row.addEventListener('scroll', () => { if (!queued) { queued = true; requestAnimationFrame(place); } }, { passive: true });
  new ResizeObserver(() => {  // sizes only change here, so scrolling never has to measure the page
    spots = items.map((item) => item.offsetLeft + item.offsetWidth / 2);
    spots.item = items[0].offsetWidth;
    spots.row = row.clientWidth;
    place();
  }).observe(row);
  if (!nav) return;
  nav.hidden = false;
  nav.addEventListener('click', (e) => {
    const step = Number(e.target.dataset.slide);
    if (step) show((current + step + items.length) % items.length, calm ? 'instant' : 'smooth');
  });
});

if (!calm && window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
  const units = { '--rx': 'deg', '--ry': 'deg', '--lift': 'px', '--px': '', '--py': '' };
  const moving = new Map();  // element: where each value is now, and where it is heading
  const hero = document.querySelector('[data-parallax]');
  const layers = hero ? hero.querySelectorAll('.hero-img, .hero-text') : [];
  let tilted = null;
  let box = null;
  const rests = new Map();
  let last = null;
  let before = 0;
  const head = (el, goal, done) => {
    const state = moving.get(el) ?? { now: {} };
    for (const name in goal) state.now[name] ??= parseFloat(getComputedStyle(el).getPropertyValue(name)) || 0;
    moving.set(el, Object.assign(state, { goal, done }));
  };
  const aim = ({ target, clientX, clientY }) => {
    const el = target.closest?.('.card, .album, .topic, .stand') ?? null;
    if (el !== tilted) {
      if (tilted) {
        const old = tilted;
        head(old, { '--rx': 0, '--ry': rests.get(old), '--lift': 0 }, () => {
          old.classList.remove('tilt');
          for (const name in units) old.style.removeProperty(name);
        });
      }
      tilted = el;
      if (el) {
        const seen = el.getBoundingClientRect();
        box = { left: seen.left + window.scrollX, top: seen.top + window.scrollY, width: seen.width, height: seen.height };
        if (!rests.has(el)) rests.set(el, parseFloat(getComputedStyle(el).getPropertyValue('--ry')) || 0);  // the event poster rests at an angle
        el.classList.add('tilt');
      }
    }
    if (el) {
      const x = Math.max(0, Math.min(1, (clientX + window.scrollX - box.left) / box.width));
      const y = Math.max(0, Math.min(1, (clientY + window.scrollY - box.top) / box.height));
      const goal = { '--rx': (0.5 - y) * 11, '--ry': (x - 0.5) * 13, '--lift': el.classList.contains('stand') ? 0 : -8 };
      head(el, goal);
    }
    if (hero?.contains(target)) {
      layers.forEach((layer) => head(layer, { '--px': clientX / window.innerWidth * 2 - 1, '--py': clientY / window.innerHeight * 2 - 1 }));
    }
  };
  // One update per frame, however often the pointer reports. It stops once everything has settled.
  const frame = (time) => {
    if (last) aim(last);
    last = null;
    const step = 1 - Math.exp(-Math.min(50, time - before) / 70);
    before = time;
    for (const [el, { now, goal, done }] of moving) {
      let settled = true;
      for (const name in goal) {
        const gap = goal[name] - now[name];
        const near = Math.abs(gap) < (units[name] ? 0.05 : 0.004);
        now[name] = near ? goal[name] : now[name] + gap * step;
        settled &&= near;
        el.style.setProperty(name, now[name].toFixed(units[name] ? 2 : 3) + units[name]);
      }
      if (settled) { moving.delete(el); done?.(); }
    }
    if (moving.size || last) requestAnimationFrame(frame);
    else before = 0;
  };
  document.addEventListener('pointermove', (e) => {
    const idle = !last && !moving.size;
    last = e;
    if (idle) { before = performance.now() - 8; requestAnimationFrame(frame); }
  }, { passive: true });
}

// Opens gallery photos in a full-screen viewer. Without this script the links open the photo itself.
document.querySelectorAll('[data-lightbox]').forEach((gallery) => {
  const photos = [...gallery.querySelectorAll('figure')];
  const viewer = document.createElement('dialog');
  viewer.className = 'viewer';
  viewer.setAttribute('aria-label', 'Photo viewer');
  viewer.innerHTML = '<div class="viewer-top"><span aria-live="polite"></span><button type="button" class="btn btn-small btn-glass" data-close>Close</button></div><div class="viewer-stage"></div><div class="viewer-end"><button type="button" class="btn btn-small btn-glass" data-go="-1">Previous</button><p></p><button type="button" class="btn btn-small btn-glass" data-go="1">Next</button></div>';
  document.body.append(viewer);
  let current = 0;
  const show = (i, from) => {
    current = (i + photos.length) % photos.length;
    const thumb = photos[current].querySelector('img');
    const img = new Image(thumb.getAttribute('width'), thumb.getAttribute('height'));
    img.src = photos[current].querySelector('a').href;
    img.alt = thumb.alt;
    if (from) img.className = from;
    viewer.querySelector('.viewer-stage').replaceChildren(img);
    viewer.querySelector('.viewer-top span').textContent = `Photo ${current + 1} of ${photos.length}`;
    viewer.querySelector('.viewer-end p').textContent = photos[current].querySelector('figcaption')?.textContent ?? '';
  };
  const go = (step) => { if (photos.length > 1) show(current + step, step > 0 ? 'from-right' : 'from-left'); };
  if (photos.length < 2) viewer.querySelectorAll('[data-go]').forEach((b) => { b.hidden = true; });
  photos.forEach((figure, i) => figure.querySelector('a').addEventListener('click', (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    show(i);
    viewer.showModal();
  }));
  viewer.addEventListener('click', (e) => {
    if (e.target.dataset.go) go(Number(e.target.dataset.go));
    else if ('close' in e.target.dataset || e.target.className === 'viewer-stage') viewer.close();
  });
  viewer.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') go(-1);
    if (e.key === 'ArrowRight') go(1);
  });
  let startX = null;
  viewer.addEventListener('touchstart', (e) => { startX = e.touches.length === 1 ? e.touches[0].clientX : null; }, { passive: true });
  viewer.addEventListener('touchend', (e) => {
    const moved = startX === null ? 0 : e.changedTouches[0].clientX - startX;
    if (Math.abs(moved) > 50) go(moved < 0 ? 1 : -1);
  });
});

document.querySelectorAll('[data-share]').forEach((button) => {
  button.hidden = false;
  button.addEventListener('click', async () => {
    const { share: url, title } = button.dataset;
    try {
      if (navigator.share) await navigator.share({ title, url });
      else { await navigator.clipboard.writeText(url); button.textContent = 'Link copied'; }
    } catch (e) { if (e.name !== 'AbortError') window.prompt('Copy this link:', url); }
  });
});

document.querySelectorAll('[data-print]').forEach((button) => {
  button.hidden = false;
  button.addEventListener('click', () => window.print());
});
