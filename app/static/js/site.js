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
      remove.onclick = () => { waiting.delete(id); row.remove(); send.disabled = !waiting.size; };
      row.append(img, field(id, 'Describe the photo', 'alt_text', 250, true), field(id, 'Caption (optional)', 'caption', 300, false), remove, status);
      queue.append(row);
      waiting.set(id, { file, row, status });
    }
    send.disabled = !waiting.size;
  };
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
    if (waiting.size) send.disabled = false; else window.location.reload();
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

document.querySelectorAll('.carousel').forEach((box) => {
  const slides = box.querySelector('.slides');
  const nav = box.querySelector('.slide-nav');
  if (!nav) return;
  const total = slides.children.length;
  const current = () => Math.round(slides.scrollLeft / slides.clientWidth);
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  nav.hidden = false;
  nav.addEventListener('click', (e) => {
    const step = Number(e.target.dataset.slide);
    if (step) slides.scrollTo({ left: ((current() + step + total) % total) * slides.clientWidth, behavior: calm ? 'auto' : 'smooth' });
  });
  slides.addEventListener('scroll', () => {
    const text = `${current() + 1} of ${total}`;
    const count = nav.querySelector('[data-count]');
    if (count.textContent !== text) count.textContent = text;
  }, { passive: true });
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
