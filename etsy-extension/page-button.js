// The button on Etsy's orders page: one press saves the open orders as a CSV in Downloads.
// The SellerPilot fetch bot presses it by its name and reads the line next to it, so keep both texts as they are
// (core/etsy_portal.py in the Order bot).
(() => {
  if (window.__SELLERPILOT_BUTTON__) return;
  window.__SELLERPILOT_BUTTON__ = true;

  const BUTTON = 'SellerPilot: download open orders';
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  let busy = false;

  const box = document.createElement('div');
  box.style.cssText =
    'position:fixed;right:16px;bottom:16px;z-index:2147483000;display:flex;gap:10px;align-items:center;max-width:460px;' +
    'padding:10px 12px;background:#fff;border:1px solid #cbd5e1;border-radius:10px;box-shadow:0 4px 16px rgba(0,0,0,.18);' +
    'font:14px/1.4 system-ui,sans-serif;color:#0f172a';
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = BUTTON;
  button.style.cssText =
    'flex:none;padding:8px 12px;border:0;border-radius:8px;background:#0f766e;color:#fff;font:inherit;font-weight:600;cursor:pointer';
  const line = document.createElement('span');
  line.setAttribute('role', 'status');
  box.append(button, line);

  function say(state, text) {
    line.textContent = `SellerPilot ${state}: ${text}`;
  }

  // The Completed and Canceled tabs list orders that must never be bought.
  function onOpenOrders() {
    return !/complete|cancel/i.test(location.pathname + location.search);
  }

  window.addEventListener('orderharvest-progress', (e) => {
    const p = e.detail || {};
    if (!busy) return;
    say('working', p.detailTotal
      ? `reading order ${p.detailIndex} of ${p.detailTotal} on page ${p.pagesScanned}`
      : `page ${p.pagesScanned} read`);
  });

  function saveFile(csvText) {
    const filename = `etsy-orders-${new Date().toISOString().slice(0, 10)}.csv`;
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ type: 'DOWNLOAD_CSV', filename, csvText }, (res) => {
        const problem = chrome.runtime.lastError?.message || (res && res.ok ? '' : res?.error || 'no answer');
        if (problem) reject(new Error(`Chrome did not save the file (${problem})`));
        else resolve();
      });
    });
  }

  async function run() {
    if (busy) return;
    if (!onOpenOrders()) {
      say('problem', 'open the New orders tab first. Orders here are completed or canceled.');
      return;
    }
    busy = true;
    button.disabled = true;
    say('working', 'looking for orders');
    try {
      const harvest = window.__ORDER_HARVEST__;
      const defaults = window.ORDER_HARVEST_DEFAULTS;
      for (let i = 0; i < 40 && !harvest.countOrders(); i++) await wait(500);  // the list builds itself after loading
      const found = await harvest.scrapeOrders({
        autoPaginate: true, autoClickOrders: true, maxPages: defaults.maxPages || 10, statusFilter: 'open',
      });
      const { rows, orders, leftOut } = completeOrders(found.rows);
      if (!found.rows.length && !found.rawRowsCount && /#\s?\d{9,12}\b/.test(document.body.innerText)) {
        throw new Error('there are orders on the page, but they could not be read. Etsy may have changed its page.');
      }
      await saveFile(buildCsv(rows, defaults.columns, ',', true, 'DD/MM/YYYY'));
      say('done', `${orders} open order${orders === 1 ? '' : 's'} saved.` +
        (leftOut.length ? ` Left out ${leftOut.length}: ${leftOut.join(', ')}.` : ''));
    } catch (err) {
      say('problem', err?.message || String(err));
    }
    busy = false;
    button.disabled = false;
  }

  button.addEventListener('click', run);
  say('ready', 'open orders only');
  // Etsy rebuilds its page while you use it: put the button back when it is gone.
  const show = () => { if (!box.isConnected && document.body) document.body.append(box); };
  show();
  setInterval(show, 2000);
})();
