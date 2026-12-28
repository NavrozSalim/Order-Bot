// The button on Etsy's orders page: one press saves the open orders as a CSV in Downloads. On the Completed tab it saves
// the shipped and canceled orders of the last days, for the ones the web app does not have yet.
// The SellerPilot fetch bot presses it by its name and reads the line next to it, so keep both texts as they are
// (core/etsy_portal.py in the Order bot).
(() => {
  if (window.__SELLERPILOT_BUTTON__) return;
  window.__SELLERPILOT_BUTTON__ = true;

  const BUTTON = 'SellerPilot: download open orders';
  const SHIPPED_BUTTON = 'SellerPilot: download shipped orders';
  const SHIPPED_DAYS = 2;
  const SHIPPED_PAGES = 5;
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

  // Which orders this tab lists: 'open', 'shipped' (Completed, where Etsy also keeps the canceled ones) or ''.
  function tab() {
    const at = location.pathname + location.search;
    if (/cancel/i.test(at)) return '';
    return /complete/i.test(at) ? 'shipped' : 'open';
  }

  function dayFromNow(days) {
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
    return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, '0')).join('-');
  }

  // The number on Etsy's "New" tab, so that an order that could not be read is never missed without a word.
  function newOrders() {
    for (const el of document.querySelectorAll('a, button, [role="tab"]')) {
      const found = /^New\s*\(?(\d{1,4})\)?$/i.exec(el.textContent.replace(/\s+/g, ' ').trim());
      if (found) return Number(found[1]);
    }
    return 0;
  }

  window.addEventListener('orderharvest-progress', (e) => {
    const p = e.detail || {};
    if (!busy) return;
    say('working', p.detailTotal
      ? `reading order ${p.detailIndex} of ${p.detailTotal} on page ${p.pagesScanned}`
      : `page ${p.pagesScanned} read`);
  });

  function saveFile(csvText, name) {
    const filename = `${name}-${new Date().toISOString().slice(0, 10)}.csv`;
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
    const kind = tab();
    if (!kind) {
      say('problem', 'open the New orders tab first. Orders here are canceled.');
      return;
    }
    const shipped = kind === 'shipped';
    busy = true;
    button.disabled = true;
    say('working', 'looking for orders');
    try {
      const harvest = window.__ORDER_HARVEST__;
      const defaults = window.ORDER_HARVEST_DEFAULTS;
      for (let i = 0; i < 40 && !harvest.countOrders(); i++) await wait(500);  // the list builds itself after loading
      const shown = shipped ? 0 : newOrders();
      const found = await harvest.scrapeOrders(shipped ? {
        autoPaginate: true, autoClickOrders: true, maxPages: SHIPPED_PAGES, statusFilter: 'all',
        dateFrom: dayFromNow(-SHIPPED_DAYS), dateTo: dayFromNow(1), onlyRecent: true,
      } : {
        autoPaginate: true, autoClickOrders: true, maxPages: defaults.maxPages || 10, statusFilter: 'open',
      });
      // "Open" is also what an order is called whose status could not be read. On this tab no order is open, and an open
      // order is one the web app may buy.
      if (shipped) for (const row of found.rows) if (row.status === 'Open') row.status = 'Completed';
      const { rows, orders, leftOut } = completeOrders(found.rows);
      if (!found.rows.length && !found.rawRowsCount && /#\s?\d{9,12}\b/.test(document.body.innerText)) {
        throw new Error('there are orders on the page, but they could not be read. Etsy may have changed its page.');
      }
      const read = orders + leftOut.length;
      if (shown && !read) {
        throw new Error(`Etsy shows ${shown} new order${shown === 1 ? '' : 's'}, but none could be read. Etsy may have changed its page.`);
      }
      await saveFile(buildCsv(rows, defaults.columns, ',', true, 'DD/MM/YYYY'), shipped ? 'etsy-shipped-orders' : 'etsy-orders');
      say('done', `${orders} ${shipped ? 'recent' : 'open'} order${orders === 1 ? '' : 's'} saved.` +
        (leftOut.length ? ` Left out ${leftOut.length}: ${leftOut.join(', ')}.` : '') +
        (shown > read ? ` Etsy shows ${shown} new orders, but only ${read} could be read.` : ''));
    } catch (err) {
      say('problem', err?.message || String(err));
    }
    busy = false;
    button.disabled = false;
  }

  button.addEventListener('click', run);
  // Etsy rebuilds its page while you use it: put the button back when it is gone, and name it after the tab.
  let named = null;
  const show = () => {
    if (!busy && named !== tab()) {
      named = tab();
      button.textContent = named === 'shipped' ? SHIPPED_BUTTON : BUTTON;
      say('ready', named === 'shipped' ? `orders of the last ${SHIPPED_DAYS} days in any status` : 'open orders only');
    }
    if (!box.isConnected && document.body) document.body.append(box);
  };
  show();
  setInterval(show, 2000);
})();
