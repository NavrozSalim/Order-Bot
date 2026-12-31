// What the SellerPilot fetch bot asks for, in the address it opens: #sellerpilot_2026-12-29_4200000001_4200000002
// (orders placed since this day; the numbers are orders the web app has already). Kept for this window only, because
// Etsy can load the page again when the bot presses the New tab, and taken out of the address before Etsy's page reads it.
// Without it, when a person presses the button, the button's own number of days counts.
(() => {
  const found = /^#sellerpilot_(\d{4}-\d{2}-\d{2})((?:_\d{8,12})*)$/.exec(location.hash);
  if (!found) return;
  try {
    sessionStorage.setItem('sellerpilot-fetch', JSON.stringify({ since: found[1], known: found[2].split('_').filter(Boolean) }));
  } catch {}
  history.replaceState(history.state, '', location.pathname + location.search);
})();
