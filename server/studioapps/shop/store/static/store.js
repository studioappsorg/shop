/* The shop's pages work without this. With it: the light and dark switch, pictures that change in
   place, finding a town as it's typed, and showing only the questions that matter. Loaded in <head>,
   so a chosen light or dark is there before anything is drawn. */
(function () {
  'use strict';
  var root = document.documentElement;
  root.classList.add('sh-js');
  var mode = /(?:^|; )shop_mode=(light|dark)/.exec(document.cookie);
  if (mode) root.dataset.theme = mode[1];

  document.addEventListener('DOMContentLoaded', function () {
    var base = document.body.dataset.base || '';
    var all = function (sel, from) { return [].slice.call((from || document).querySelectorAll(sel)); };

    // Light and dark: the shop's own switch, or the website's.
    var dark = function () { return (root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark'; };
    var switches = all('[data-mode], [data-ps-mode]');
    var show = function () {
      switches.forEach(function (b) { b.hidden = false; b.setAttribute('aria-pressed', String(dark())); b.textContent = dark() ? '\u2600' : '\u263e'; });
    };
    switches.forEach(function (b) {
      b.addEventListener('click', function () {
        root.dataset.theme = dark() ? 'light' : 'dark';
        document.cookie = 'shop_mode=' + root.dataset.theme + '; path=' + (base || '/') + '; max-age=2592000; samesite=lax';
        show();
      });
    });
    show();

    // The website's drop-down menus and phone menu close when you press somewhere else.
    var menus = all('.ps-menu, .ps-burger');
    document.addEventListener('click', function (e) { menus.forEach(function (m) { if (!m.contains(e.target)) m.open = false; }); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') menus.forEach(function (m) { m.open = false; }); });

    menus.forEach(function (m) {
      m.addEventListener('toggle', function () {
        var p = m.querySelector('.ps-menu__links, .ps-burger__links');
        if (!m.open || !p) return;
        p.style.translate = '';
        var b = p.getBoundingClientRect(), w = root.clientWidth, x = b.left < 8 ? 8 - b.left : b.right > w - 8 ? w - 8 - b.right : 0;
        if (x) p.style.translate = x + 'px 0';
      });
    });
    var count = Number(document.body.dataset.count || 0);
    all('.ps-cart__count').forEach(function (c) { c.textContent = count; c.hidden = !count; });

    // Pictures: a small one shows its large one in place.
    all('[data-pics]').forEach(function (box) {
      var big = all('.sh-pics__big', box), small = all('.sh-pics__small a', box);
      if (!small.length) return;
      box.classList.add('is-on');
      var pick = function (n) {
        big.forEach(function (b, i) { b.classList.toggle('is-shown', i === n); });
        small.forEach(function (s, i) { if (i === n) s.setAttribute('aria-current', 'true'); else s.removeAttribute('aria-current'); });
      };
      small.forEach(function (s, i) { s.addEventListener('click', function (e) { e.preventDefault(); pick(i); }); });
      pick(0);
    });

    // Cart quantities save themselves.
    all('[data-auto]').forEach(function (n) { n.addEventListener('change', function () { n.form.submit(); }); });

    // For me, or a gift.
    var who = document.querySelector('[data-for]');
    if (who) {
      var sort = function () {
        var gift = who.querySelector('input[value=gift]').checked;
        document.querySelector('[data-gift]').hidden = !gift;
        document.querySelector('[data-mine]').hidden = gift;
      };
      who.addEventListener('change', sort);
      sort();
    }

    // A time that isn't known.
    all('[data-unknown]').forEach(function (tick) {
      var time = document.getElementById(tick.dataset.unknown);
      var set = function () { time.disabled = tick.checked; };
      tick.addEventListener('change', set);
      set();
    });

    // The picture they've chosen, so they can see it's the right one.
    all('[data-photo]').forEach(function (box) {
      var file = box.querySelector('input[type=file]'), img = box.querySelector('img');
      file.addEventListener('change', function () {
        if (!file.files[0]) return;
        img.src = URL.createObjectURL(file.files[0]);
        img.alt = file.files[0].name;
        img.hidden = false;
      });
    });
    // After something's missing, the first thing to put right comes into view.
    var bad = document.querySelector('.is-bad, .sh-pick--places');
    if (bad) bad.scrollIntoView({ block: 'center' });

    // One of the towns offered goes in the box.
    all('[data-pick]').forEach(function (r) {
      r.addEventListener('change', function () { document.getElementById(r.dataset.pick).value = r.value; });
    });

    all('[data-place]').forEach(function (box) { place(box, box.querySelector('input'), base); });

    all('[data-print]').forEach(function (b) { b.hidden = false; b.addEventListener('click', function () { print(); }); });
  });

  // Towns as you type: a list to choose from, with the keyboard too.
  function place(box, input, base) {
    var list = document.createElement('ul'), found = [], at = -1, soon = 0, asked = 0;
    list.className = 'sh-place__list';
    list.id = input.id + '-list';
    list.setAttribute('role', 'listbox');
    list.hidden = true;
    box.appendChild(list);
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-autocomplete', 'list');
    input.setAttribute('aria-controls', list.id);
    var open = function (yes) { list.hidden = !yes; input.setAttribute('aria-expanded', String(yes)); if (!yes) { at = -1; input.removeAttribute('aria-activedescendant'); } };
    var mark = function (n) {
      at = n;
      [].forEach.call(list.children, function (li, i) { li.setAttribute('aria-selected', String(i === n)); });
      if (n >= 0) input.setAttribute('aria-activedescendant', list.children[n].id);
    };
    var choose = function (n) { input.value = found[n].label; open(false); };
    var ask = function () {
      var words = input.value.trim(), mine = ++asked;
      if (words.length < 2) { open(false); return; }
      fetch(base + '/places?q=' + encodeURIComponent(words)).then(function (r) { return r.ok ? r.json() : { data: [] }; }).then(function (answer) {
        if (mine !== asked) return;
        found = answer.data;
        list.textContent = '';
        found.forEach(function (p, i) {
          var li = document.createElement('li');
          li.id = list.id + '-' + i;
          li.setAttribute('role', 'option');
          li.textContent = p.label;
          li.addEventListener('mousedown', function (e) { e.preventDefault(); choose(i); });
          list.appendChild(li);
        });
        open(found.length > 0 && document.activeElement === input);
      }).catch(function () {});
    };
    input.addEventListener('input', function () { clearTimeout(soon); soon = setTimeout(ask, 180); });
    input.addEventListener('blur', function () { open(false); });
    input.addEventListener('keydown', function (e) {
      if (list.hidden) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); mark((at + (e.key === 'ArrowDown' ? 1 : -1) + found.length) % found.length); }
      else if (e.key === 'Enter' && at >= 0) { e.preventDefault(); choose(at); }
      else if (e.key === 'Escape') { open(false); }
    });
    open(false);
  }
})();
