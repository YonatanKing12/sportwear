// Layered banner mock: fills the page from ?league=&lang= the way Liquid would, then adds the pointer parallax.
// In the theme the first part is Liquid (title, count, image URLs, --giant-chars) and the parallax is a small
// custom element; the slide-in on load is CSS alone.
(() => {
  const params = new URLSearchParams(location.search);
  const league = params.get('league') || 'la-liga';
  const lang = params.get('lang') || 'he';
  const data = window.MOCK.leagues[league];
  const title = data.title[lang];

  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'en' ? 'ltr' : 'rtl';

  const banner = document.getElementById('banner');
  // Liquid: {{ collection.title | size }}, and whether the title has letter case (Latin, Cyrillic) or not
  // (Hebrew, Arabic): {% if title != title | downcase %}. Tight letter spacing goes to cased titles only.
  banner.style.setProperty('--giant-chars', [...title].length);
  banner.dataset.giantCased = String(title !== title.toLowerCase());
  banner.dataset.league = league;

  // Liquid: three rows, each {% for i in (1..7) %}<span>{{ collection.title }}</span>{% endfor %}. Phones show one
  // big word when the title is short enough to fill the width (--giant-chars <= 11), the rows otherwise.
  banner.dataset.giantMobile = [...title].length <= 11 ? 'word' : 'rows';
  const giant = banner.querySelector('.collection-banner__giant');
  for (let row = 1; row <= 3; row++) {
    const line = document.createElement('span');
    line.className = `collection-banner__giant-row collection-banner__giant-row--${row}`;
    for (let i = 0; i < 7; i++) {
      const word = document.createElement('span');
      word.className = 'collection-banner__giant-word';
      word.textContent = title;
      line.append(word);
    }
    giant.append(line);
  }
  banner.querySelector('.collection-banner__title').textContent = title;
  banner.querySelector('.collection-banner__count').textContent = window.MOCK.count[lang](data.count);

  const files = {
    'bg-desktop': `img/${league}-atmo-desktop.jpg`,
    'bg-mobile': `img/${league}-atmo-mobile.jpg`,
    'shirts-desktop': `img/${league}-shirts-desktop.png`,
    'shirts-mobile': `img/${league}-shirts-mobile.png`,
  };
  banner.querySelectorAll('[data-src]').forEach((el) => {
    el[el.tagName === 'SOURCE' ? 'srcset' : 'src'] = files[el.dataset.src];
  });

  // Pointer parallax: the shirts follow the pointer a few pixels, the giant rows drift the other way.
  // Only with a mouse and without a reduced-motion preference.
  const allowed = matchMedia('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)');
  if (!allowed.matches) return;
  let frame = 0;
  banner.addEventListener('pointermove', (event) => {
    const box = banner.getBoundingClientRect();
    const x = (event.clientX - box.left) / box.width - 0.5;
    const y = (event.clientY - box.top) / box.height - 0.5;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      banner.style.setProperty('--px', `${(x * 14).toFixed(1)}px`);
      banner.style.setProperty('--py', `${(y * 6).toFixed(1)}px`);
    });
  });
  banner.addEventListener('pointerleave', () => {
    banner.style.setProperty('--px', '0px');
    banner.style.setProperty('--py', '0px');
  });
})();
