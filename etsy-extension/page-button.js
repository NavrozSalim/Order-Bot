// The button on Etsy's orders page: one press on the New tab saves the open orders of the last days as a CSV in
// Downloads. The fetch bot says since which day, and which orders the web app has already (fetch-options.js): those are
// not opened.
// The SellerPilot fetch bot presses it by its name and reads the line next to it, so keep both texts as they are
// (core/etsy_portal.py in the Order bot).
(() => {
  if (window.__SELLERPILOT_BUTTON__) return;
  window.__SELLERPILOT_BUTTON__ = true;

  const BUTTON = 'SellerPilot: download open orders';
  const DAYS = 2;       // today and the 2 days before, when a person presses the button
  const NAMED = 10;     // order numbers named in the line at most
  const HERE = 'In SellerPilot';  // status of an order that the web app has (ETSY_HERE_STATUS in its order_file_import.py)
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

  // An order that is not open is only told apart by its label, so a list of closed orders is never read.
  function closedOrders() {
    return /cancel|complete/i.test(location.pathname + location.search);
  }

  function asked() {
    try {
      return JSON.parse(sessionStorage.getItem('sellerpilot-fetch'));
    } catch {
      return null;
    }
  }

  // The number on Etsy's "New" tab, so that an order that could not be read is never missed without a word.
  function newOrders() {
    for (const el of document.querySelectorAll('a, button, [role="tab"]')) {
      const found = /^New[\s,:]*\(?(\d[\d,]*)\)?(?:\s+orders?)?$/i.exec(el.textContent.replace(/\s+/g, ' ').trim());
      if (found) return Number(found[1].replace(/,/g, ''));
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
    if (closedOrders()) {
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
      const before = newOrders();
      const bot = asked();
      const since = bot ? bot.since : newYorkDay(-DAYS);
      const known = new Set(bot ? bot.known : []);
      const found = await harvest.scrapeOrders({
        autoPaginate: true, autoClickOrders: true, maxPages: defaults.maxPages || 10, statusFilter: 'all',
        dateFrom: since, known: [...known], everyPage: true, shown: before,
      });
      const shown = newOrders() || before;  // as it is now: an order can come in or be completed meanwhile
      const { rows, orders, leftOut } = completeOrders(found.rows.filter((row) => row.status === 'Open'));
      for (const [id, status] of new Map(found.rows.map((row) => [row.orderId, row.status]))) {
        if (status !== 'Open') leftOut.push(`${id} (${status.toLowerCase()}, not open)`);
      }
      const missing = found.listed.filter(([id]) => !known.has(id));
      for (const [id, day] of missing) if (!day) leftOut.push(`${id} (no order date)`);
      const older = missing.filter(([, day]) => day && day < since).map(([id]) => id);
      if (!found.rows.length && !found.rawRowsCount && /#\s?\d{9,12}\b/.test(document.body.innerText)) {
        throw new Error('there are orders on the page, but they could not be read. Etsy may have changed its page.');
      }
      const read = found.listed.length;
      if (shown && !read) {
        throw new Error(`Etsy shows ${shown} new order${shown === 1 ? '' : 's'}, but none could be read. Etsy may have changed its page.`);
      }
      // The shop can change an order's Ship by day: of the orders that the web app has, only that day goes in the file.
      const days = found.shipBy.map(([orderId, shipByDate]) => ({ orderId, shipByDate, status: HERE, sku: '-' }));
      await saveFile(buildCsv([...rows, ...days], defaults.columns, ',', true, 'DD/MM/YYYY'), 'etsy-orders');
      const exact = new Set(rows.map((row) => row.orderId).filter((id) => found.exactDays.includes(id))).size;
      const names = older.slice(0, NAMED).join(', ') + (older.length > NAMED ? ' ...' : '');
      say('done', `${orders} new order${orders === 1 ? '' : 's'} saved.` +
        (orders ? ` Order dates: ${exact} from Etsy's order time, ${orders - exact} as the page shows them.` : '') +
        (read > missing.length ? ` ${read - missing.length} in SellerPilot already, Ship by day read for ${days.length}.` : '') +
        (leftOut.length ? ` Left out ${leftOut.length}: ${leftOut.join(', ')}.` : '') +
        (older.length ? ` Placed before ${since} and not saved: ${older.length} (${names}).` : '') +
        (found.notOpened && !(shown && read >= shown) ? ` Page ${found.notOpened} of the list did not open, so its orders were not read.` : '') +
        (shown > read ? ` Etsy shows ${shown} new orders, but only ${read} could be read.` : ''));
    } catch (err) {
      say('problem', err?.message || String(err));
    }
    busy = false;
    button.disabled = false;
  }

  button.addEventListener('click', run);
  say('ready', `New orders of the last ${DAYS} days (version ${chrome.runtime.getManifest().version})`);
  // Etsy rebuilds its page while you use it: put the button back when it is gone.
  const show = () => {
    if (!box.isConnected && document.body) document.body.append(box);
  };
  show();
  setInterval(show, 2000);
})();
