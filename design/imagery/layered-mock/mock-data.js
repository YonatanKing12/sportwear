// Data for the layered banner mock: the collections' titles as the store has them in he/en/ar
// (catalog/translations/store-content.json), their product counts on the storefront on 2026-11-28
// (/collections/<handle>.json), and the count string from locales/*.json (collections.product_count).
window.MOCK = {
  leagues: {
    'la-liga': { title: { he: 'לה ליגה', en: 'LaLiga', ar: 'الدوري الإسباني' }, count: 65 },
    'premier-league': { title: { he: 'פרמייר ליג', en: 'Premier League', ar: 'الدوري الإنجليزي الممتاز' }, count: 81 },
    nba: { title: { he: 'NBA', en: 'NBA', ar: 'NBA' }, count: 1033 },
  },
  count: {
    he: (n) => (n === 1 ? 'מוצר אחד' : n === 2 ? '2 מוצרים' : `${n} מוצרים`),
    en: (n) => (n === 1 ? `${n} product` : `${n} products`),
    ar: (n) => {
      // CLDR Arabic plural categories, as Shopify's t filter picks them
      const m = n % 100;
      if (n === 0) return 'لا توجد منتجات';
      if (n === 1) return 'منتج واحد';
      if (n === 2) return 'منتجان';
      if (m >= 3 && m <= 10) return `${n} منتجات`;
      if (m >= 11 && m <= 99) return `${n} منتجًا`;
      return `${n} منتج`;
    },
  },
};
