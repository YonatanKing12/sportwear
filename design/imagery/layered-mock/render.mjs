// Builds the layered banner mock next to its pictures and takes the screenshots. The plan for the owner
// (Hebrew) goes with the deliverables: <out>/README.md.
//
//   python3 scripts/images/kit-lineup.py design/imagery/kit-lineups.json <img> la-liga premier-league nba --layers
//   python3 design/imagery/layered-mock/atmosphere-placeholder.py <img>
//   node design/imagery/layered-mock/render.mjs <img> <out>
//
// <out> gets the mock in mock/ (index.html, css, js, the theme's fonts, img/) and the screenshots: La Liga in
// he, en and ar, Premier League and NBA in Hebrew, each at 390 px (phone) and 1440 px (computer), at 2x, taken
// once the load animation has finished; a recording of the load animation; and in contrast/ the banner without
// its text and the text boxes, for contrast.py. It also checks that nothing animates under reduced motion.
import { cpSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { launchBrowser } from '../../../scripts/lib/browser.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '../../..');
const [imgDir, outDir] = process.argv.slice(2).map((p) => resolve(p));
if (!imgDir || !outDir) {
  console.error('usage: node render.mjs <img_dir> <out_dir>');
  process.exit(1);
}

// 1. The mock with its pictures and the theme's own font files
const site = join(outDir, 'mock');
mkdirSync(join(site, 'img'), { recursive: true });
mkdirSync(join(site, 'fonts'), { recursive: true });
mkdirSync(join(outDir, 'contrast'), { recursive: true });
for (const f of ['index.html', 'mock.css', 'mock.js', 'mock-data.js']) cpSync(join(here, f), join(site, f));
for (const f of readdirSync(join(repo, 'assets')).filter((n) => n.startsWith('font-') && n.endsWith('.woff2'))) {
  cpSync(join(repo, 'assets', f), join(site, 'fonts', f));
}
for (const f of readdirSync(imgDir).filter((n) => /-(shirts|atmo)-(desktop|mobile)\.(png|jpg)$/.test(n))) {
  cpSync(join(imgDir, f), join(site, 'img', f));
}

// 2. Screenshots
const shots = [
  ['la-liga', 'he'],
  ['la-liga', 'en'],
  ['la-liga', 'ar'],
  ['premier-league', 'he'],
  ['nba', 'he'],
];
const sizes = {
  mobile: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true },
  desktop: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 },
};

const browser = await launchBrowser();
const report = [];
for (const [league, lang] of shots) {
  for (const [size, options] of Object.entries(sizes)) {
    const context = await browser.newContext(options);
    const page = await context.newPage();
    const url = pathToFileURL(join(site, 'index.html')).href + `?league=${league}&lang=${lang}`;
    await page.goto(url, { waitUntil: 'load' });
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.images].map((img) => img.decode().catch(() => {})));
      document.getAnimations().forEach((a) => a.finish());
    });
    await page.waitForTimeout(150);
    const name = `${league}-${lang}-${size}`;
    await page.screenshot({ path: join(outDir, `${name}.png`) });

    // The text boxes (glyph boxes, not the block), the giant title's fit, and the banner without its text
    const info = await page.evaluate(() => {
      const banner = document.getElementById('banner');
      const b = banner.getBoundingClientRect();
      const box = (el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return [...range.getClientRects()].map((r) => [
          r.left - b.left,
          r.top - b.top,
          r.right - b.left,
          r.bottom - b.top,
        ]);
      };
      // the giant word that phones show alone (the rows run past the edges on purpose)
      const word = banner.querySelector('.collection-banner__giant-row--2 .collection-banner__giant-word');
      const w = word.getBoundingClientRect();
      const single = getComputedStyle(banner.querySelector('.collection-banner__giant-row--1')).display === 'none';
      return {
        banner: [b.width, b.height],
        title: box(banner.querySelector('.collection-banner__title')),
        count: box(banner.querySelector('.collection-banner__count')),
        giant: {
          mode: single ? 'word' : 'rows',
          fontSize: parseFloat(getComputedStyle(word).fontSize),
          fits: !single || (w.left >= b.left - 1 && w.right <= b.right + 1),
        },
        fonts: [...document.fonts]
          .filter((f) => f.status === 'loaded')
          .map((f) => f.family + ' ' + f.unicodeRange.slice(0, 12)),
      };
    });
    await page.addStyleTag({ content: '.collection-banner__content { visibility: hidden !important; }' });
    await page.locator('#banner').screenshot({ path: join(outDir, 'contrast', `${name}-notext.png`) });
    report.push({ name, scale: options.deviceScaleFactor, ...info });
    console.log(
      name,
      `giant ${info.giant.mode} ${Math.round(info.giant.fontSize)}px`,
      info.giant.fits ? 'fits' : 'OVERFLOWS',
    );
    await context.close();
  }
}

// 3. A short recording of the load animation (La Liga, Hebrew, computer)
const video = await browser.newContext({
  viewport: { width: 1440, height: 420 },
  recordVideo: { dir: join(outDir, '.video'), size: { width: 1440, height: 420 } },
});
const vpage = await video.newPage();
await vpage.goto(pathToFileURL(join(site, 'index.html')).href + '?league=la-liga&lang=he');
await vpage.waitForTimeout(2600);
await video.close();
await vpage.video().saveAs(join(outDir, 'la-liga-he-desktop-load.webm'));
await vpage.video().delete();
rmSync(join(outDir, '.video'), { recursive: true, force: true });

// 4. Reduced motion: no animation may run
const still = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
const spage = await still.newPage();
await spage.goto(pathToFileURL(join(site, 'index.html')).href + '?league=la-liga&lang=he');
const running = await spage.evaluate(() => document.getAnimations().length);
console.log('reduced motion:', running === 0 ? 'no animations' : `${running} ANIMATIONS RUN`);
await still.close();

await browser.close();
writeFileSync(join(outDir, 'contrast', 'boxes.json'), JSON.stringify(report, null, 2));
