// The orders file: used by the popup and by the button on Etsy's orders page.
function resolveRelativeCsvDate(raw) {
  const trimmed = String(raw || '').trim();
  if (!trimmed) return '';
  const lower = trimmed.toLowerCase();
  let offsetDays = null;
  if (/\btoday\b/.test(lower)) offsetDays = 0;
  else if (/\btomorrow\b/.test(lower)) offsetDays = 1;
  else if (/\byesterday\b/.test(lower)) offsetDays = -1;
  else {
    const inDays = lower.match(/\bin\s+(\d+)\s+days?\b/);
    if (inDays) offsetDays = parseInt(inDays[1], 10);
  }
  if (offsetDays !== null) {
    return newYorkDay(offsetDays);
  }
  return trimmed;
}

// Today plus or minus some days, in New York, whatever the clock of the laptop: these are US shops.
function newYorkDay(days) {
  const d = new Date(`${new Date().toLocaleDateString('sv-SE', { timeZone: 'America/New_York' })}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

// "Dec 31" read in January is last year's, "Jan 3" read in December next year's.
function withNearestYear(text) {
  const now = new Date();
  const gap = (y) => Math.abs(new Date(`${text}, ${y}`) - now);
  const year = [now.getFullYear() - 1, now.getFullYear(), now.getFullYear() + 1].sort((a, b) => gap(a) - gap(b))[0];
  return `${text}, ${year}`;
}

function formatCsvDate(rawDate, dateFormat) {
  const trimmed = resolveRelativeCsvDate(rawDate);
  if (!trimmed || !dateFormat || dateFormat === 'original') {
    return trimmed;
  }

  let year = null;
  let month = null;
  let day = null;

  const isoMatch = trimmed.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (isoMatch) {
    year = parseInt(isoMatch[1], 10);
    month = parseInt(isoMatch[2], 10);
    day = parseInt(isoMatch[3], 10);
  } else {
    const slashMatch = trimmed.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
    if (slashMatch) {
      month = parseInt(slashMatch[1], 10);
      day = parseInt(slashMatch[2], 10);
      year = parseInt(slashMatch[3], 10);
    } else {
      const noYearA = trimmed.match(/^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})$/i);
      const noYearB = trimmed.match(/^(\d{1,2})\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?$/i);
      const candidateStr = noYearA || noYearB ? withNearestYear(trimmed) : trimmed;
      const parsed = new Date(candidateStr);
      if (!Number.isNaN(parsed.getTime())) {
        year = parsed.getFullYear();
        month = parsed.getMonth() + 1;
        day = parsed.getDate();
      }
    }
  }

  if (year === null || month === null || day === null) {
    return trimmed;
  }

  const yyyy = String(year);
  const mm = String(month).padStart(2, '0');
  const dd = String(day).padStart(2, '0');

  if (dateFormat === 'YYYY-MM-DD') return `${yyyy}-${mm}-${dd}`;
  if (dateFormat === 'DD/MM/YYYY') return `${dd}/${mm}/${yyyy}`;
  if (dateFormat === 'MM/DD/YYYY') return `${mm}/${dd}/${yyyy}`;
  return trimmed;
}

function escapeCell(value, delimiter) {
  const str = String(value ?? '');
  if (str.includes(delimiter) || str.includes('"') || str.includes('\n') || str.includes('\r')) {
    return '"' + str.replace(/"/g, '""') + '"';
  }
  return str;
}

function buildCsv(rows, columns, delimiter, includeBom, dateFormat) {
  const header = columns.map((c) => escapeCell(c.header, delimiter)).join(delimiter);
  const lines = rows.map((row) =>
    columns
      .map((c) => {
        const rawVal = row[c.key] ?? '';
        const val =
          c.key === 'orderDate' || c.key === 'shipByDate'
            ? formatCsvDate(rawVal, dateFormat)
            : rawVal;
        return escapeCell(val, delimiter);
      })
      .join(delimiter)
  );
  const content = [header, ...lines].join('\r\n');
  return includeBom ? '\uFEFF' + content : content;
}

// Why an order cannot be bought from this file, or '' when it is complete. A wrong or half address is never passed on.
function whyIncomplete(row) {
  const text = (v) => String(v ?? '').trim();
  const us = !text(row.shipCountry) || /^(?:united states(?: of america)?|usa?)$/i.test(text(row.shipCountry));
  if (!text(row.buyerName) || /^unknown buyer$/i.test(text(row.buyerName))) return 'no name';
  if (!text(row.shipAddressLine1)) return 'no street';
  if (!text(row.shipCity)) return 'no city';
  if (us && !/^[A-Z]{2}$/i.test(text(row.shipState))) return 'no state';
  if (us && !/^\d{5}(?:-?\d{4})?$/.test(text(row.shipZip))) return 'no ZIP code';
  // Another country, or a line that is no country at all: without these the parts are in the wrong fields.
  if (!us && (!text(row.shipState) || !/\d/.test(text(row.shipZip)))) return 'the address could not be read';
  if (!text(row.sku)) return 'no SKU';
  if (!text(row.itemTitle) || /^Etsy (?:Order )?Item$/.test(text(row.itemTitle))) return 'no product name';
  if (!(Number(row.quantity) >= 1)) return 'no quantity';
  if (!(Number(row.itemPrice) > 0)) return 'no price';
  return '';
}

// { rows of complete orders, orders, leftOut: ['3456789012 (no SKU)', ...] }. An order goes in whole or not at all.
function completeOrders(rows) {
  const problems = new Map();
  for (const row of rows) {
    const why = whyIncomplete(row);
    if (why && !problems.has(row.orderId)) problems.set(row.orderId, why);
  }
  const kept = rows.filter((row) => !problems.has(row.orderId));
  return {
    rows: kept,
    orders: new Set(kept.map((row) => row.orderId)).size,
    leftOut: Array.from(problems, ([id, why]) => `${id} (${why})`),
  };
}
