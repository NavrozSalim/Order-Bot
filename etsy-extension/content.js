(() => {
  if (window.__ORDER_HARVEST_LISTENER__) {
    try {
      chrome.runtime.onMessage.removeListener(window.__ORDER_HARVEST_LISTENER__);
    } catch {}
  }

  // One order after the other, with a person's pauses. A slow page gets time before anything is clicked again.
  const ORDER_PAUSE_MS = [1200, 2600];
  const DRAWER_WAIT_MS = 9000;
  const SECOND_CLICK_MS = [2500, 5000];
  const DETAIL_LOOKS = 12;       // an opened order without its address or SKU is looked at again for 3 seconds
  const LIST_WAIT_MS = 15000;    // for a list that is still being drawn
  const SAME_LOOKS = 3;          // the list did not change for this many looks: it is drawn
  const NEXT_WAIT_MS = 15000;
  const BACK_WAIT_MS = 4000;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = ([from, to]) => new Promise((r) => setTimeout(r, from + Math.random() * (to - from)));

  // Progress for the popup and for the line next to the button on the page (page-button.js).
  function reportProgress(msg) {
    try {
      const sent = chrome.runtime.sendMessage(msg);
      if (sent && sent.catch) sent.catch(() => {});
    } catch {}
    window.dispatchEvent(new CustomEvent('orderharvest-progress', { detail: msg }));
  }

  // "Springfield, IL 62704": the last line of a US address when Etsy shows no country below it.
  const US_CITY_LINE = /,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?$/;
  const US_STATE_ZIP = /^[A-Z]{2}\s+\d{5}(?:-\d{4})?$/;

  const US_COUNTRY = /^(?:United States(?: of America)?|USA?)$/i;

  // Buttons that change something on Etsy or leave the orders page: never pressed to open an order.
  const NEVER_PRESS = /order\s*history|cancel|message|contact|print|track|more\s*actions|refund|mark|complete|ship|label|buy|pay|update|edit|delete|archive|review|note|gift|help|report/i;

  function hasFullAddress(a) {
    return Boolean(a && a.line1 && a.city && a.state && /\d/.test(a.zip || ''));
  }

  // A tracking number has digits: "Tracking information" and a link with "track" in its address are none, and an open
  // order must not be taken for a shipped one.
  function realTracking(text) {
    const t = String(text || '').trim();
    return t.replace(/\D/g, '').length >= 6 ? t : '';
  }

  function decodeEntities(str) {
    return String(str || '')
      .replace(/&amp;/g, '&')
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"')
      .replace(/&#39;|&apos;/g, "'")
      .replace(/&nbsp;/g, ' ');
  }

  function cleanText(el) {
    if (!el) return '';
    return decodeEntities((el.textContent || '').replace(/\s+/g, ' ').trim());
  }

  function getElementLines(el) {
    if (!el) return [];
    const rawHtml = el.innerHTML || '';
    const withBreaks = decodeEntities(
      rawHtml
        .replace(/<br\s*\/?>/gi, '\n')
        .replace(/<\/(div|p|li|tr|td|th|h[1-6]|section|article|address|header|footer|dt|dd)>/gi, '\n')
        .replace(/<[^>]+>/g, ' ')
    );

    return withBreaks
      .split(/\r?\n/)
      .map((line) => line.replace(/\s+/g, ' ').replace(/\s+,/g, ',').trim())
      .filter(Boolean);
  }

  const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  function isEmailLike(text) {
    const t = String(text || '').trim();
    return EMAIL_REGEX.test(t) || /^mailto:/i.test(t);
  }

  function isUiActionText(text) {
    const t = String(text || '').trim();
    return /^(?:SKU|Qty|Quantity|Ship|Ship\s*to|Ship\s*by|Shipping(?:\s+details|\s+address|\s+info|\s+method|\s+label)?|Delivery(?:\s+address|\s+details)?|Recipient|Track|Add\s*tracking|Tracking|Message(?:\s+(?:the\s+)?(?:buyer|customer|seller))?|Contact(?:\s+(?:the\s+)?(?:buyer|customer|seller))?|Print|View(?:\s+(?:order|receipt|profile|buyer|details|order\s+history))?|Edit|Cancel|Refund|Mark\s*as|More\s*actions|Order\s*history|View\s*order\s*history|Order\s*details|Buyer\s*details|Buyer\s*profile|Receipt|Help|Copy|Verified|USPS\s*Verified|UPS\s*Verified|FedEx\s*Verified|Show\s*more|Hide|Buy\s*shipping|Get\s*shipping\s*label|Download|Export|Private\s*note|Buyer\s*note|Gift\s*message|Item\s*total|Order\s*total|Subtotal|Sub-total|Tax|Discount|Free\s*shipping|Guest(?:\s+buyer|\s+user)?|Etsy\s*user|Unknown(?:\s+Buyer)?|N\/A|None)$/i.test(
      t
    );
  }

  function isAvatarOrNonItemMedia(el) {
    const src = (el.getAttribute('src') || '').toLowerCase();
    const alt = (el.getAttribute('alt') || '').toLowerCase();
    const cls = (typeof el.className === 'string' ? el.className : '').toLowerCase();
    if (/\/iusa\/|\/avatar|user_avatar|profile_pic|shop_icon/.test(src)) return true;
    if (/avatar|profile|buyer-photo/.test(cls)) return true;
    if (/^(?:buyer|customer|avatar|profile|shop\s*icon)\b/.test(alt)) return true;
    return false;
  }

  function isInsideNonItemSection(el) {
    return Boolean(
      el.closest(
        '[data-test-id="buyer-note"], .buyer-note, [data-test-id="gift-message"], .gift-message, [data-test-id="shipping-address"], .shipping-address, [data-test-id="shipping-details"], address, [data-test-id="buyer-name"], .buyer-name, [data-test-id="order-summary"], [data-test-id="price-breakdown"], a[href*="/people/"]'
      )
    );
  }

  function sanitizeBuyerName(raw) {
    let s = String(raw || '').replace(/\s+/g, ' ').trim();
    for (let i = 0; i < 4; i++) {
      const next = s
        .replace(/^(?:Ship\s*to|Shipping\s*(?:details|address|info|name|to)|Delivery\s*(?:address|details|to)|Deliver\s*to|Recipient|Buyer|Customer|Ordered\s*by|Purchased\s*by|Order\s*from|Sold\s*to)\s*[:\-–—]?\s+/i, '')
        .replace(/\s*(?:Edit|Copy|USPS\s*Verified|UPS\s*Verified|FedEx\s*Verified|Verified)$/i, '')
        .replace(/\s*\(@?[A-Za-z0-9_.-]{2,30}\)\s*$/, '')
        .replace(/\s*[·•]\s*(?:\d+\s+orders?|Buyer\s+since.*|Past\s+orders?.*)$/i, '')
        .trim();
      if (next === s) break;
      s = next;
    }
    return s;
  }

  function isInvalidBuyerName(text) {
    const t = sanitizeBuyerName(text);
    if (!t || t.length < 2 || t.length > 65) return true;
    if (isEmailLike(t) || isUiActionText(t)) return true;
    if (/^\d+$/.test(t) || /^#?\d{8,12}$/.test(t)) return true;
    if (/^\d+[A-Za-z]?\s+/.test(t) || /^[NSEW]\d+\s+/i.test(t) || /^P\.?\s*O\.?\s*Box\b/i.test(t) || /[$£€]/.test(t)) return true;
    if (/\b\d{5}(?:-\d{4})?\b/.test(t) || /^\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}$/.test(t)) return true;
    if ((t.match(/,/g) || []).length >= 2) return true;
    if (/^(?:Message|Contact|View|See|Open|Edit|Hide|Show)\s+/i.test(t)) return true;
    if (/^(?:Shipping|Delivery|Billing)\s*(?:details|address|info|method|to|from|cost|label)/i.test(t)) return true;
    if (/^(?:Order\s*(?:history|details|summary|total|date|status|#)|Receipt|Payment\s*(?:method|details)|Tracking\s*(?:number|info)|Item\s*(?:total|details|subtotal))/i.test(t)) return true;
    return /^(?:the\s+)?(?:Order\s*history|View\s*order\s*history|Order\s*details|View\s*receipt|Unknown\s*Buyer|Shipping\s*details|Shipping\s*address|Ship\s*to|Buyer|Customer|Recipient|Guest(?:\s+buyer|\s+user)?|Etsy\s*(?:buyer|user|member))$/i.test(t);
  }

  function isPhoneOrVerificationLine(line) {
    const t = String(line || '').trim();
    if (/^(?:USPS\s*Verified|UPS\s*Verified|FedEx\s*Verified|DHL\s*Verified|Address\s*verified|Verified(?:\s+address)?)$/i.test(t)) {
      return true;
    }
    if (/^(?:\+?\d[\d\s().-]{6,18}\d)$/.test(t) && t.replace(/\D/g, '').length >= 7) {
      return true;
    }
    return false;
  }

  // "today" or "in 2 days" as a day in New York (newYorkDay is in orders-file.js).
  function resolveRelativeDate(raw) {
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

    return offsetDays === null ? trimmed : newYorkDay(offsetDays);
  }

  // "Dec 31" without a year, read in January, is last year's: the year that puts the date closest to today.
  function nearestYear(month, day) {
    const now = new Date();
    const gap = (y) => Math.abs(new Date(y, month - 1, day) - now);
    return [now.getFullYear() - 1, now.getFullYear(), now.getFullYear() + 1].sort((a, b) => gap(a) - gap(b))[0];
  }

  function parseOrderDateToIso(rawDate) {
    const trimmed = resolveRelativeDate(rawDate).trim();
    if (!trimmed) return '';

    const isoMatch = trimmed.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    if (isoMatch) {
      const y = parseInt(isoMatch[1], 10);
      const m = parseInt(isoMatch[2], 10);
      const d = parseInt(isoMatch[3], 10);
      if (m >= 1 && m <= 12 && d >= 1 && d <= 31) {
        return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      }
    }

    const slashMatch = trimmed.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})$/);
    if (slashMatch) {
      let m = parseInt(slashMatch[1], 10);
      let d = parseInt(slashMatch[2], 10);
      let y = parseInt(slashMatch[3], 10);
      if (y < 100) y += 2000;
      if (m > 12 && d <= 12) {
        const tmp = m;
        m = d;
        d = tmp;
      }
      if (m >= 1 && m <= 12 && d >= 1 && d <= 31) {
        return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      }
    }

    const months = {
      jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6,
      jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12,
    };
    const monFirst = trimmed.match(
      /^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?$/i
    );
    if (monFirst) {
      const m = months[monFirst[1].toLowerCase().slice(0, 3)];
      const d = parseInt(monFirst[2], 10);
      const y = monFirst[3] ? parseInt(monFirst[3], 10) : nearestYear(m, d);
      if (m && d >= 1 && d <= 31) {
        return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      }
    }

    const dayFirst = trimmed.match(
      /^(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:,?\s+(\d{4}))?$/i
    );
    if (dayFirst) {
      const d = parseInt(dayFirst[1], 10);
      const m = months[dayFirst[2].toLowerCase().slice(0, 3)];
      const y = dayFirst[3] ? parseInt(dayFirst[3], 10) : nearestYear(m, d);
      if (m && d >= 1 && d <= 31) {
        return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
      }
    }

    const parsed = new Date(trimmed);
    if (!Number.isNaN(parsed.getTime())) {
      const y = parsed.getFullYear();
      const m = parsed.getMonth() + 1;
      const d = parsed.getDate();
      return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    }
    return '';
  }

  function normalizeDateRange(dateFrom, dateTo) {
    let from = String(dateFrom || '').trim();
    let to = String(dateTo || '').trim();
    if (from && to && from > to) {
      const tmp = from;
      from = to;
      to = tmp;
    }
    return { from, to };
  }

  function isOrderDateInRange(rawDate, dateFrom, dateTo) {
    const { from, to } = normalizeDateRange(dateFrom, dateTo);
    if (!from && !to) return true;
    const iso = parseOrderDateToIso(rawDate);
    if (!iso) return false;
    if (from && iso < from) return false;
    if (to && iso > to) return false;
    return true;
  }

  function parseMoney(raw) {
    const text = String(raw || '').trim();
    if (!text) return { amount: 0, currency: 'USD', matched: false };

    let currency = 'USD';
    if (text.includes('£')) currency = 'GBP';
    else if (text.includes('€')) currency = 'EUR';
    else if (text.includes('CA$') || /\bCAD\b/i.test(text)) currency = 'CAD';
    else if (text.includes('AU$') || /\bAUD\b/i.test(text)) currency = 'AUD';
    else if (text.includes('PKR') || text.includes('Rs')) currency = 'PKR';

    const match = text
      .replace(/,/g, '')
      .match(/(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€]|PKR|Rs\.?|USD|GBP|EUR|CAD|AUD)\s*(-?\d+(?:\.\d+)?)|(-?\d+\.\d{2})\b/i);
    if (!match) {
      const cleaned = text.replace(/,/g, '').trim();
      if (/^-?\d+(?:\.\d+)?$/.test(cleaned)) {
        return { amount: parseFloat(cleaned), currency, matched: true };
      }
      const labeledNum = cleaned.match(/^(?:price|amount|total|subtotal|shipping|tax)\s*:?\s*(-?\d+(?:\.\d+)?)$/i);
      if (labeledNum) {
        return { amount: parseFloat(labeledNum[1]), currency, matched: true };
      }
      return { amount: 0, currency, matched: false };
    }
    const numStr = match[1] ?? match[2];
    return {
      amount: numStr ? parseFloat(numStr) : 0,
      currency,
      matched: Boolean(numStr),
    };
  }

  function isAddressHeading(line) {
    return /^(?:Ship\s*to|Shipping\s*(?:details|address|info|to)|Delivery\s*(?:address|details)|Deliver\s*to|Recipient|Address|Verified|Edit|Copy|Update\s*address)$/i.test(
      String(line || '').trim()
    );
  }

  const STATE_NAMES = Object.fromEntries((
    'AL Alabama|AK Alaska|AZ Arizona|AR Arkansas|CA California|CO Colorado|CT Connecticut|DE Delaware|' +
    'DC District of Columbia|FL Florida|GA Georgia|HI Hawaii|ID Idaho|IL Illinois|IN Indiana|IA Iowa|KS Kansas|' +
    'KY Kentucky|LA Louisiana|ME Maine|MD Maryland|MA Massachusetts|MI Michigan|MN Minnesota|MS Mississippi|' +
    'MO Missouri|MT Montana|NE Nebraska|NV Nevada|NH New Hampshire|NJ New Jersey|NM New Mexico|NY New York|' +
    'NC North Carolina|ND North Dakota|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|PR Puerto Rico|' +
    'RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VT Vermont|VA Virginia|' +
    'WA Washington|WV West Virginia|WI Wisconsin|WY Wyoming'
  ).split('|').map((s) => [s.slice(0, 2), s.slice(3).toLowerCase()]));

  // A buyer can type the state (or the ZIP code, or USA) in the city field too: "Springfield, CT" with the state CT is
  // the city Springfield.
  function cityName(text, state) {
    const code = String(state || '').toUpperCase();
    const parts = String(text || '').split(',').map((p) => p.trim()).filter(Boolean);
    const isCity = (part) => {
      const t = part.replace(/\s*\d{5}(?:-\d{4})?$/, '').replace(/\./g, '');
      return t && t.toUpperCase() !== code && t.toLowerCase() !== STATE_NAMES[code] && !US_COUNTRY.test(t);
    };
    while (parts.length > 1 && !isCity(parts[parts.length - 1])) parts.pop();
    return parts.join(', ');
  }

  // "Springfield, CT 06400" and "Springfield, CT, CT 06400" -> { city, state, zip }. null for any other line, also for a
  // street and a city on one line: a wrong address is never passed on.
  function usCityLine(line) {
    const m = /^(.+),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$/.exec(String(line || '').trim());
    const city = m ? cityName(m[1], m[2]) : '';
    return city && !city.includes(',') ? { city, state: m[2], zip: m[3] } : null;
  }

  function parseAddressLines(rawLines, buyerName) {
    const cleanBuyer = sanitizeBuyerName(buyerName).toLowerCase();
    const filtered = rawLines
      .map((l) => sanitizeBuyerName(l))
      .filter(
        (l) =>
          l &&
          !isAddressHeading(l) &&
          !isEmailLike(l) &&
          !isPhoneOrVerificationLine(l)
      );

    const firstLine = filtered[0] || '';
    // The list shows only the name and "Springfield, CT". That is no address: the opened order has it.
    if (
      filtered.length === 2 &&
      (/,\s*[A-Z]{2}$/.test(filtered[1]) || (usCityLine(filtered[1]) && filtered[0].toLowerCase() === cleanBuyer))
    ) {
      return { line1: '', city: '', state: '', zip: '', country: '', firstLine };
    }
    if (
      filtered.length > 2 &&
      ((cleanBuyer && filtered[0].toLowerCase() === cleanBuyer) ||
        (!/^\d+[A-Za-z]?\s+/.test(filtered[0]) &&
          !/^[NSEW]\d+\s+/i.test(filtered[0]) &&
          (/^\d+[A-Za-z]?\s+/.test(filtered[1]) || /^[NSEW]\d+\s+/i.test(filtered[1]))) ||
        (!isInvalidBuyerName(filtered[0]) && filtered.length >= 4))
    ) {
      filtered.shift();
    }

    const lines = [];
    for (const part of filtered) {
      if (lines.length > 0 && (part === ',' || /^,\s*/.test(part))) {
        lines[lines.length - 1] = `${lines[lines.length - 1]}${part}`.replace(/\s+,/g, ',');
        continue;
      }
      if (
        lines.length > 0 &&
        /^[A-Z]{2}\s+[\w-]+$/.test(part) &&
        (!/,/.test(lines[lines.length - 1]) || (US_STATE_ZIP.test(part) && !US_CITY_LINE.test(lines[lines.length - 1]))) &&
        lines.length >= 2
      ) {
        lines[lines.length - 1] = `${lines[lines.length - 1]}, ${part}`;
        continue;
      }
      if (
        lines.length > 0 &&
        /^\d{5}(?:-\d{4})?$/.test(part) &&
        /^[A-Z]{2}$/.test(lines[lines.length - 1])
      ) {
        lines[lines.length - 1] = `${lines[lines.length - 1]} ${part}`;
        if (lines.length >= 2 && !US_CITY_LINE.test(lines[lines.length - 2])) {
          const stZip = lines.pop();
          lines[lines.length - 1] = `${lines[lines.length - 1]}, ${stZip}`;
        }
        continue;
      }
      lines.push(part);
    }

    // A US address ends with its city line, or with the country below it. What comes after (an item's title) is not
    // part of it: taken along, it would move every part of the address one line.
    const clear = lines.findIndex((l, i) => i > 0 && usCityLine(l));
    const cityAt = clear > 0 ? clear : lines.findIndex((l, i) => i > 0 && US_CITY_LINE.test(l));
    if (cityAt > 0) lines.splice(cityAt + (US_COUNTRY.test(lines[cityAt + 1] || '') ? 2 : 1));

    if (lines.length === 0) return { line1: '', city: '', state: '', zip: '', country: '', firstLine };

    const country = lines.length >= 3 && !US_CITY_LINE.test(lines[lines.length - 1]) ? lines[lines.length - 1] : '';
    const cityStateZip = lines.length >= 2 ? lines[lines.length - (country ? 2 : 1)] : '';
    const line1 = lines.slice(0, Math.max(1, lines.length - (country ? 2 : 1))).join(', ');

    let city = '';
    let state = '';
    let zip = '';
    const normalizedCsz = cityStateZip.replace(/\s*,\s*,\s*/g, ', ').replace(/\s+/g, ' ').trim();
    const us = usCityLine(normalizedCsz);
    if (!us && lines.some((l) => US_CITY_LINE.test(l))) {
      // A US address whose city line is not clear, or has the street on it: a person has to look at it.
      return { line1, city: '', state: '', zip: '', country: '', firstLine };
    }
    const usMatch = normalizedCsz.match(/^([^,]+),\s*([A-Z]{2})\s+([\w-]+)$/);
    if (us) {
      ({ city, state, zip } = us);
    } else if (usMatch) {
      city = usMatch[1].trim();
      state = usMatch[2].trim();
      zip = usMatch[3].trim();
    } else {
      const parts = normalizedCsz.split(',').map((p) => p.trim()).filter(Boolean);
      city = parts[0] || '';
      if (parts[1]) {
        const tokens = parts[1].split(/\s+/);
        if (tokens.length >= 2) {
          state = tokens[0];
          zip = tokens.slice(1).join(' ');
        } else if (/^[A-Z]{2}$/.test(parts[1]) && parts[2]) {
          state = parts[1];
          zip = parts[2];
        } else {
          zip = parts[1];
        }
      }
    }
    return { line1, city, state, zip, country, firstLine };
  }

  function getAddressBlockLines(el) {
    if (!el) return [];
    const baseLines = getElementLines(el);
    if (
      baseLines.length >= 2 &&
      !(/^[A-Za-z][A-Za-z .'\-]{1,40}(?:,|\s+)\s*\d+\s+\S+/.test(baseLines[0]) && el.children.length >= 2)
    ) {
      return baseLines;
    }
    const childLines = [];
    for (const ch of Array.from(el.children)) {
      const inner = getElementLines(ch);
      for (const ln of inner) {
        if (ln) childLines.push(ln);
      }
    }
    return childLines.length >= 2 ? childLines : baseLines;
  }

  function extractAddressLinesFromCard(card, cardLines) {
    const addressEl = card.querySelector(
      '[data-test-id="shipping-address"], [data-test-id="shipping-details"], [data-test-id*="ship-to"], .shipping-address, .shipping-details, address, [data-region="shipping-address"]'
    );
    if (addressEl) {
      const lines = getAddressBlockLines(addressEl).filter((l) => !isAddressHeading(l) && !isPhoneOrVerificationLine(l));
      if (lines.length >= 2) {
        // Check if recipient shipping name sits right before <address>
        if (/^\d+[A-Za-z]?\s+/.test(lines[0]) || /^[NSEW]\d+\s+/i.test(lines[0]) || /^P\.?\s*O\.?\s*Box\b/i.test(lines[0])) {
          let prev = addressEl.previousElementSibling;
          for (let step = 0; step < 2 && prev; step++) {
            const pText = cleanText(prev);
            if (pText && !isAddressHeading(pText) && !isInvalidBuyerName(pText) && pText.length <= 60) {
              lines.unshift(pText);
              break;
            }
            prev = prev.previousElementSibling;
          }
        }
        return lines;
      }
    }

    for (let i = 0; i < cardLines.length; i++) {
      const line = cardLines[i];
      if (/^(?:Ship\s*to|Shipping\s*(?:details|address|info)|Deliver\s*to)\s*:?$/i.test(line)) {
        const collected = [];
        for (let j = i + 1; j < Math.min(cardLines.length, i + 10); j++) {
          const next = cardLines[j];
          if (
            /^(?:Order\s*total|Item\s*total|Item\s*sub|Subtotal|Sub-total|Shipping\s*cost|Sales\s*tax|Tax|Tracking|Carrier|Note|Gift|Ordered|Ship\s*by|SKU|Qty|Quantity|Message|Contact|Print|Cancel|More\s*actions)/i.test(
              next
            ) ||
            /^(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€])\s*\d/.test(next) ||
            isEmailLike(next)
          ) {
            break;
          }
          if (isAddressHeading(next) || isPhoneOrVerificationLine(next)) continue;
          collected.push(next);
        }
        if (collected.length >= 2) return collected;
      }
    }

    for (let i = 1; i < cardLines.length; i++) {
      const place = usCityLine(cardLines[i]);
      if (place && place.city.length >= 2 && place.city.length <= 40) {
        const start = Math.max(0, i - 2);
        const end = Math.min(cardLines.length, i + 2);
        const slice = cardLines.slice(start, end).filter((l) => !isUiActionText(l) && !isEmailLike(l) && !isPhoneOrVerificationLine(l));
        if (slice.length >= 2) return slice;
      }
    }

    return [];
  }

  function extractShippingRecipientName(card, cardLines, rawAddrLines) {
    const cleanAddr = (rawAddrLines || [])
      .map((l) => sanitizeBuyerName(l))
      .filter((l) => l && !isAddressHeading(l) && !isEmailLike(l) && !isPhoneOrVerificationLine(l));

    if (cleanAddr.length > 0 && !isInvalidBuyerName(cleanAddr[0]) && !/\d{2,}/.test(cleanAddr[0])) {
      return cleanAddr[0];
    }

    const shipBlock = card.querySelector(
      '[data-test-id="shipping-details"], [data-test-id="shipping-address"], [data-test-id*="ship-to"], [data-region="shipping-address"], .shipping-address, .shipping-details, [class*="shipping-address"], [class*="shippingAddress"], address'
    );
    if (shipBlock) {
      const sLines = getAddressBlockLines(shipBlock)
        .map((l) => sanitizeBuyerName(l))
        .filter((l) => l && !isAddressHeading(l) && !isEmailLike(l) && !isPhoneOrVerificationLine(l));
      if (sLines.length > 0 && !isInvalidBuyerName(sLines[0]) && !/\d{2,}/.test(sLines[0])) return sLines[0];
    }

    for (let i = 0; i < cardLines.length; i++) {
      const line = cardLines[i];
      const inlineShip = line.match(/^(?:Ship\s*to|Deliver\s*to|Recipient)\s*[:\-]?\s+(.+)$/i);
      if (inlineShip) {
        const cleaned = sanitizeBuyerName(inlineShip[1]);
        if (!isInvalidBuyerName(cleaned) && !/\d{2,}/.test(cleaned)) return cleaned;
      }
      if (/^(?:Ship\s*to|Shipping\s*(?:details|address|info)|Deliver\s*to|Recipient)\s*:?$/i.test(line)) {
        for (let j = i + 1; j < Math.min(cardLines.length, i + 5); j++) {
          const cand = sanitizeBuyerName(cardLines[j]);
          if (isAddressHeading(cand) || isPhoneOrVerificationLine(cand) || isEmailLike(cand)) continue;
          if (!isInvalidBuyerName(cand) && !/\d{2,}/.test(cand)) return cand;
          break;
        }
      }
    }

    return '';
  }

  function extractLabeledAmount(lines, labelRegex) {
    const moneyToken = /(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€]|PKR|Rs\.?|USD|GBP|EUR|CAD|AUD)\s*-?\d[\d,]*(?:\.\d+)?|-?\d[\d,]*\.\d{2}\s*(?:USD|GBP|EUR|CAD|AUD)/i;
    const stopNextLabel = /^(?:Order\s*total|Grand\s*total|Shipping|Delivery|Postage|Sales\s*tax|Tax|VAT|GST|Discount|Coupon|Total\s*paid|Buyer\s*paid)\b/i;
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (!labelRegex.test(line)) continue;
      if (/^Total\s+(?:items?|qty|quantity|pcs|pieces|weight)\b/i.test(line)) continue;
      if (/free\s+shipping/i.test(line)) return { amount: 0, currency: 'USD', matched: true };
      const inline = line.match(moneyToken);
      if (inline) return parseMoney(inline[0]);
      for (let offset = 1; offset <= 4; offset++) {
        const nextLine = lines[i + offset];
        if (!nextLine) break;
        if (offset > 1 && stopNextLabel.test(nextLine) && !labelRegex.test(nextLine)) break;
        if (/^free$/i.test(nextLine.trim())) return { amount: 0, currency: 'USD', matched: true };
        if (moneyToken.test(nextLine) || /^\d[\d,]*\.\d{2}$/.test(nextLine.trim())) {
          return parseMoney(nextLine);
        }
      }
    }
    return { amount: 0, currency: 'USD', matched: false };
  }

  function extractDateFromLines(lines, card) {
    const explicit = cleanText(
      card.querySelector('[data-test-id="order-date"], .order-date, time')
    );
    if (explicit) return resolveRelativeDate(explicit);

    const datePattern =
      /(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?(?:,?\s+\d{4})?|\d{4}-\d{2}-\d{2}|\d{1,2}\/\d{1,2}\/\d{2,4}/i;

    for (const line of lines) {
      if (/^(?:Ordered|Order\s*date|Placed)\b/i.test(line)) {
        const m = line.match(datePattern);
        if (m) return m[0];
      }
    }

    for (const line of lines) {  // "Ship by Dec 30, 2026 Ordered Dec 27, 2026" on one line
      const after = line.split(/\bOrdered\s+(?:on\s+)?(?=[A-Z\d])/i)[1];
      const m = after && after.match(datePattern);
      if (m && m.index === 0) return m[0];
    }

    for (const line of lines) {
      if (/(?:Ship\s*by|Dispatch\s*by|Deliver\s*by|Scheduled)/i.test(line)) continue;
      const m = line.match(datePattern);
      if (m) return m[0];
    }
    return '';
  }

  // "Ship by Jan 4, 2027 Ordered Jan 1, 2027" -> "Jan 4, 2027", "Ship today" -> that day; the "Ordered" day is never taken.
  function extractShipByFromLines(lines, card) {
    const explicit = cleanText(
      card.querySelector('[data-test-id="ship-by-date"], .ship-by-date, [data-test-id*="ship-by"]')
    ).replace(/^(?:Ship|Dispatch)\s+(?:by\b)?\s*:?\s*/i, '');
    const said = (explicit ? [`Ship by ${explicit}`, ...lines] : lines).map((line) =>
      line.replace(/\bOrdered\b(?:(?!\b(?:Ship|Dispatch)\b).)*/i, ' ').trim()
    );

    const datePattern =
      /(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?(?:,?\s+\d{4})?|\d{4}-\d{2}-\d{2}|\d{1,2}\/\d{1,2}\/\d{2,4}/i;
    for (const line of said) {
      const m = (line.split(/(?:Ship|Dispatch)\s+by\b/i)[1] || '').match(datePattern);
      if (m) return m[0];
    }
    for (const line of said) {
      const m = line.match(/^(?:Ship|Dispatch)\s+(?:by\s*:?\s*)?(today|tomorrow|yesterday|in\s+\d+\s+days?)\b/i);
      if (m) return resolveRelativeDate(m[1]);
    }
    return '';
  }

  function extractBuyerName(lines, card, shipRecipientName) {
    const explicitSelectors = card.querySelectorAll(
      '[data-test-id="buyer-name"], [data-test-id*="buyer-name"], .buyer-name, .address-name, [data-buyer-name], [class*="buyerName"], [class*="buyer-name"], [class*="recipient-name"]'
    );
    for (const el of Array.from(explicitSelectors)) {
      const val = sanitizeBuyerName(cleanText(el));
      if (!isInvalidBuyerName(val)) return val;
    }

    // Directly use the shipping recipient name from shipping details if present
    const cleanShip = sanitizeBuyerName(shipRecipientName);
    if (cleanShip && !isInvalidBuyerName(cleanShip)) {
      return cleanShip;
    }

    const profileEls = card.querySelectorAll(
      'a[href*="/people/"], button[data-buyer-id], a[href*="buyer_id="], a[href*="/messages/"], a[href*="with_user="]'
    );
    for (const el of Array.from(profileEls)) {
      const profileText = sanitizeBuyerName(cleanText(el));
      if (!isInvalidBuyerName(profileText)) return profileText;
    }

    const msgBtn = card.querySelector(
      'button[aria-label*="Message "], a[aria-label*="Message "], button[aria-label*="Contact "], a[aria-label*="Contact "]'
    );
    if (msgBtn) {
      const label = msgBtn.getAttribute('aria-label') || '';
      const m = label.match(/(?:Message|Contact)\s+(.+)/i);
      if (m) {
        const cleaned = sanitizeBuyerName(m[1]);
        if (!isInvalidBuyerName(cleaned)) return cleaned;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const inlineMatch = line.match(/^(?:Ordered\s+by|Purchased\s+by|Order\s+from|Buyer|Customer|Sold\s+to|Ship\s+to|From)\s*[:\-]?\s+(.+)$/i);
      if (inlineMatch) {
        const cleaned = sanitizeBuyerName(inlineMatch[1]);
        if (!isInvalidBuyerName(cleaned) && !/\d{2,}/.test(cleaned)) return cleaned;
      }
      const handleMatch = line.match(/^([A-Za-z][A-Za-z0-9 .'\-]{1,48}?)\s*\(@[A-Za-z0-9_.-]{2,30}\)$/);
      if (handleMatch) {
        const cleaned = sanitizeBuyerName(handleMatch[1]);
        if (!isInvalidBuyerName(cleaned)) return cleaned;
      }
      if (
        /^(?:Ordered\s+by|Purchased\s+by|Order\s+from|Buyer|Customer|Sold\s+to|From|Ship\s+to|Shipping\s+(?:details|address)|Deliver\s+to|Recipient)\s*:?$/i.test(
          line
        ) &&
        lines[i + 1]
      ) {
        for (let j = i + 1; j < Math.min(lines.length, i + 4); j++) {
          const candidate = sanitizeBuyerName(lines[j]);
          if (isAddressHeading(candidate) || isPhoneOrVerificationLine(candidate) || isEmailLike(candidate)) continue;
          if (!isInvalidBuyerName(candidate) && !/\d{2,}/.test(candidate)) {
            return candidate;
          }
          break;
        }
      }
      if (/^(?:View\s+)?(?:Order\s+history|Buyer\s+since|Past\s+orders?)\b/i.test(line) && i > 0) {
        const prev = sanitizeBuyerName(lines[i - 1]);
        if (
          prev.length >= 2 &&
          prev.length <= 50 &&
          !/\d{2,}/.test(prev) &&
          !/[$£€]/.test(prev) &&
          !isInvalidBuyerName(prev)
        ) {
          return prev;
        }
      }
    }

    for (let i = 1; i < lines.length; i++) {
      if (isEmailLike(lines[i])) {
        const prev = sanitizeBuyerName(lines[i - 1]);
        if (
          prev.length >= 2 &&
          prev.length <= 60 &&
          !/\d{2,}/.test(prev) &&
          !/[$£€]/.test(prev) &&
          !isInvalidBuyerName(prev)
        ) {
          return prev;
        }
      }
    }

    return 'Unknown Buyer';
  }

  function extractSkuFromLines(lines, container) {
    const explicit = cleanText(
      container.querySelector('[data-test-id="item-sku"], .item-sku, [data-sku]')
    ).replace(/^SKU\s*[:#]?\s*/i, '');
    if (explicit) return explicit;

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      const inline = line.match(/\bSKU\s*[:#\-]?\s*([A-Za-z0-9._\-\/]+(?:[ \t]+[A-Za-z0-9._\-\/]+)*)/i);
      if (inline && inline[1]) {
        return inline[1].replace(/\s*(?:Qty|Quantity|Size|Color|Price|Total).*$/i, '').trim();
      }
      if (/^SKU\s*:?$/i.test(line) && lines[i + 1]) {
        return lines[i + 1].trim();
      }
    }
    return '';
  }

  function extractQuantityFromContainer(container, lines) {
    const attrQty =
      container.getAttribute('data-quantity') ||
      container.getAttribute('data-qty') ||
      container.getAttribute('data-transaction-qty') ||
      '';
    if (/^\d{1,3}$/.test(attrQty.trim())) {
      const n = parseInt(attrQty.trim(), 10);
      if (n >= 1) return { quantity: n, matched: true };
    }

    const explicitEls = Array.from(
      container.querySelectorAll(
        '[data-test-id="item-qty"], [data-test-id*="qty"], [data-test-id*="quantity"], .item-qty, [class*="item-qty"], [class*="item-quantity"], [class*="qty-badge"], [class*="quantity-badge"], [data-quantity], [data-qty], [aria-label*="Quantity" i], [aria-label*="Qty" i]'
      )
    );
    for (const el of explicitEls) {
      if (isInsideNonItemSection(el)) continue;
      const directAttr = el.getAttribute('data-quantity') || el.getAttribute('data-qty') || '';
      if (/^\d{1,3}$/.test(directAttr.trim())) {
        const n = parseInt(directAttr.trim(), 10);
        if (n >= 1) return { quantity: n, matched: true };
      }
      const aria = (el.getAttribute('aria-label') || '').trim();
      const ariaM = aria.match(/(?:Qty|Quantity)\s*[:#\-]?\s*(\d{1,3})\b/i);
      if (ariaM) {
        const n = parseInt(ariaM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }
      const txt = cleanText(el);
      const txtM =
        txt.match(/^(?:Qty|Quantity)\s*[:#\-]?\s*\(?(\d{1,3})\)?\b/i) ||
        txt.match(/^[×x]?\s*(\d{1,3})\s*[×x]?$/i) ||
        txt.match(/\b(?:Qty|Quantity)\s*[:#\-]?\s*\(?(\d{1,3})\)?\b/i);
      if (txtM) {
        const n = parseInt(txtM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }
    }

    const badgeEls = Array.from(container.querySelectorAll('[class*="wt-badge"], [class*="badge"]'));
    for (const badge of badgeEls) {
      if (isInsideNonItemSection(badge)) continue;
      const bTxt = cleanText(badge);
      const bMatch = bTxt.match(/^[×x]?\s*(\d{1,2})\s*[×x]?$/i);
      if (bMatch && badge.parentElement && badge.parentElement.querySelector('img[src*="etsystatic.com"]')) {
        const n = parseInt(bMatch[1], 10);
        if (n >= 2) return { quantity: n, matched: true };
      }
    }

    if (container.tagName === 'TR') {
      const table = container.closest('table');
      if (table) {
        const headerRow = table.querySelector('thead tr, tr');
        if (headerRow && headerRow !== container) {
          const headers = Array.from(headerRow.children);
          const qtyColIdx = headers.findIndex((h) => /^(?:Qty|Quantity)\.?$/i.test(cleanText(h)));
          if (qtyColIdx >= 0 && container.children[qtyColIdx]) {
            const cellTxt = cleanText(container.children[qtyColIdx]);
            const cellM = cellTxt.match(/^[×x]?\s*(\d{1,3})\s*[×x]?$/i);
            if (cellM) {
              const n = parseInt(cellM[1], 10);
              if (n >= 1) return { quantity: n, matched: true };
            }
          }
        }
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;
      if (/^(?:Note\s+from\s+buyer|Buyer\s+note|Message\s*from\s*buyer|Gift\s*message)\b/i.test(line)) {
        continue;
      }

      const labelM = line.match(/(?:^|[|,•·\s(])(?:Qty|Quantity)\s*[:#\-]?\s*\(?(\d{1,3})\)?\b/i);
      if (labelM) {
        const n = parseInt(labelM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }

      if (/^(?:Qty|Quantity)\s*[:#\-]?$/i.test(line) && lines[i + 1]) {
        const nextM = lines[i + 1].trim().match(/^[×x]?\s*(\d{1,3})\s*[×x]?$/i);
        if (nextM) {
          const n = parseInt(nextM[1], 10);
          if (n >= 1) return { quantity: n, matched: true };
        }
      }

      const beforeCurrM = line.match(
        /\b(\d{1,3})\s*[×x]\s*(?:(?:US|CA|AU|NZ|HK|SG)?\s*[$£€]|PKR|Rs\.?|USD|GBP|EUR|CAD|AUD|\d[\d,]*\.\d{2}\b)/i
      );
      if (beforeCurrM) {
        const n = parseInt(beforeCurrM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }

      const afterCurrM = line.match(
        /(?:(?:US|CA|AU|NZ|HK|SG)?\s*[$£€]|PKR|Rs\.?|USD|GBP|EUR|CAD|AUD)\s*\d[\d,]*(?:\.\d+)?\s*[×x]\s*(\d{1,3})\b/i
      );
      if (afterCurrM) {
        const n = parseInt(afterCurrM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }

      const standM = line.match(/^(?:[×x]\s*(\d{1,3})|(\d{1,3})\s*[×x])$/i);
      if (standM) {
        const n = parseInt(standM[1] || standM[2], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }

      const numOnlyM = line.match(/^(\d{1,3})$/);
      if (numOnlyM && lines[i + 1] && /^[×x](?:\s|$)/i.test(lines[i + 1].trim())) {
        const n = parseInt(numOnlyM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }
      if (numOnlyM && i > 0 && /^(?:Qty|Quantity)\b/i.test(lines[i - 1].trim())) {
        const n = parseInt(numOnlyM[1], 10);
        if (n >= 1) return { quantity: n, matched: true };
      }
    }

    return { quantity: 1, matched: false };
  }

  function extractUnitPriceFromMultiplier(text) {
    const m1 = text.match(
      /\b\d{1,3}\s*[×x]\s*((?:(?:US|CA|AU|NZ|HK|SG)?\s*[$£€]|PKR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?)/i
    );
    if (m1) {
      const p = parseMoney(m1[1]);
      if (p.matched) return p;
    }
    const m2 = text.match(
      /((?:(?:US|CA|AU|NZ|HK|SG)?\s*[$£€]|PKR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?)\s*[×x]\s*\d{1,3}\b/i
    );
    if (m2) {
      const p = parseMoney(m2[1]);
      if (p.matched) return p;
    }
    return { amount: 0, currency: 'USD', matched: false };
  }

  function extractVariationsAndPersonalization(container, lines) {
    let variations = cleanText(
      container.querySelector('[data-test-id="item-variations"], .item-variations')
    );
    let personalization = cleanText(
      container.querySelector('[data-test-id="personalization"], .personalization')
    ).replace(/^Personalization\s*:\s*/i, '');

    const varParts = [];
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      if (!personalization) {
        const pInline = line.match(/^Personalization\s*:\s*(.+)$/i);
        if (pInline && pInline[1].trim()) {
          personalization = pInline[1].trim();
          continue;
        }
        if (/^Personalization\s*:?$/i.test(line) && lines[i + 1]) {
          personalization = lines[i + 1].trim();
          continue;
        }
      }
      if (
        !variations &&
        /^(?:Size|Color|Colour|Finish|Style|Material|Length|Width|Pattern|Option|Variant|Type|Pack|Font|Chain|Ring\s*size|Design|Metal|Flavor|Scent)\s*:\s*.+$/i.test(
          line
        )
      ) {
        varParts.push(line);
      }
    }

    if (!variations && varParts.length > 0) {
      variations = varParts.join(', ');
    }

    return { variations, personalization };
  }

  function isValidTitleCandidate(t, orderId) {
    if (!t || t.length < 3) return false;
    if (t.includes(orderId) || /^#?\d{8,12}$/.test(t)) return false;
    if (/^[\d\s.,$£€+\-×x]+$/.test(t)) return false;
    if (isEmailLike(t)) return false;
    if (isUiActionText(t)) return false;
    if (/^(?:US\$|CA\$|AU\$|[$£€]|PKR|Rs\.?)\s*-?\d/.test(t)) return false;
    if (/^(?:\d+\s*[×x]\s*)?(?:US\$|CA\$|AU\$|[$£€]|PKR)\s*\d/.test(t)) return false;
    if (/^(?:Ordered|Shipped|Delivered|Completed|Canceled|Cancelled)(?:\s+(?:on|by|today|yesterday)\b.*)?$/i.test(t)) return false;
    if (/^(?:Open|In\s*progress|Unshipped|Not\s*shipped|No\s*tracking|Ship\s*by\b.*)$/i.test(t)) return false;
    if (/^(?:Note\s*from\s*buyer|Buyer\s*note|Message\s*from\s*buyer|Gift\s*message)\b/i.test(t)) return false;
    if (/^(?:Size|Color|Colour|Finish|Style|Material|Length|Pattern|Option|Variant|Personalization|SKU|Qty|Quantity)\s*:/i.test(t)) return false;
    if (/^(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+\d{4}|\d{4}[-\/]\d{1,2}[-\/]\d{1,2}|\d{1,2}[-\/]\d{1,2}[-\/]\d{2,4}|Today|Yesterday)$/i.test(t)) return false;
    if (/^(?:Subtotal|Item\s*total|Items?\s*subtotal|Merchandise\s*total|Order\s*total|Grand\s*total|Total|Shipping(?:\s*(?:cost|fee|total))?|Delivery|Tax|Sales\s*tax|VAT|GST|Discount|Promo(?:\s*code)?|Coupon)(?:\s*\([^)]*\))?(?:\s*[:\-]|$)/i.test(t)) return false;
    if (/^(?:Ship\s*to|Shipping\s*(?:details|address)|Ordered\s+by|Purchased\s+by|Order\s+from|Buyer|Customer|Sold\s+to)\s*:?$/i.test(t)) return false;
    return true;
  }

  function extractTitleFromItem(itemEl, itemLines, orderId) {
    const explicitMatches = Array.from(
      itemEl.querySelectorAll(
        '[data-test-id="item-title"], .item-title, a[href*="/listing/"], a[href*="/transaction/"], a[href*="/tools/listings/"]'
      )
    );
    for (const el of explicitMatches) {
      if (isInsideNonItemSection(el)) continue;
      const t = cleanText(el);
      if (isValidTitleCandidate(t, orderId)) return t;
    }

    const candidateEls = Array.from(itemEl.querySelectorAll('a, h3, h4, strong, p, span'));
    for (const el of candidateEls) {
      if (isInsideNonItemSection(el)) continue;
      const href = (el.getAttribute('href') || '').toLowerCase();
      if (href.startsWith('mailto:') || href.startsWith('tel:')) continue;
      const t = cleanText(el);
      if (isValidTitleCandidate(t, orderId) && t.length <= 220 && t.length >= 4) {
        return t;
      }
    }

    const imgs = Array.from(itemEl.querySelectorAll('img[src*="etsystatic.com"], img[alt]'));
    for (const img of imgs) {
      if (isInsideNonItemSection(img) || isAvatarOrNonItemMedia(img)) continue;
      const imgAlt = (img.getAttribute('alt') || '').trim();
      if (isValidTitleCandidate(imgAlt, orderId)) return imgAlt;
    }

    const nonItemLines = new Set();
    for (const nonEl of Array.from(
      itemEl.querySelectorAll('address, [data-test-id*="address"], [data-test-id*="buyer-note"], .buyer-note, [class*="buyer-note"], [class*="shipping-address"]')
    )) {
      for (const l of getAddressBlockLines(nonEl)) nonItemLines.add(l);
      for (const l of getElementLines(nonEl)) nonItemLines.add(l);
    }

    for (let i = 1; i < itemLines.length; i++) {
      if (!/^SKU\b/i.test(itemLines[i])) continue;
      let above = i - 1;
      while (above > 0 && /^(?:Qty|Quantity)\s*[:#]?\s*\d+$/i.test(itemLines[above])) above--;  // name, quantity, SKU
      if (!nonItemLines.has(itemLines[above]) && isValidTitleCandidate(itemLines[above], orderId)) return itemLines[above];
    }

    for (const line of itemLines) {
      if (!nonItemLines.has(line) && isValidTitleCandidate(line, orderId)) {
        return line;
      }
    }
    return '';
  }

  function isPhantomNoteOrMetaBlock(el) {
    if (isInsideNonItemSection(el)) return true;
    if (el.querySelector('a[href*="/listing/"], a[href*="/transaction/"], a[href*="/tools/listings/"]')) {
      return false;
    }
    const txt = cleanText(el);
    if (!txt) return true;
    if (
      /^(?:Note\s*from\s*buyer|Buyer\s*note|Message\s*from\s*buyer|Gift\s*message|Private\s*note|Ship\s*to|Shipping\s*(?:details|address)|Order\s*history|View\s*order\s*history)\b/i.test(
        txt
      )
    ) {
      return true;
    }
    return false;
  }

  function getListingKeyFromAnchor(a) {
    const href = a.getAttribute('href') || '';
    const m = href.match(/\/(?:listing|transaction|tools\/listings)\/(\d+)/i);
    if (m) return m[1];
    const txAttr = a.getAttribute('data-transaction-id') || '';
    if (txAttr) return 'tx:' + txAttr;
    return href.split('?')[0];
  }

  function findItemContainers(card, orderId) {
    const explicitRaw = Array.from(
      card.querySelectorAll(
        '[data-test-id="order-item"], .order-item, .transaction-item, [data-transaction-id]'
      )
    ).filter((el) => !isPhantomNoteOrMetaBlock(el));
    const explicit = explicitRaw.filter(
      (el) => !explicitRaw.some((other) => other !== el && el.contains(other))
    );
    if (explicit.length > 0) return explicit;

    let anchors = Array.from(
      card.querySelectorAll('a[href*="/listing/"], a[href*="/transaction/"], a[href*="/tools/listings/"]')
    ).filter((a) => !isInsideNonItemSection(a));

    if (anchors.length === 0) {
      anchors = Array.from(card.querySelectorAll('img[src*="etsystatic.com"]')).filter(
        (img) => !isInsideNonItemSection(img) && !isAvatarOrNonItemMedia(img)
      );
    }

    const rawContainers = [];
    const seen = new Set();

    for (const a of anchors) {
      const key = getListingKeyFromAnchor(a);
      let candidate = a.parentElement && a.parentElement !== card ? a.parentElement : a;
      let cur = candidate;

      while (cur && cur !== card && cur.tagName !== 'BODY' && cur.tagName !== 'HTML') {
        const tag = cur.tagName;
        if (tag === 'UL' || tag === 'OL' || tag === 'TBODY' || tag === 'TABLE') break;
        const txt = cur.textContent || '';
        if (
          txt.includes('#' + orderId) ||
          /\bOrder\s*total\b/i.test(txt) ||
          /\bGrand\s*total\b/i.test(txt) ||
          Boolean(cur.querySelector('address'))
        ) {
          break;
        }

        const innerLinks = Array.from(
          cur.querySelectorAll('a[href*="/listing/"], a[href*="/transaction/"], a[href*="/tools/listings/"]')
        ).filter((l) => !isInsideNonItemSection(l));
        const distinctKeys = new Set(innerLinks.map(getListingKeyFromAnchor).filter(Boolean));
        if (distinctKeys.size > 1) break;

        const textLinks = innerLinks.filter((l) => cleanText(l).length >= 3);
        if (textLinks.length > 1) break;

        const innerImgs = Array.from(cur.querySelectorAll('img[src*="etsystatic.com"]')).filter(
          (img) => !isInsideNonItemSection(img) && !isAvatarOrNonItemMedia(img)
        );
        if (innerImgs.length > 1) break;

        const qtyMatches = txt.match(
          /\b(?:Qty|Quantity)\s*[:#\-]?\s*\d+|\b\d{1,3}\s*[×x]\s*(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)|(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?\s*[×x]\s*\d{1,3}\b/gi
        );
        if (qtyMatches && qtyMatches.length > 1) break;

        candidate = cur;
        cur = cur.parentElement;
      }

      if (candidate && candidate !== card && !seen.has(candidate) && !isPhantomNoteOrMetaBlock(candidate)) {
        seen.add(candidate);
        rawContainers.push({ el: candidate, key });
      }
    }

    const textKeys = new Set(
      rawContainers.filter((c) => cleanText(c.el).length >= 3 && c.key).map((c) => c.key)
    );
    const filtered = rawContainers
      .filter((c) => !(cleanText(c.el).length < 3 && c.key && textKeys.has(c.key)))
      .map((c) => c.el);

    return filtered.filter((el) => !filtered.some((other) => other !== el && el.contains(other)));
  }

  function extractOrderStatus(card, cardLines, trackingNumber) {
    const explicitBadge = cleanText(
      card.querySelector('[data-test-id="order-status"], .order-status, .status-label, [class*="status-badge"]')
    ).toLowerCase();

    if (explicitBadge) {
      if (/\bcancel(?:ed|led)\b/.test(explicitBadge) && !/cancel\s+order/.test(explicitBadge)) {
        return 'Canceled';
      }
      if (/\b(?:complete|completed|delivered)\b/.test(explicitBadge)) return 'Completed';
      if (/\b(?:shipped|dispatched|in transit|pre-transit)\b/.test(explicitBadge)) return 'Shipped';
      if (/\b(?:open|in progress|new|unshipped|not shipped)\b/.test(explicitBadge)) return 'Open';
    }

    for (const rawLine of cardLines) {
      const line = rawLine.trim().toLowerCase();
      if (/(?:cancel\s+(?:order|item|label|this)|request\s+cancellation|how\s+to\s+cancel)/.test(line)) {
        continue;
      }
      if (
        /^(?:canceled|cancelled)(?:\s+on\b|\s+by\b|$)/.test(line) ||
        /^status\s*[:\-]\s*cancel/.test(line) ||
        /\border\s+cancel(?:ed|led)\b/.test(line)
      ) {
        return 'Canceled';
      }
    }

    for (const rawLine of cardLines) {
      const line = rawLine.trim().toLowerCase();
      if (/^(?:completed|delivered)(?:\s+on\b|$)/.test(line) || /\bdelivered\s+on\b/.test(line)) {
        return 'Completed';
      }
      if (/^(?:shipped|dispatched|in\s+transit|pre-transit)(?:\s+on\b|$)/.test(line) || /\bshipped\s+on\b/.test(line)) {
        return 'Shipped';
      }
    }

    if (trackingNumber) return 'Shipped';
    return 'Open';
  }

  function extractEmbeddedReceiptsMap(doc) {
    const receiptMap = new Map();
    const scripts = Array.from(doc.querySelectorAll('script[type="application/json"], script:not([src])'));

    function walk(obj, depth) {
      if (!obj || typeof obj !== 'object' || depth > 14) return;
      if (Array.isArray(obj)) {
        for (const item of obj) walk(item, depth + 1);
        return;
      }
      if (obj.receipt_id && (Array.isArray(obj.transactions) || obj.buyer_user_id || obj.grandtotal || obj.name)) {
        receiptMap.set(String(obj.receipt_id), obj);
      }
      if (obj.order_id && (Array.isArray(obj.transactions) || obj.buyer_name || obj.grandtotal)) {
        receiptMap.set(String(obj.order_id), obj);
      }
      for (const key of Object.keys(obj)) {
        const val = obj[key];
        if (val && typeof val === 'object') walk(val, depth + 1);
      }
    }

    for (const script of scripts) {
      const txt = script.textContent || '';
      if (!txt.includes('receipt_id') && !txt.includes('order_id')) continue;
      try {
        if (script.getAttribute('type') === 'application/json') {
          walk(JSON.parse(txt), 0);
        } else {
          const jsonMatches = txt.match(/\{[\s\S]*?"receipt_id"[\s\S]*?\}/g);
          if (jsonMatches) {
            for (const jm of jsonMatches.slice(0, 10)) {
              try {
                walk(JSON.parse(jm), 0);
              } catch {}
            }
          }
        }
      } catch {}
    }

    try {
      if (window.__INITIAL_STATE__) walk(window.__INITIAL_STATE__, 0);
      if (window.Etsy && window.Etsy.Context) walk(window.Etsy.Context, 0);
    } catch {}

    return receiptMap;
  }

  // What Etsy puts around the list of orders: the menu, the tabs, the search box, the buttons for selected orders.
  const AROUND_ORDERS =
    'nav, main, h1, [role="navigation"], [role="main"], [role="tablist"], [role="search"], input[type="search"], ' +
    'input[placeholder*="search" i], input[aria-label*="search" i]';

  function hasPageAroundOrders(el) {
    if (el.matches(AROUND_ORDERS) || el.querySelector(AROUND_ORDERS)) return true;
    const names = [];
    for (const c of Array.from(el.querySelectorAll('a, button, [role="tab"], [role="button"]'))) {
      const href = c.getAttribute('href') || '';
      if (/\/your\/(?:orders\/sold|account|shops|listings)/.test(href) && !/\d{8,12}/.test(href)) return true;
      names.push(cleanText(c) || c.getAttribute('aria-label') || '');
    }
    return names.some((n) => /^(?:search|get shipping labels)$/i.test(n)) ||
      (names.some((n) => /^all$/i.test(n)) && names.some((n) => /^completed\b/i.test(n)));
  }

  function findAllOrderCards(doc) {
    const explicitCards = Array.from(
      doc.querySelectorAll('article[data-order-id], [data-test-id="order-card"], .order-group')
    );
    if (explicitCards.length > 0) {
      const mapped = [];
      const seenIds = new Set();
      for (const card of explicitCards) {
        const attrId = card.getAttribute('data-order-id') || card.getAttribute('data-receipt-id') || '';
        const text = card.textContent || '';
        const idMatch = attrId ? attrId.match(/\b(\d{8,12})\b/) : text.match(/#\s?(\d{9,11})\b/) || text.match(/\b(\d{8,12})\b/);
        const orderId = idMatch ? idMatch[1] : '';
        if (orderId && !seenIds.has(orderId)) {
          seenIds.add(orderId);
          mapped.push({ orderId, card });
        }
      }
      // A box with more than one order in it (all that ship on one day) is not one order's box: then look order by order.
      const inBoxes = explicitCards.flatMap((card) => (card.textContent || '').match(/#\d{9,11}\b/g) || []);
      if (mapped.length > 0 && inBoxes.every((id) => seenIds.has(id.slice(1)))) return mapped;
    }

    const idAnchors = new Map();
    const registerAnchor = (id, el) => {
      if (!/^\d{8,12}$/.test(id)) return;
      if (!idAnchors.has(id)) idAnchors.set(id, []);
      idAnchors.get(id).push(el);
    };

    for (const el of Array.from(doc.querySelectorAll('[data-order-id], [data-receipt-id]'))) {
      const id = el.getAttribute('data-order-id') || el.getAttribute('data-receipt-id') || '';
      const m = id.match(/\b(\d{8,12})\b/);
      if (m) registerAnchor(m[1], el);
    }

    for (const input of Array.from(doc.querySelectorAll('input[type="checkbox"][value]'))) {
      const val = input.value || '';
      if (/^\d{8,12}$/.test(val)) registerAnchor(val, input);
    }

    for (const link of Array.from(
      doc.querySelectorAll('a[href*="/your/orders/"], a[href*="receipt_id="], a[href*="order_id="], a[href*="/receipt/"]')
    )) {
      const href = link.getAttribute('href') || '';
      const hrefMatch = href.match(/(?:order_id=|receipt_id=|\/orders\/|\/receipt\/)(\d{8,12})\b/);
      const textMatch = cleanText(link).match(/#?(\d{8,12})\b/);
      const id = hrefMatch?.[1] || textMatch?.[1];
      if (id) registerAnchor(id, link);
    }

    if (doc.body) {
      const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const parentEl = node.parentElement;
        if (!parentEl || parentEl.closest('script, style, noscript, header, nav')) continue;
        const txt = node.nodeValue || '';
        const matches = txt.match(/#\d{9,11}\b/g);
        if (matches) {
          for (const m of matches) {
            registerAnchor(m.slice(1), parentEl);
          }
        }
      }
    }

    const allIds = Array.from(idAnchors.keys());
    const results = [];

    for (const orderId of allIds) {
      const anchors = idAnchors.get(orderId) || [];
      let bestCard = null;

      for (const anchor of anchors) {
        let el = anchor;
        let candidate = anchor;
        let nextToOther = false;
        while (el && el.tagName !== 'BODY' && el.tagName !== 'HTML') {
          const text = el.textContent || '';
          let otherCount = 0;
          for (const otherId of allIds) {
            if (otherId !== orderId && text.includes(otherId)) {
              otherCount += 1;
              break;
            }
          }
          if (otherCount > 0) {
            nextToOther = true;
            break;
          }
          candidate = el;
          el = el.parentElement;
        }
        if (!nextToOther) {
          // The only order on the page: no other order ends its box, which is now the whole page with its menu.
          candidate = anchor;
          for (el = anchor; el && el.tagName !== 'BODY' && el.tagName !== 'HTML' && !hasPageAroundOrders(el); el = el.parentElement) {
            candidate = el;
          }
        }
        if (!bestCard || (candidate.textContent || '').length > (bestCard.textContent || '').length) {
          bestCard = candidate;
        }
      }

      if (bestCard) {
        results.push({ orderId, card: bestCard });
      }
    }

    return results;
  }

  function formatUnixTimestamp(ts) {
    if (!ts) return '';
    const d = new Date(Number(ts) * 1000);
    if (Number.isNaN(d.getTime())) return '';
    return d.toISOString().slice(0, 10);
  }

  // The New York day of the order time in Etsy's own data, or '' when it has none. The day that the page shows can follow
  // the clock of the laptop: in Pakistan an order of the evening in New York is one of the next day.
  function exactOrderDay(receipt) {
    for (const key of ['create_timestamp', 'created_timestamp', 'created_tsz', 'creation_tsz', 'order_date']) {
      let seconds = Number(receipt?.[key]);
      if (seconds > 1e11) seconds /= 1000;
      if (!(seconds > 1e9 && seconds < 1e10)) continue;
      const timeZone = seconds % 86400 === 0 ? 'UTC' : 'America/New_York';  // midnight UTC is a day without a time
      return new Date(seconds * 1000).toLocaleDateString('sv-SE', { timeZone });
    }
    return '';
  }

  function moneyFieldToNumber(val) {
    if (val == null) return 0;
    if (typeof val === 'number') return val;
    if (typeof val === 'string') return parseFloat(val) || 0;
    if (typeof val === 'object' && val.amount != null) {
      return Number((Number(val.amount) / (Number(val.divisor) || 100)).toFixed(2));
    }
    return 0;
  }

  function extractOrdersFromDocument(doc) {
    const cards = findAllOrderCards(doc);
    const embeddedMap = extractEmbeddedReceiptsMap(doc);
    const rows = [];

    for (const { orderId, card } of cards) {
      const cardLines = getElementLines(card);
      const jsonReceipt = embeddedMap.get(String(orderId)) || null;

      const detailLinkEl = card.querySelector(
        'a[href*="/your/orders/"][href*="' + orderId + '"], a[href*="order_id=' + orderId + '"], a[href*="receipt_id=' + orderId + '"]'
      );
      const detailUrl = detailLinkEl ? detailLinkEl.getAttribute('href') : '';

      const exactDay = exactOrderDay(jsonReceipt);
      if (exactDay) exactDays.add(String(orderId));
      const orderDate = exactDay || extractDateFromLines(cardLines, card) || String(jsonReceipt?.order_date || '');

      let shipByDate = extractShipByFromLines(cardLines, card);
      if (!shipByDate && jsonReceipt?.expected_ship_date) {
        shipByDate = formatUnixTimestamp(jsonReceipt.expected_ship_date);
      }

      let trackingNumber = realTracking(cleanText(
        card.querySelector('[data-test-id="tracking-number"], .tracking-number') || card.querySelector('a[href*="track"]:not([href*="/listing"])')
      ));
      if (!trackingNumber) {
        const trMatch = cardLines.join('\n').match(/\bTracking\s*(?:number|#)?\s*[:#]?\s*([A-Z0-9-]{8,36})\b/i);
        if (trMatch) trackingNumber = realTracking(trMatch[1]);
      }
      if (!trackingNumber && Array.isArray(jsonReceipt?.shipments) && jsonReceipt.shipments[0]) {
        trackingNumber = jsonReceipt.shipments[0].tracking_code || '';
      }

      let status = extractOrderStatus(card, cardLines, trackingNumber);
      if (jsonReceipt?.status) {
        const jsStatus = String(jsonReceipt.status).toLowerCase();
        if (jsStatus.includes('cancel')) status = 'Canceled';
        else if (jsStatus.includes('complete') || jsStatus.includes('delivered')) status = 'Completed';
        else if (/^(?:shipped|dispatched)/.test(jsStatus) || jsonReceipt.is_shipped) status = 'Shipped';
      }

      const rawAddrLines = extractAddressLinesFromCard(card, cardLines);
      const shipRecipientName = extractShippingRecipientName(card, cardLines, rawAddrLines);
      let buyerName = sanitizeBuyerName(extractBuyerName(cardLines, card, shipRecipientName));
      if ((!buyerName || isInvalidBuyerName(buyerName)) && jsonReceipt) {
        buyerName = sanitizeBuyerName(jsonReceipt.name || jsonReceipt.buyer_name) || 'Unknown Buyer';
      }
      const addr = parseAddressLines(rawAddrLines, buyerName);
      if (!addr.line1 && jsonReceipt) {
        addr.line1 = [jsonReceipt.first_line, jsonReceipt.second_line].filter(Boolean).join(', ');
        addr.city = cityName(jsonReceipt.city, jsonReceipt.state) || addr.city;
        addr.state = jsonReceipt.state || addr.state;
        addr.zip = jsonReceipt.zip || addr.zip;
        addr.country = jsonReceipt.country_name || jsonReceipt.country_iso || addr.country;
      }

      const explicitUser = cleanText(
        card.querySelector('[data-test-id="buyer-username"], .buyer-username')
      ).replace(/^@/, '');
      const atMatch = cardLines.join(' ').match(/(?:^|\s)@([A-Za-z0-9_.-]{3,30})\b/);
      const buyerUsername =
        explicitUser || (atMatch ? atMatch[1] : '') || jsonReceipt?.buyer_username || '';

      const explicitTotal = parseMoney(
        cleanText(card.querySelector('[data-test-id="order-total"], .order-total, .total-price'))
      );
      const labeledTotal = extractLabeledAmount(
        cardLines,
        /^(?:Order\s*total|Grand\s*total|Buyer\s*paid|Total)\b/i
      );
      let totalParsed = explicitTotal.matched ? explicitTotal : labeledTotal;
      if (!totalParsed.matched && jsonReceipt?.grandtotal) {
        totalParsed = {
          amount: moneyFieldToNumber(jsonReceipt.grandtotal),
          currency: jsonReceipt.grandtotal.currency_code || 'USD',
          matched: true,
        };
      }

      const explicitSubtotal = parseMoney(
        cleanText(card.querySelector('[data-test-id="item-subtotal"], [data-test-id="subtotal"], .item-subtotal, .subtotal'))
      );
      const labeledSubtotal = extractLabeledAmount(
        cardLines,
        /^(?:Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Order\s*sub\s*-?total|Merchandise\s*sub\s*-?total|Sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?total|Item\(s\)\s*total)\b/i
      );
      let cardSubtotal = explicitSubtotal.matched ? explicitSubtotal : labeledSubtotal;
      if (!cardSubtotal.matched && jsonReceipt?.subtotal) {
        cardSubtotal = {
          amount: moneyFieldToNumber(jsonReceipt.subtotal),
          currency: jsonReceipt.subtotal.currency_code || totalParsed.currency || 'USD',
          matched: true,
        };
      }

      const explicitShipping = parseMoney(
        cleanText(card.querySelector('[data-test-id="shipping-cost"], .shipping-cost'))
      );
      const labeledShipping = extractLabeledAmount(cardLines, /^(?:Shipping|Delivery|Postage)\b/i);
      let shippingParsed = explicitShipping.matched ? explicitShipping : labeledShipping;
      if (!shippingParsed.matched && jsonReceipt?.total_shipping_cost) {
        shippingParsed = {
          amount: moneyFieldToNumber(jsonReceipt.total_shipping_cost),
          currency: totalParsed.currency || 'USD',
          matched: true,
        };
      }

      const explicitTax = parseMoney(
        cleanText(card.querySelector('[data-test-id="tax-amount"], .tax-amount'))
      );
      const labeledTax = extractLabeledAmount(cardLines, /^(?:Sales\s*tax|Tax|VAT|GST)\b/i);
      let taxParsed = explicitTax.matched ? explicitTax : labeledTax;
      if (!taxParsed.matched && jsonReceipt?.total_tax_cost) {
        taxParsed = {
          amount: moneyFieldToNumber(jsonReceipt.total_tax_cost),
          currency: totalParsed.currency || 'USD',
          matched: true,
        };
      }

      let carrier = cleanText(card.querySelector('[data-test-id="carrier"], .shipping-carrier'));
      if (!carrier && Array.isArray(jsonReceipt?.shipments) && jsonReceipt.shipments[0]) {
        carrier = jsonReceipt.shipments[0].carrier_name || '';
      }

      let giftMessage = cleanText(
        card.querySelector('[data-test-id="gift-message"], .gift-message')
      ).replace(/^Gift message:\s*/i, '');
      if (!giftMessage) {
        for (let i = 0; i < cardLines.length; i++) {
          const gm = cardLines[i].match(/^Gift\s+message\s*:\s*(.+)$/i);
          if (gm) { giftMessage = gm[1].trim(); break; }
          if (/^Gift\s+message\s*:?$/i.test(cardLines[i]) && cardLines[i + 1]) {
            giftMessage = cardLines[i + 1].trim(); break;
          }
        }
      }
      if (!giftMessage && jsonReceipt?.gift_message) giftMessage = jsonReceipt.gift_message;

      let buyerNote = cleanText(
        card.querySelector('[data-test-id="buyer-note"], .buyer-note, [data-test-id*="note"]')
      ).replace(/^Note from buyer:\s*/i, '');
      if (!buyerNote) {
        for (let i = 0; i < cardLines.length; i++) {
          const bn = cardLines[i].match(/^(?:Note\s+from\s+buyer|Buyer\s+note|Message\s+from\s+buyer)\s*:\s*(.+)$/i);
          if (bn) { buyerNote = bn[1].trim(); break; }
          if (/^(?:Note\s+from\s+buyer|Buyer\s+note|Message\s+from\s+buyer)\s*:?$/i.test(cardLines[i]) && cardLines[i + 1]) {
            buyerNote = cardLines[i + 1].trim(); break;
          }
        }
      }
      if (!buyerNote && jsonReceipt?.message_from_buyer) buyerNote = jsonReceipt.message_from_buyer;

      const nonUnitPriceLineRegex =
        /^(?:Order\s*total|Grand\s*total|Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?total|Item\(s\)\s*total|Sub\s*-?total|Shipping|Delivery|Postage|Sales\s*tax|Tax|VAT|GST|Discount|Promo|Coupon|You\s*saved|Save\b|Was\b|Original\s*price|Buyer\s*paid|Total\s*paid|Total\b)/i;

      const itemNodes = findItemContainers(card, orderId);
      const jsonTxs = Array.isArray(jsonReceipt?.transactions) ? jsonReceipt.transactions : [];

      if (itemNodes.length === 0 || (jsonTxs.length > itemNodes.length && jsonTxs.length > 1)) {
        const txList = jsonTxs.length > 0 ? jsonTxs : [{}];
        for (let tIdx = 0; tIdx < txList.length; tIdx++) {
          const tx0 = txList[tIdx] || {};
          const title = (tIdx === 0 ? extractTitleFromItem(card, cardLines, orderId) : '') || tx0.title || 'Etsy Order Item';
          const sku = (tIdx === 0 ? extractSkuFromLines(cardLines, card) : '') || tx0.sku || '';
          const varPers = tIdx === 0 ? extractVariationsAndPersonalization(card, cardLines) : { variations: '', personalization: '' };

          const cardQtyRes = tIdx === 0 ? extractQuantityFromContainer(card, cardLines) : { quantity: 1, matched: false };
          const cardJoined = cardLines.join('\n');
          let qtyMatched = Boolean(Number(tx0.quantity)) || cardQtyRes.matched;
          let quantity = Number(tx0.quantity) || (tIdx === 0 ? cardQtyRes.quantity : 1);

          const explicitUnit = parseMoney(
            cleanText(card.querySelector('[data-test-id="item-price"], .item-price'))
          );
          const multUnit = tIdx === 0 ? extractUnitPriceFromMultiplier(cardJoined) : { amount: 0, currency: 'USD', matched: false };
          let itemSubtotal = txList.length === 1 && cardSubtotal.matched ? cardSubtotal.amount : 0;
          let itemPrice = tx0.price
            ? moneyFieldToNumber(tx0.price)
            : tIdx === 0 && explicitUnit.matched
              ? explicitUnit.amount
              : multUnit.matched
                ? multUnit.amount
                : 0;
          let detectedCurrency =
            totalParsed.currency || cardSubtotal.currency || explicitUnit.currency || multUnit.currency;

          if (itemPrice === 0 && itemSubtotal === 0 && totalParsed.amount === 0 && txList.length === 1) {
            const standaloneAmounts = cardLines
              .filter((l) => /^(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?$/i.test(l.trim()))
              .map((l) => parseMoney(l))
              .filter((p) => p.matched && p.amount > 0);
            if (standaloneAmounts.length > 0) {
              itemPrice = standaloneAmounts[0].amount;
              detectedCurrency = standaloneAmounts[0].currency;
            }
          }

          if (!qtyMatched && itemPrice > 0 && itemSubtotal > itemPrice) {
            const ratio = itemSubtotal / itemPrice;
            if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
              quantity = Math.round(ratio);
              qtyMatched = true;
            }
          }

          if (itemSubtotal === 0 && itemPrice > 0) {
            itemSubtotal = Number((itemPrice * quantity).toFixed(2));
          } else if (itemSubtotal > 0 && (itemPrice === 0 || (quantity > 1 && Math.abs(itemPrice * quantity - itemSubtotal) > 0.02))) {
            itemPrice = Number((itemSubtotal / Math.max(1, quantity)).toFixed(2));
          } else if (itemSubtotal === 0 && itemPrice === 0 && totalParsed.amount > 0 && txList.length === 1) {
            itemSubtotal = Math.max(
              0,
              Number((totalParsed.amount - shippingParsed.amount - taxParsed.amount).toFixed(2))
            );
            itemPrice = Number((itemSubtotal / Math.max(1, quantity)).toFixed(2));
          }

          rows.push({
            orderId,
            orderDate,
            shipByDate,
            status,
            buyerName,
            buyerUsername,
            shipAddressLine1: addr.line1,
            shipCity: addr.city,
            shipState: addr.state,
            shipZip: addr.zip,
            shipCountry: addr.country,
            itemTitle: title,
            sku,
            variations: varPers.variations,
            personalization: varPers.personalization,
            quantity,
            itemPrice,
            itemSubtotal,
            shippingCost: shippingParsed.amount,
            taxAmount: taxParsed.amount,
            orderTotal:
              totalParsed.amount ||
              Number((itemSubtotal + shippingParsed.amount + taxParsed.amount).toFixed(2)),
            currency: detectedCurrency,
            trackingNumber,
            carrier,
            giftMessage,
            buyerNote,
            _detailUrl: detailUrl,
            _itemIdx: tIdx,
            _txId: tx0.transaction_id ? String(tx0.transaction_id) : '',
            _qtyMatched: qtyMatched,
          });
        }
      } else {
        const orderItemRows = [];
        const seenOrderItemSig = new Set();

        for (let idx = 0; idx < itemNodes.length; idx++) {
          const itemEl = itemNodes[idx];
          const tx = jsonTxs[idx] || {};
          const itemLines = getElementLines(itemEl);
          const itemTitle =
            extractTitleFromItem(itemEl, itemLines, orderId) ||
            (itemNodes.length === 1 ? extractTitleFromItem(card, cardLines, orderId) : '') ||
            tx.title ||
            'Etsy Item';
          const sku =
            extractSkuFromLines(itemLines, itemEl) ||
            (itemNodes.length === 1 ? extractSkuFromLines(cardLines, card) : '') ||
            tx.sku ||
            '';
          const varPers = extractVariationsAndPersonalization(itemEl, itemLines);

          let qtyRes = extractQuantityFromContainer(itemEl, itemLines);
          if (!qtyRes.matched && itemNodes.length === 1) {
            const cardQtyRes = extractQuantityFromContainer(card, cardLines);
            if (cardQtyRes.matched) qtyRes = cardQtyRes;
          }
          if (!qtyRes.matched && Number(tx.quantity) > 0) {
            qtyRes = { quantity: Number(tx.quantity), matched: true };
          }
          let quantity = qtyRes.quantity;
          const itemJoined = itemLines.join('\n');

          const explicitUnit = parseMoney(
            cleanText(itemEl.querySelector('[data-test-id="item-price"], .item-price'))
          );
          const explicitLineSubSel = parseMoney(
            cleanText(itemEl.querySelector('[data-test-id="item-subtotal"], .item-subtotal'))
          );
          const explicitLineSub = explicitLineSubSel.matched
            ? explicitLineSubSel
            : extractLabeledAmount(
                itemLines,
                /^(?:Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Item\s*total|Line\s*total|Sub\s*-?total)\b/i
              );
          const unitFromMult = extractUnitPriceFromMultiplier(
            itemNodes.length === 1 ? `${itemJoined}\n${cardLines.join('\n')}` : itemJoined
          );

          let itemPrice = explicitUnit.matched
            ? explicitUnit.amount
            : unitFromMult.matched
              ? unitFromMult.amount
              : tx.price
                ? moneyFieldToNumber(tx.price)
                : 0;

          if (itemPrice === 0) {
            for (const l of itemLines) {
              const lt = l.trim();
              if (nonUnitPriceLineRegex.test(lt) || /^-\s*(?:US|CA|AU)?\s*[$£€]|^-/.test(lt)) continue;
              if (/(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)\s*\d/i.test(lt)) {
                const p = parseMoney(lt);
                if (p.matched && p.amount > 0) {
                  itemPrice = p.amount;
                  break;
                }
              }
            }
          }

          if (itemPrice === 0 && itemNodes.length === 1 && !cardSubtotal.matched && totalParsed.amount === 0) {
            for (const l of cardLines) {
              if (/^(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)\s*\d[\d,]*(?:\.\d+)?$/i.test(l.trim())) {
                const p = parseMoney(l);
                if (p.matched && p.amount > 0) {
                  itemPrice = p.amount;
                  break;
                }
              }
            }
          }

          const authSubtotal = explicitLineSub.matched
            ? explicitLineSub.amount
            : itemNodes.length === 1 && cardSubtotal.matched && cardSubtotal.amount > 0
              ? cardSubtotal.amount
              : 0;

          if (!qtyRes.matched && itemPrice > 0 && authSubtotal > itemPrice) {
            const ratio = authSubtotal / itemPrice;
            if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
              quantity = Math.round(ratio);
              qtyRes = { quantity, matched: true };
            }
          }

          let itemSubtotal = authSubtotal > 0
            ? authSubtotal
            : itemPrice > 0
              ? Number((itemPrice * quantity).toFixed(2))
              : 0;

          if (itemSubtotal === 0 && itemPrice > 0) {
            itemSubtotal = Number((itemPrice * quantity).toFixed(2));
          }
          if (
            itemSubtotal > 0 &&
            (itemPrice === 0 ||
              (quantity > 1 && Math.abs(itemPrice * quantity - itemSubtotal) > 0.02) ||
              (quantity === 1 && !explicitUnit.matched && !unitFromMult.matched && !tx.price && Math.abs(itemPrice - itemSubtotal) > 0.02))
          ) {
            itemPrice = Number((itemSubtotal / Math.max(1, quantity)).toFixed(2));
          }

          const itemCurrency = explicitUnit.matched
            ? explicitUnit.currency
            : unitFromMult.matched
              ? unitFromMult.currency
              : totalParsed.currency;

          const txAttr = itemEl.getAttribute('data-transaction-id') || (tx.transaction_id ? String(tx.transaction_id) : '');
          const itemSig = txAttr
            ? 'tx:' + txAttr
            : `${itemTitle.toLowerCase()}::${sku.toLowerCase()}::${varPers.variations.toLowerCase()}::${varPers.personalization.toLowerCase()}::${quantity}::${itemPrice}`;
          if (seenOrderItemSig.has(itemSig)) continue;
          seenOrderItemSig.add(itemSig);

          orderItemRows.push({
            orderId,
            orderDate,
            shipByDate,
            status,
            buyerName,
            buyerUsername,
            shipAddressLine1: addr.line1,
            shipCity: addr.city,
            shipState: addr.state,
            shipZip: addr.zip,
            shipCountry: addr.country,
            itemTitle,
            sku,
            variations: varPers.variations,
            personalization: varPers.personalization,
            quantity,
            itemPrice,
            itemSubtotal,
            shippingCost: shippingParsed.amount,
            taxAmount: taxParsed.amount,
            orderTotal:
              totalParsed.amount ||
              Number((itemSubtotal + shippingParsed.amount + taxParsed.amount).toFixed(2)),
            currency: itemCurrency,
            trackingNumber,
            carrier,
            giftMessage,
            buyerNote,
            _detailUrl: detailUrl,
            _itemIdx: orderItemRows.length,
            _txId: txAttr,
            _qtyMatched: qtyRes.matched,
          });
        }

        const hasRealRow = orderItemRows.some(
          (r) => r.itemTitle !== 'Etsy Item' && r.itemTitle !== 'Etsy Order Item'
        );
        const cleanedOrderRows = hasRealRow
          ? orderItemRows.filter(
              (r) =>
                (r.itemTitle !== 'Etsy Item' && r.itemTitle !== 'Etsy Order Item') ||
                r.itemPrice > 0 ||
                Boolean(r.sku)
            )
          : orderItemRows;
        cleanedOrderRows.forEach((r, i) => {
          r._itemIdx = i;
        });
        rows.push(...cleanedOrderRows);
      }
    }
    return rows;
  }

  function detectShopId() {
    const urlMatch = window.location.pathname.match(/\/your\/shops\/(\d+)/);
    if (urlMatch) return urlMatch[1];
    const shopLink = document.querySelector('a[href*="/your/shops/"]');
    if (shopLink) {
      const m = (shopLink.getAttribute('href') || '').match(/\/your\/shops\/(\d+)/);
      if (m) return m[1];
    }
    const html = document.documentElement ? document.documentElement.innerHTML : '';
    const jsonMatch = html.match(/"shop_id"\s*:\s*(\d{4,12})/);
    return jsonMatch ? jsonMatch[1] : '';
  }

  let jsonEndpointBroken = false;
  let cachedJsonTemplate = '';

  async function probeJsonEndpoint(orderId, shopId) {
    if (!shopId || jsonEndpointBroken) return null;
    if (cachedJsonTemplate) {
      const receipt = await fetchJsonReceipt(cachedJsonTemplate, orderId);
      return receipt ? { endpointTemplate: cachedJsonTemplate, receipt } : null;
    }
    const candidates = [
      `/api/v3/ajax/bespoke/shop/${shopId}/receipts/${orderId}`,
      `/api/v3/ajax/shop/${shopId}/receipts/${orderId}`,
    ];
    const results = await Promise.all(
      candidates.map(async (ep) => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 700);
        try {
          const res = await fetch(ep, {
            credentials: 'include',
            headers: { Accept: 'application/json' },
            signal: controller.signal,
          });
          if (res.ok) {
            const data = await res.json();
            const receipt = data?.receipt || data?.results?.[0] || (data?.receipt_id ? data : null);
            if (receipt) return { endpointTemplate: ep.replace(orderId, '{ORDER_ID}'), receipt };
          }
        } catch {} finally {
          clearTimeout(timer);
        }
        return null;
      })
    );
    const hit = results.find(Boolean);
    if (hit) {
      cachedJsonTemplate = hit.endpointTemplate;
      return hit;
    }
    jsonEndpointBroken = true;
    return null;
  }

  async function fetchJsonReceipt(template, orderId) {
    try {
      const res = await fetch(template.replace('{ORDER_ID}', orderId), {
        credentials: 'include',
        headers: { Accept: 'application/json' },
      });
      if (!res.ok) return null;
      const data = await res.json();
      return data?.receipt || data?.results?.[0] || (data?.receipt_id ? data : null);
    } catch {
      return null;
    }
  }

  function applyJsonReceiptToRow(row, jr) {
    const txs = Array.isArray(jr.transactions) ? jr.transactions : [];
    const tx =
      (row._txId && txs.find((t) => String(t.transaction_id) === String(row._txId))) ||
      (row.sku && txs.find((t) => t.sku && t.sku === row.sku)) ||
      (row.itemTitle && row.itemTitle !== 'Etsy Item' && row.itemTitle !== 'Etsy Order Item'
        ? txs.find((t) => t.title && normalizeTitleKey(t.title) === normalizeTitleKey(row.itemTitle))
        : null) ||
      txs[row._itemIdx] ||
      txs[0] ||
      {};
    const shipCost = moneyFieldToNumber(jr.total_shipping_cost);
    const taxCost = moneyFieldToNumber(jr.total_tax_cost);
    const grand = moneyFieldToNumber(jr.grandtotal);
    const txPrice = moneyFieldToNumber(tx.price);
    const txQty = Number(tx.quantity) || 0;
    const qty = txQty || row.quantity || 1;
    const apiSub =
      txs.length === 1 && moneyFieldToNumber(jr.subtotal) > 0
        ? moneyFieldToNumber(jr.subtotal)
        : txPrice > 0
          ? Number((txPrice * qty).toFixed(2))
          : 0;
    const sub = apiSub || row.itemSubtotal;
    let unitPrice = txPrice || row.itemPrice;
    if (sub > 0 && (unitPrice === 0 || (qty > 1 && Math.abs(unitPrice * qty - sub) > 0.02))) {
      unitPrice = Number((sub / Math.max(1, qty)).toFixed(2));
    }

    const cleanApiBuyer = sanitizeBuyerName(jr.name || jr.buyer_name || '');
    const exactDay = exactOrderDay(jr);
    if (exactDay) exactDays.add(String(row.orderId));

    return {
      ...row,
      orderDate: exactDay || row.orderDate,
      buyerName:
        isInvalidBuyerName(row.buyerName) && !isInvalidBuyerName(cleanApiBuyer)
          ? cleanApiBuyer
          : row.buyerName,
      shipAddressLine1:
        row.shipAddressLine1 || [jr.first_line, jr.second_line].filter(Boolean).join(', '),
      shipCity: row.shipCity || cityName(jr.city, jr.state),
      shipState: row.shipState || jr.state || '',
      shipZip: row.shipZip || jr.zip || '',
      shipCountry: row.shipCountry || jr.country_name || jr.country_iso || '',
      itemTitle:
        row.itemTitle === 'Etsy Order Item' || row.itemTitle === 'Etsy Item'
          ? tx.title || row.itemTitle
          : row.itemTitle,
      sku: row.sku || tx.sku || '',
      quantity: qty,
      _qtyMatched: Boolean(txQty) || Boolean(row._qtyMatched),
      itemPrice: unitPrice,
      itemSubtotal: sub,
      shippingCost: row.shippingCost || shipCost,
      taxAmount: row.taxAmount || taxCost,
      orderTotal: grand || row.orderTotal,
      currency: jr.grandtotal?.currency_code || row.currency,
      buyerNote: row.buyerNote || jr.message_from_buyer || '',
      giftMessage: row.giftMessage || jr.gift_message || '',
    };
  }

  function findClickableTriggerForCard(card, orderId) {
    // 1. Prefer buttons/role=button inside card that open order details (skip action buttons like Order history, Cancel, Message, Print, Track)
    const buttons = Array.from(card.querySelectorAll('button, [role="button"]'));
    for (const btn of buttons) {
      const txt = cleanText(btn);
      const aria = (btn.getAttribute('aria-label') || '').toLowerCase();
      if (!txt && !aria) continue;
      if (isUiActionText(txt) && !/^(?:order\s*details|view\s*order)/i.test(txt)) continue;
      if (/order\s*history|cancel|message|contact|print|track|more\s*actions|refund|mark\s*as/i.test(txt + ' ' + aria)) {
        continue;
      }
      if (txt.includes(orderId) || /order\s*details|view\s*order/i.test(txt + ' ' + aria)) {
        return btn;
      }
    }

    // 2. SPA order link (never target="_blank", never listing links, never Order history)
    const orderLinks = Array.from(
      card.querySelectorAll(
        'a[href*="order_id="], a[href*="receipt_id="], a[href*="/your/orders/"]'
      )
    );
    for (const link of orderLinks) {
      if (link.getAttribute('target') === '_blank') continue;
      const href = (link.getAttribute('href') || '').toLowerCase();
      if (href.includes('/listing/') || href.includes('/tools/listings/')) continue;
      const txt = cleanText(link).toLowerCase();
      if (/order\s*history|cancel|message|print|track/.test(txt)) continue;
      if (!href.includes(orderId) && !txt.includes(orderId)) continue;  // the menu's and the tabs' links look the same
      return link;
    }

    // 3. Order ID span/text element or non-anchor item title inside the card (triggers React card/row click)
    const idEl = Array.from(card.querySelectorAll('span, div, p, strong, h3, h4')).find((el) => {
      if (el.closest('a[href*="/listing/"], a[href*="/tools/listings/"]')) return false;
      const txt = cleanText(el);
      return txt === '#' + orderId || txt === orderId || (txt.includes(orderId) && txt.length < 40);
    });
    if (idEl) return idEl;

    const itemTrigger = card.querySelector('[data-test-id="item-title"], .item-title');
    if (itemTrigger && !itemTrigger.closest('a[href*="/listing/"], a[href*="/tools/listings/"]')) {
      return itemTrigger;
    }

    return card;
  }

  function isElementVisible(el) {
    if (!el || !el.isConnected) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 20 && rect.height > 20;
  }

  function findOpenedOrderDrawer(orderId, card, allPageIds) {
    // 1. Check explicit overlays / dialogs / Etsy wt-overlay drawers / complementary panes
    const overlayCandidates = Array.from(
      document.querySelectorAll(
        '[role="dialog"], [aria-modal="true"], [role="complementary"], aside, .wt-overlay, [class*="wt-overlay"], [class*="wt-sheet"], [data-test-id*="drawer"], [data-region*="drawer"], [class*="drawer"], [class*="side-panel"], [class*="slide-over"], [class*="overlay-panel"], [class*="order-detail"], [class*="modal"]'
      )
    );
    for (const el of overlayCandidates) {
      if (el.contains(card) || card.contains(el) || !isElementVisible(el)) continue;
      const txt = el.textContent || '';
      if (!txt.includes(orderId)) continue;
      let otherCount = 0;
      for (const id of allPageIds) {
        if (id !== orderId && txt.includes(id)) {
          otherCount++;
          if (otherCount > 1) break;
        }
      }
      if (otherCount <= 1 && txt.length < 30000) {
        return el;
      }
    }

    // 2. Universal split-pane / portal search: ANY visible panel anywhere in DOM outside card containing ONLY this orderId
    const anyContainers = Array.from(
      document.querySelectorAll('section, article, main > div, [id="content"] div, body > div')
    );
    let bestSplitPane = null;
    let bestScore = -1;
    for (const el of anyContainers) {
      if (el.contains(card) || card.contains(el)) continue;
      const rect = el.getBoundingClientRect();
      const visibleSelfOrChild =
        (rect.width >= 200 && rect.height >= 120 && isElementVisible(el)) ||
        Array.from(el.children).some((ch) => isElementVisible(ch));
      if (!visibleSelfOrChild) continue;
      const txt = el.textContent || '';
      if (!txt.includes(orderId) || txt.length > 30000 || txt.length < 40) continue;
      let otherCount = 0;
      for (const id of allPageIds) {
        if (id !== orderId && txt.includes(id)) {
          otherCount++;
          if (otherCount > 1) break;
        }
      }
      if (otherCount > 1) continue;
      const hasFin = /(?:Subtotal|Sub-total|Item\s*total|Order\s*total|Shipping|US\$|\$\d)/i.test(txt) ? 100000 : 0;
      const score = hasFin + Math.min(txt.length, 25000);
      if (score > bestScore) {
        bestScore = score;
        bestSplitPane = el;
      }
    }
    if (bestSplitPane) return bestSplitPane;

    // 3. SPA full-page navigation fallback (list unmounted, <main> now shows single order details)
    if (!card.isConnected) {
      const mainEl = document.querySelector('main, [role="main"]') || document.body;
      if (mainEl) {
        const txt = mainEl.textContent || '';
        if (txt.includes(orderId)) {
          let otherCount = 0;
          for (const id of allPageIds) {
            if (id !== orderId && txt.includes(id)) { otherCount++; break; }
          }
          if (otherCount === 0) return mainEl;
        }
      }
    }

    // 4. Inline expansion fallback inside card (only if subtotal/total actually appeared)
    const cardTxt = card.textContent || '';
    if (/(?:Item\s*sub\s*-?total|Sub\s*-?total|Item\s*total|Order\s*total)\s*:?\s*(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€]|PKR|Rs)/i.test(cardTxt)) {
      return card;
    }
    return null;
  }

  function scrollDrawerAndSubContainers(drawerEl) {
    if (!drawerEl) return;
    try {
      // Scroll up to 4 ancestor containers (e.g. .wt-overlay / split-pane wrapper)
      let anc = drawerEl.parentElement;
      for (let depth = 0; depth < 4 && anc && anc !== document.body && anc !== document.documentElement; depth++) {
        if (anc.scrollHeight > anc.clientHeight + 8) {
          anc.scrollTop = Math.round(anc.scrollHeight * 0.5);
          anc.scrollTop = anc.scrollHeight;
          anc.dispatchEvent(new Event('scroll', { bubbles: true }));
        }
        anc = anc.parentElement;
      }
      if (drawerEl.scrollHeight > drawerEl.clientHeight + 8) {
        drawerEl.scrollTop = Math.round(drawerEl.scrollHeight * 0.5);
        drawerEl.scrollTop = drawerEl.scrollHeight;
        drawerEl.dispatchEvent(new Event('scroll', { bubbles: true }));
      }
      const descendants = drawerEl.querySelectorAll('div, section, aside, main, form, ul, article');
      for (const d of descendants) {
        if (d.scrollHeight > d.clientHeight + 12) {
          d.scrollTop = Math.round(d.scrollHeight * 0.5);
          d.scrollTop = d.scrollHeight;
          d.dispatchEvent(new Event('scroll', { bubbles: true }));
        }
      }
      const subNode = Array.from(drawerEl.querySelectorAll('tr, div, p, span, td, th')).find((n) =>
        /^(?:Item\s*sub\s*-?total|Sub\s*-?total|Item\s*total|Order\s*total)\b/i.test(cleanText(n))
      );
      if (subNode && typeof subNode.scrollIntoView === 'function') {
        subNode.scrollIntoView({ block: 'center' });
      } else {
        const rect = drawerEl.getBoundingClientRect();
        if (rect.bottom > window.innerHeight) {
          window.scrollBy(0, Math.min(600, rect.bottom - window.innerHeight + 120));
        }
      }
    } catch {}
  }

  function hasDrawerFinancialAmounts(drawerEl) {
    if (!drawerEl) return false;
    const txt = cleanText(drawerEl);
    return /(?:Item\s*sub\s*-?total|Sub\s*-?total|Item\s*total|Items?\s*(?:\(\d+\)\s*)?total|Order\s*total|Grand\s*total)[^\d$£€]{0,60}(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€]|PKR|Rs\.?|\d[\d,]*\.\d{2})/i.test(
      txt
    );
  }

  function extractSubtotalFromDomRows(container) {
    const subtotalLabel = /^(?:Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Order\s*sub\s*-?total|Merchandise\s*sub\s*-?total|Sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?total|Item\(s\)\s*total)\b/i;
    const moneyToken = /(?:US\s*\$|CA\s*\$|AU\s*\$|[$£€]|PKR|Rs\.?|USD|GBP|EUR|CAD|AUD)\s*-?\d[\d,]*(?:\.\d+)?|-?\d[\d,]*\.\d{2}\s*(?:USD|GBP|EUR|CAD|AUD)?/i;
    const candidates = Array.from(container.querySelectorAll('tr, li, div, p, dt, dd, span, th, td, label, strong'))
      .map((el) => ({ el, txt: cleanText(el) }))
      .filter((item) => item.txt && item.txt.length <= 120 && subtotalLabel.test(item.txt))
      .sort((a, b) => a.txt.length - b.txt.length);

    for (const { el, txt } of candidates) {
      const m = txt.match(moneyToken);
      if (m) {
        const parsed = parseMoney(m[0]);
        if (parsed.matched) return parsed;
      }
      if (el.nextElementSibling) {
        const sibTxt = cleanText(el.nextElementSibling);
        if (moneyToken.test(sibTxt)) {
          const parsed = parseMoney(sibTxt);
          if (parsed.matched) return parsed;
        }
      }
    }
    return { amount: 0, currency: 'USD', matched: false };
  }

  function extractDrawerItemList(drawerEl, orderId, orderSubtotal, defaultCurrency, fallbackQtyRes) {
    const itemNodes = findItemContainers(drawerEl, orderId);
    const items = [];
    const seenSig = new Set();
    const nonUnitPriceLineRegex =
      /^(?:Order\s*total|Grand\s*total|Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?total|Item\(s\)\s*total|Sub\s*-?total|Shipping|Delivery|Postage|Sales\s*tax|Tax|VAT|GST|Discount|Promo|Coupon|You\s*saved|Save\b|Was\b|Original\s*price|Buyer\s*paid|Total\s*paid|Total\b)/i;

    for (const itemEl of itemNodes) {
      const itemLines = getElementLines(itemEl);
      const title = extractTitleFromItem(itemEl, itemLines, orderId);
      const sku = extractSkuFromLines(itemLines, itemEl);
      const varPers = extractVariationsAndPersonalization(itemEl, itemLines);

      let qtyRes = extractQuantityFromContainer(itemEl, itemLines);
      let quantity = qtyRes.quantity;
      const joined = itemLines.join('\n');

      const explicitUnit = parseMoney(
        cleanText(itemEl.querySelector('[data-test-id="item-price"], .item-price'))
      );
      const explicitSubSel = parseMoney(
        cleanText(itemEl.querySelector('[data-test-id="item-subtotal"], .item-subtotal'))
      );
      const explicitSub = explicitSubSel.matched
        ? explicitSubSel
        : extractLabeledAmount(
            itemLines,
            /^(?:Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Item\s*total|Line\s*total|Sub\s*-?total)\b/i
          );
      const unitFromMult = extractUnitPriceFromMultiplier(joined);

      let itemPrice = explicitUnit.matched
        ? explicitUnit.amount
        : unitFromMult.matched
          ? unitFromMult.amount
          : 0;

      if (itemPrice === 0) {
        for (const l of itemLines) {
          const lt = l.trim();
          if (nonUnitPriceLineRegex.test(lt) || /^-\s*(?:US|CA|AU)?\s*[$£€]|^-/.test(lt)) continue;
          if (/(?:(?:US|CA|AU)?\s*[$£€]|PKR|Rs\.?)\s*\d/i.test(lt)) {
            const p = parseMoney(lt);
            if (p.matched && p.amount > 0) {
              itemPrice = p.amount;
              break;
            }
          }
        }
      }

      const lineSubAmt = explicitSub.matched ? explicitSub.amount : 0;

      if (!qtyRes.matched && itemPrice > 0 && lineSubAmt > itemPrice) {
        const ratio = lineSubAmt / itemPrice;
        if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
          quantity = Math.round(ratio);
          qtyRes = { quantity, matched: true };
        }
      }

      let itemSubtotal = lineSubAmt > 0
        ? lineSubAmt
        : itemPrice > 0
          ? Number((itemPrice * quantity).toFixed(2))
          : 0;

      if (itemSubtotal > 0 && (itemPrice === 0 || (quantity > 1 && Math.abs(itemPrice * quantity - itemSubtotal) > 0.02))) {
        itemPrice = Number((itemSubtotal / Math.max(1, quantity)).toFixed(2));
      }

      if (!title && !sku && itemPrice === 0 && itemSubtotal === 0) continue;

      const txId = itemEl.getAttribute('data-transaction-id') || '';
      const sig = txId
        ? 'tx:' + txId
        : `${title.toLowerCase()}::${sku.toLowerCase()}::${varPers.variations.toLowerCase()}::${varPers.personalization.toLowerCase()}::${quantity}::${itemPrice}`;
      if (seenSig.has(sig)) continue;
      seenSig.add(sig);

      items.push({
        title,
        sku,
        variations: varPers.variations,
        personalization: varPers.personalization,
        quantity,
        qtyMatched: qtyRes.matched,
        itemPrice,
        itemSubtotal,
        txId,
      });
    }

    if (items.length === 1) {
      if (!items[0].qtyMatched && fallbackQtyRes && fallbackQtyRes.matched) {
        items[0].quantity = fallbackQtyRes.quantity;
        items[0].qtyMatched = true;
      }
      if (orderSubtotal > 0) {
        if (!items[0].qtyMatched && items[0].itemPrice > 0 && orderSubtotal > items[0].itemPrice) {
          const ratio = orderSubtotal / items[0].itemPrice;
          if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
            items[0].quantity = Math.round(ratio);
            items[0].qtyMatched = true;
          }
        }
        items[0].itemSubtotal = orderSubtotal;
        if (
          items[0].itemPrice === 0 ||
          Math.abs(items[0].itemPrice * Math.max(1, items[0].quantity) - orderSubtotal) > 0.02
        ) {
          items[0].itemPrice = Number((orderSubtotal / Math.max(1, items[0].quantity)).toFixed(2));
        }
      }
    }

    return items;
  }

  function extractDetailsFromDrawer(drawerEl, orderId) {
    scrollDrawerAndSubContainers(drawerEl);
    const lines = getElementLines(drawerEl);
    const totalParsed = extractLabeledAmount(
      lines,
      /^(?:Order\s*total|Grand\s*total|Buyer\s*paid|Total\s*paid|Total)\b/i
    );
    const subRegex = /^(?:Item\s*sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?sub\s*-?total|Order\s*sub\s*-?total|Merchandise\s*sub\s*-?total|Sub\s*-?total|Items?\s*(?:\(\d+\)\s*)?total|Item\(s\)\s*total)\b/i;
    const subFromRows = extractSubtotalFromDomRows(drawerEl);
    const subFromLines = extractLabeledAmount(lines, subRegex);
    const subParsed = subFromRows.matched ? subFromRows : subFromLines;

    const shipParsed = extractLabeledAmount(lines, /^(?:Shipping|Delivery|Postage)\b/i);
    const taxParsed = extractLabeledAmount(lines, /^(?:Sales\s*tax|Tax|VAT|GST)\b/i);
    const sku = extractSkuFromLines(lines, drawerEl);
    const varPers = extractVariationsAndPersonalization(drawerEl, lines);

    const dQtyRes = extractQuantityFromContainer(drawerEl, lines);
    let quantity = dQtyRes.matched ? dQtyRes.quantity : 0;
    let qtyMatched = dQtyRes.matched;

    const unitParsed = extractUnitPriceFromMultiplier(lines.join('\n'));

    const rawAddrLines = extractAddressLinesFromCard(drawerEl, lines);
    const shipRecipientName = extractShippingRecipientName(drawerEl, lines, rawAddrLines);
    const buyerName = sanitizeBuyerName(extractBuyerName(lines, drawerEl, shipRecipientName));
    const addr = parseAddressLines(rawAddrLines, buyerName);

    const trackingNumber = realTracking(cleanText(
      drawerEl.querySelector('[data-test-id="tracking-number"], .tracking-number') || drawerEl.querySelector('a[href*="track"]:not([href*="/listing"])')
    ));

    let buyerNote = '';
    let giftMessage = '';
    for (let i = 0; i < lines.length; i++) {
      const bn = lines[i].match(/^(?:Note\s+from\s+buyer|Buyer\s+note|Message\s+from\s+buyer)\s*:\s*(.+)$/i);
      if (bn) buyerNote = bn[1].trim();
      else if (/^(?:Note\s+from\s+buyer|Buyer\s+note)\s*:?$/i.test(lines[i]) && lines[i + 1]) buyerNote = lines[i + 1].trim();

      const gm = lines[i].match(/^Gift\s+message\s*:\s*(.+)$/i);
      if (gm) giftMessage = gm[1].trim();
      else if (/^Gift\s+message\s*:?$/i.test(lines[i]) && lines[i + 1]) giftMessage = lines[i + 1].trim();
    }

    const currency = subParsed.currency || totalParsed.currency || unitParsed.currency || 'USD';
    let itemSubtotal = subParsed.matched ? subParsed.amount : 0;
    let itemPrice = unitParsed.matched ? unitParsed.amount : 0;

    const items = extractDrawerItemList(drawerEl, orderId, itemSubtotal, currency, dQtyRes);
    if (!qtyMatched && items.length === 1 && items[0].qtyMatched) {
      quantity = items[0].quantity;
      qtyMatched = true;
    }

    if (itemSubtotal === 0 && items.length > 0) {
      const summed = items.reduce((acc, it) => acc + (it.itemSubtotal || it.itemPrice * (it.quantity || 1)), 0);
      if (summed > 0) itemSubtotal = Number(summed.toFixed(2));
    }

    const orderTotal = totalParsed.matched
      ? totalParsed.amount
      : itemSubtotal > 0
        ? Number((itemSubtotal + shipParsed.amount + taxParsed.amount).toFixed(2))
        : 0;

    if (itemSubtotal === 0 && orderTotal > 0) {
      itemSubtotal = Math.max(0, Number((orderTotal - shipParsed.amount - taxParsed.amount).toFixed(2)));
    }
    if (!qtyMatched && itemPrice > 0 && itemSubtotal > itemPrice) {
      const ratio = itemSubtotal / itemPrice;
      if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
        quantity = Math.round(ratio);
        qtyMatched = true;
      }
    }
    const effQty = Math.max(1, quantity || (items[0] ? items[0].quantity : 1));
    if (itemSubtotal > 0 && (itemPrice === 0 || (effQty > 1 && Math.abs(itemPrice * effQty - itemSubtotal) > 0.02))) {
      itemPrice = Number((itemSubtotal / effQty).toFixed(2));
    }

    return {
      buyerName: !isInvalidBuyerName(buyerName) ? buyerName : sanitizeBuyerName(shipRecipientName),
      shipRecipientName: sanitizeBuyerName(shipRecipientName),
      addr,
      title: (items[0] && items[0].title) || extractTitleFromItem(drawerEl, lines, orderId) || '',
      sku: sku || (items[0] ? items[0].sku : ''),
      variations: varPers.variations || (items[0] ? items[0].variations : ''),
      personalization: varPers.personalization || (items[0] ? items[0].personalization : ''),
      quantity: quantity || (items[0] ? items[0].quantity : 0),
      qtyMatched,
      itemPrice: itemPrice || (items[0] ? items[0].itemPrice : 0),
      itemSubtotal,
      shippingCost: shipParsed.matched ? shipParsed.amount : 0,
      taxAmount: taxParsed.matched ? taxParsed.amount : 0,
      orderTotal,
      currency,
      trackingNumber,
      buyerNote,
      giftMessage,
      items,
    };
  }

  function closeOpenDrawer(drawerEl) {
    if (!drawerEl) return;
    const closeBtn =
      drawerEl.querySelector('button[aria-label*="Close" i], button[data-test-id*="close"], button[class*="close"]') ||
      document.querySelector('[role="dialog"] button[aria-label*="Close" i], .wt-overlay button[aria-label*="Close" i]');
    if (closeBtn) {
      closeBtn.click();
    } else {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true }));
    }
  }

  // ``enough``: has the opened order what its row in the list lacks. Its address can come a moment after its amounts.
  async function processSingleOrderClick(orderId, card, allPageIds, enough = () => true) {
    if (!card || !card.isConnected) return null;
    try {
      if (!isElementVisible(card)) {
        card.scrollIntoView({ block: 'center' });
        await new Promise((r) => setTimeout(r, 20));
      }
    } catch {}

    const trigger = findClickableTriggerForCard(card, orderId);
    if (!trigger) return null;

    const beforeUrl = window.location.href;
    const cardBefore = card.textContent;
    trigger.click();

    let drawer = null;
    let fallbackStep = 0;
    const startTime = Date.now();
    const deadline = startTime + DRAWER_WAIT_MS;

    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 20));
      drawer = findOpenedOrderDrawer(orderId, card, allPageIds);
      // The list's own box shows an order total before anything opened: it is not the opened order yet.
      if (drawer === card && card.textContent === cardBefore) drawer = null;
      if (drawer) {
        scrollDrawerAndSubContainers(drawer);
        if (hasDrawerFinancialAmounts(drawer)) {
          break;
        }
      } else {
        const elapsed = Date.now() - startTime;
        if (fallbackStep === 0 && elapsed > SECOND_CLICK_MS[0]) {
          fallbackStep = 1;
          if (trigger !== card) card.click();
        } else if (fallbackStep === 1 && elapsed > SECOND_CLICK_MS[1]) {
          fallbackStep = 2;
          const anyRowBtn = Array.from(card.querySelectorAll('a, button, [role="button"]')).find((el) => {
            if (el === trigger) return false;
            const href = (el.getAttribute('href') || '').toLowerCase();
            if (href.includes('/listing/') || href.includes('/tools/listings/') || el.getAttribute('target') === '_blank') return false;
            const name = `${cleanText(el)} ${el.getAttribute('aria-label') || ''} ${el.getAttribute('title') || ''}`;
            if (!href.includes(orderId) && !name.includes(orderId) && !/order\s*details|view\s*order/i.test(name)) return false;
            return !NEVER_PRESS.test(name);
          });
          if (anyRowBtn) anyRowBtn.click();
        }
      }
    }

    let extracted = null;
    if (drawer) {
      scrollDrawerAndSubContainers(drawer);
      await new Promise((r) => setTimeout(r, 35));
      extracted = extractDetailsFromDrawer(drawer, orderId);
      for (let w = 0; w < DETAIL_LOOKS && !enough(extracted); w++) {
        await sleep(250);
        drawer = findOpenedOrderDrawer(orderId, card, allPageIds) || drawer;
        extracted = extractDetailsFromDrawer(drawer, orderId);
      }

      const isMainNav = drawer.tagName === 'MAIN' || drawer.getAttribute('role') === 'main' || drawer === document.body;
      if (drawer !== card && !isMainNav) {
        closeOpenDrawer(drawer);
        for (let w = 0; w < 4; w++) {
          await new Promise((r) => setTimeout(r, 15));
          if (!isElementVisible(drawer)) break;
        }
      }
    }
    // The order took the place of the list (its box is gone and the address is another one): back to the list.
    if (window.location.href !== beforeUrl && !(drawer && card.isConnected)) {
      try { window.history.back(); } catch {}
      await until(() => window.location.href === beforeUrl && idsOnPage().length > 0, BACK_WAIT_MS);
    }

    return extracted;
  }

  function cardHintsMultiItemCollapsed(card, orderRowCount, orderQtySum) {
    if (!card) return false;
    const txt = cleanText(card);
    if (/\+\s*\d+\s+(?:more|other)\s*items?|show\s+all\s+\d+\s+items/i.test(txt)) {
      return orderRowCount <= 1;
    }
    const m = txt.match(/\b([2-9]|\d{2,})\s+items?\b/i);
    if (m) {
      const declared = parseInt(m[1], 10);
      return (orderQtySum || orderRowCount) < declared;
    }
    return false;
  }

  function normalizeTitleKey(t) {
    return String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  }

  // Orders whose day comes from Etsy's own order time.
  const exactDays = new Set();

  // Orders the web app has already, and the ones this read has whole: they are not opened.
  let knownOrders = new Set();
  let wholeOrders = new Set();

  function notWanted(row, dateFrom, dateTo) {
    if (knownOrders.has(row.orderId) || wholeOrders.has(row.orderId)) return true;
    if (!dateFrom && !dateTo) return false;
    if (!parseOrderDateToIso(row.orderDate)) return false;  // opened, to find its date
    return !isOrderDateInRange(row.orderDate, dateFrom, dateTo);
  }

  async function clickOrdersForDetails(rows, cards, pageNum, dateFrom, dateTo) {
    const cardByOrderId = new Map();
    for (const c of cards) cardByOrderId.set(c.orderId, c.card);
    const allPageIds = cards.map((c) => c.orderId);

    const rowCountsByOrderId = new Map();
    const rowQtySumByOrderId = new Map();
    for (const r of rows) {
      rowCountsByOrderId.set(r.orderId, (rowCountsByOrderId.get(r.orderId) || 0) + 1);
      rowQtySumByOrderId.set(r.orderId, (rowQtySumByOrderId.get(r.orderId) || 0) + (r.quantity || 1));
    }

    const targetOrderIds = [];
    const seen = new Set();
    const noAddress = new Set();
    const noSku = new Set();
    const enough = (orderId) => (d) =>
      Boolean(d) &&
      (!noAddress.has(orderId) || Boolean(d.addr && d.addr.line1 && d.addr.city && d.addr.zip)) &&
      (!noSku.has(orderId) || Boolean(d.sku || (d.items || []).some((it) => it.sku)));
    for (const r of rows) {
      if (notWanted(r, dateFrom, dateTo)) continue;
      if (!r.shipAddressLine1 || !r.shipCity || !r.shipZip) noAddress.add(r.orderId);
      if (!r.sku) noSku.add(r.orderId);
      const card = cardByOrderId.get(r.orderId);
      const countForOrder = rowCountsByOrderId.get(r.orderId) || 1;
      const qtySumForOrder = rowQtySumByOrderId.get(r.orderId) || 1;
      const needsInfo =
        !r.shipAddressLine1 ||
        !r.shipCity ||
        !r.shipZip ||
        r.itemSubtotal === 0 ||
        r.orderTotal === 0 ||
        !r.sku ||
        r.itemTitle === 'Etsy Item' ||
        r.itemTitle === 'Etsy Order Item' ||
        isInvalidBuyerName(r.buyerName) ||
        (r.itemPrice > 0 && r.itemSubtotal > r.itemPrice && r.quantity <= 1) ||
        (r.quantity > 1 && r.itemSubtotal > 0 && Math.abs(r.itemPrice * r.quantity - r.itemSubtotal) > 0.02) ||
        cardHintsMultiItemCollapsed(card, countForOrder, qtySumForOrder);
      if (needsInfo && !seen.has(r.orderId) && cardByOrderId.has(r.orderId)) {
        seen.add(r.orderId);
        targetOrderIds.push(r.orderId);
      }
    }

    if (targetOrderIds.length === 0) return rows;

    const detailsByOrderId = new Map();
    const missedOrderIds = [];

    for (let idx = 0; idx < targetOrderIds.length; idx++) {
      const orderId = targetOrderIds[idx];

      reportProgress({
        type: 'HARVEST_PROGRESS',
        pagesScanned: pageNum,
        totalRows: rows.length,
        detailIndex: idx + 1,
        detailTotal: targetOrderIds.length,
        detailText: `Clicking order ${idx + 1}/${targetOrderIds.length} (#${orderId})...`,
      });

      await pause(ORDER_PAUSE_MS);
      const card = await cardOnPage(orderId, cardByOrderId.get(orderId), allPageIds, pageNum);
      const details = await processSingleOrderClick(orderId, card, allPageIds, enough(orderId));
      if (details && (details.itemSubtotal > 0 || details.orderTotal > 0 || details.buyerName || details.sku || details.quantity > 1 || (details.items && details.items.length > 0))) {
        detailsByOrderId.set(orderId, details);
      }
      if (!detailsByOrderId.has(orderId) || !enough(orderId)(details)) missedOrderIds.push(orderId);
    }

    if (missedOrderIds.length > 0) {
      for (let idx = 0; idx < missedOrderIds.length; idx++) {
        const orderId = missedOrderIds[idx];
        reportProgress({
          type: 'HARVEST_PROGRESS',
          pagesScanned: pageNum,
          totalRows: rows.length,
          detailIndex: idx + 1,
          detailTotal: missedOrderIds.length,
          detailText: `Retrying order ${idx + 1}/${missedOrderIds.length} (#${orderId})...`,
        });
        await pause(ORDER_PAUSE_MS);
        const card = await cardOnPage(orderId, null, allPageIds, pageNum);
        const retryDetails = await processSingleOrderClick(orderId, card, allPageIds, enough(orderId));
        if (retryDetails && (!detailsByOrderId.has(orderId) || enough(orderId)(retryDetails))) {
          detailsByOrderId.set(orderId, retryDetails);
        }
      }
    }

    // Group rows by orderId preserving page order so multi-item cart orders expand & match cleanly
    const groupedOrderIds = [];
    const rowsByOrderId = new Map();
    for (const row of rows) {
      if (!rowsByOrderId.has(row.orderId)) {
        groupedOrderIds.push(row.orderId);
        rowsByOrderId.set(row.orderId, []);
      }
      rowsByOrderId.get(row.orderId).push(row);
    }

    const updatedRows = [];
    for (const orderId of groupedOrderIds) {
      const orderRows = rowsByOrderId.get(orderId) || [];
      const d = detailsByOrderId.get(orderId);
      if (!d) {
        for (const r of orderRows) {
          const cleanExisting = sanitizeBuyerName(r.buyerName);
          updatedRows.push({
            ...r,
            buyerName: !isInvalidBuyerName(cleanExisting) ? cleanExisting : r.buyerName,
          });
        }
        continue;
      }

      const base0 = orderRows[0];
      const cleanExistingBuyer = sanitizeBuyerName(base0.buyerName);
      const cleanDrawerBuyer = sanitizeBuyerName(d.shipRecipientName || d.buyerName || '');
      const bestBuyer = !isInvalidBuyerName(cleanExistingBuyer)
        ? cleanExistingBuyer
        : !isInvalidBuyerName(cleanDrawerBuyer)
          ? cleanDrawerBuyer
          : base0.buyerName;

      // Never half of one address and half of the other: the list's own when it is complete, else the opened order's.
      const listAddr = {
        line1: base0.shipAddressLine1,
        city: base0.shipCity,
        state: base0.shipState,
        zip: base0.shipZip,
        country: base0.shipCountry,
      };
      const addr = !hasFullAddress(listAddr) && (hasFullAddress(d.addr) || !listAddr.line1) ? d.addr : listAddr;

      const sharedPatch = {
        buyerName: bestBuyer,
        shipAddressLine1: addr.line1,
        shipCity: addr.city,
        shipState: addr.state,
        shipZip: addr.zip,
        shipCountry: addr.country,
        shippingCost: base0.shippingCost || d.shippingCost,
        taxAmount: base0.taxAmount || d.taxAmount,
        orderTotal: d.orderTotal || base0.orderTotal,
        currency: d.currency || base0.currency,
        trackingNumber: base0.trackingNumber || d.trackingNumber,
        buyerNote: base0.buyerNote || d.buyerNote,
        giftMessage: base0.giftMessage || d.giftMessage,
      };

      const dItems = Array.isArray(d.items) ? d.items : [];

      // Case A: Collapsed cart order on card (1 row) expanded inside drawer (2+ items)
      if (orderRows.length === 1 && dItems.length > 1) {
        dItems.forEach((it, idx) => {
          const qty = it.quantity || 1;
          const sub = it.itemSubtotal || (it.itemPrice > 0 ? Number((it.itemPrice * qty).toFixed(2)) : 0);
          const price =
            sub > 0 && (it.itemPrice === 0 || (qty > 1 && Math.abs(it.itemPrice * qty - sub) > 0.02))
              ? Number((sub / Math.max(1, qty)).toFixed(2))
              : it.itemPrice || (sub > 0 ? Number((sub / Math.max(1, qty)).toFixed(2)) : 0);
          updatedRows.push({
            ...base0,
            ...sharedPatch,
            itemTitle: it.title || (idx === 0 ? base0.itemTitle : 'Etsy Item'),
            sku: it.sku || '',
            variations: it.variations || '',
            personalization: it.personalization || '',
            quantity: qty,
            itemPrice: price,
            itemSubtotal: sub,
            _itemIdx: idx,
            _txId: it.txId || '',
            _qtyMatched: Boolean(it.qtyMatched),
          });
        });
        continue;
      }

      // Case B: Card already showed multiple items (match per-item without cross-contaminating SKUs/prices!)
      if (orderRows.length > 1) {
        const usedDrawerIdxs = new Set();
        orderRows.forEach((row, idx) => {
          let matchedIdx = -1;
          if (row.sku) {
            matchedIdx = dItems.findIndex((it, di) => !usedDrawerIdxs.has(di) && it.sku && it.sku === row.sku);
          }
          if (matchedIdx === -1 && row.itemTitle && row.itemTitle !== 'Etsy Item') {
            const rowKey = normalizeTitleKey(row.itemTitle);
            matchedIdx = dItems.findIndex((it, di) => {
              if (usedDrawerIdxs.has(di) || !it.title) return false;
              const itKey = normalizeTitleKey(it.title);
              return itKey === rowKey || itKey.includes(rowKey) || rowKey.includes(itKey);
            });
          }
          if (matchedIdx === -1 && idx < dItems.length && !usedDrawerIdxs.has(idx)) {
            matchedIdx = idx;
          }

          const it = matchedIdx >= 0 ? dItems[matchedIdx] : null;
          if (matchedIdx >= 0) usedDrawerIdxs.add(matchedIdx);

          const finalTitle =
            row.itemTitle && row.itemTitle !== 'Etsy Item' && row.itemTitle !== 'Etsy Order Item'
              ? row.itemTitle
              : (it && it.title) || row.itemTitle;
          let finalQty =
            (it && it.qtyMatched ? it.quantity : 0) ||
            (row._qtyMatched ? row.quantity : 0) ||
            Math.max((it && it.quantity) || 1, row.quantity || 1);
          const finalSub =
            (it && it.itemSubtotal > 0 ? it.itemSubtotal : 0) ||
            row.itemSubtotal ||
            (row.itemPrice > 0 ? Number((row.itemPrice * finalQty).toFixed(2)) : 0);
          let finalPrice =
            (it && it.itemPrice > 0 ? it.itemPrice : 0) ||
            row.itemPrice ||
            (finalSub > 0 ? Number((finalSub / Math.max(1, finalQty)).toFixed(2)) : 0);
          if (!(it && it.qtyMatched) && !row._qtyMatched && finalPrice > 0 && finalSub > finalPrice) {
            const ratio = finalSub / finalPrice;
            if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
              finalQty = Math.round(ratio);
            }
          }
          if (finalSub > 0 && (finalPrice === 0 || (finalQty > 1 && Math.abs(finalPrice * finalQty - finalSub) > 0.02))) {
            finalPrice = Number((finalSub / Math.max(1, finalQty)).toFixed(2));
          }

          updatedRows.push({
            ...row,
            ...sharedPatch,
            itemTitle: finalTitle,
            sku: row.sku || (it ? it.sku : ''),
            variations: row.variations || (it ? it.variations : ''),
            personalization: row.personalization || (it ? it.personalization : ''),
            quantity: finalQty,
            itemPrice: finalPrice,
            itemSubtotal: finalSub,
            _itemIdx: idx,
            _txId: row._txId || (it ? it.txId : '') || '',
            _qtyMatched: Boolean((it && it.qtyMatched) || row._qtyMatched),
          });
        });

        // Append any extra cart items revealed only in the drawer
        dItems.forEach((it, di) => {
          if (usedDrawerIdxs.has(di)) return;
          const qty = it.quantity || 1;
          const sub = it.itemSubtotal || (it.itemPrice > 0 ? Number((it.itemPrice * qty).toFixed(2)) : 0);
          const price =
            sub > 0 && (it.itemPrice === 0 || (qty > 1 && Math.abs(it.itemPrice * qty - sub) > 0.02))
              ? Number((sub / Math.max(1, qty)).toFixed(2))
              : it.itemPrice || (sub > 0 ? Number((sub / Math.max(1, qty)).toFixed(2)) : 0);
          updatedRows.push({
            ...base0,
            ...sharedPatch,
            itemTitle: it.title || 'Etsy Item',
            sku: it.sku || '',
            variations: it.variations || '',
            personalization: it.personalization || '',
            quantity: qty,
            itemPrice: price,
            itemSubtotal: sub,
            _itemIdx: orderRows.length + di,
            _txId: it.txId || '',
            _qtyMatched: Boolean(it.qtyMatched),
          });
        });
        continue;
      }

      // Case C: Standard 1-item order
      const dItem0 = dItems[0] || null;
      const finalTitle =
        base0.itemTitle && base0.itemTitle !== 'Etsy Item' && base0.itemTitle !== 'Etsy Order Item'
          ? base0.itemTitle
          : (dItem0 && dItem0.title) || d.title || base0.itemTitle;
      let anyQtyMatched = Boolean((dItem0 && dItem0.qtyMatched) || d.qtyMatched || base0._qtyMatched);
      let finalQty =
        (dItem0 && dItem0.qtyMatched ? dItem0.quantity : 0) ||
        (d.qtyMatched ? d.quantity : 0) ||
        (base0._qtyMatched ? base0.quantity : 0) ||
        Math.max((dItem0 && dItem0.quantity) || 1, d.quantity || 1, base0.quantity || 1);
      let finalSubtotal =
        (dItem0 && dItem0.itemSubtotal > 0 ? dItem0.itemSubtotal : 0) ||
        (d.itemSubtotal > 0 ? d.itemSubtotal : 0) ||
        base0.itemSubtotal;
      let finalPrice =
        (dItem0 && dItem0.itemPrice > 0 ? dItem0.itemPrice : 0) ||
        (d.qtyMatched && d.itemPrice > 0 ? d.itemPrice : 0) ||
        base0.itemPrice ||
        (finalSubtotal > 0 ? Number((finalSubtotal / Math.max(1, finalQty)).toFixed(2)) : d.itemPrice);

      if (!anyQtyMatched && finalPrice > 0 && finalSubtotal > finalPrice) {
        const ratio = finalSubtotal / finalPrice;
        if (ratio >= 1.99 && ratio <= 999 && Math.abs(ratio - Math.round(ratio)) < 0.02) {
          finalQty = Math.round(ratio);
          anyQtyMatched = true;
        }
      }
      if (finalSubtotal === 0 && finalPrice > 0) {
        finalSubtotal = Number((finalPrice * finalQty).toFixed(2));
      }
      if (
        finalSubtotal > 0 &&
        (finalPrice === 0 ||
          (finalQty > 1 && Math.abs(finalPrice * finalQty - finalSubtotal) > 0.02) ||
          (finalQty === 1 && Math.abs(finalPrice - finalSubtotal) > 0.02))
      ) {
        finalPrice = Number((finalSubtotal / Math.max(1, finalQty)).toFixed(2));
      }

      updatedRows.push({
        ...base0,
        ...sharedPatch,
        itemTitle: finalTitle,
        sku: base0.sku || (dItem0 && dItem0.sku) || d.sku,
        variations: base0.variations || (dItem0 && dItem0.variations) || d.variations,
        personalization: base0.personalization || (dItem0 && dItem0.personalization) || d.personalization,
        quantity: finalQty,
        itemPrice: finalPrice,
        itemSubtotal: finalSubtotal,
        _qtyMatched: anyQtyMatched,
      });
    }

    return updatedRows;
  }

  async function enrichMissingRows(rows, cards, { autoClickOrders, isLiveDoc, pageNum, dateFrom, dateTo }) {
    const cardByOrderId = new Map();
    for (const c of cards) cardByOrderId.set(c.orderId, c.card);
    const rowCounts = new Map();
    const rowQtySums = new Map();
    for (const r of rows) {
      rowCounts.set(r.orderId, (rowCounts.get(r.orderId) || 0) + 1);
      rowQtySums.set(r.orderId, (rowQtySums.get(r.orderId) || 0) + (r.quantity || 1));
    }

    const missingOrderIds = [];
    const seenNeed = new Set();
    for (const r of rows) {
      if (notWanted(r, dateFrom, dateTo)) continue;
      const incomplete =
        isInvalidBuyerName(r.buyerName) ||
        !r.shipAddressLine1 ||
        !r.shipCity ||
        !r.shipZip ||
        r.itemSubtotal === 0 ||
        r.orderTotal === 0 ||
        !r.sku ||
        r.itemTitle === 'Etsy Item' ||
        r.itemTitle === 'Etsy Order Item' ||
        (r.itemPrice > 0 && r.itemSubtotal > r.itemPrice && r.quantity <= 1) ||
        (r.quantity > 1 && r.itemSubtotal > 0 && Math.abs(r.itemPrice * r.quantity - r.itemSubtotal) > 0.02) ||
        cardHintsMultiItemCollapsed(
          cardByOrderId.get(r.orderId),
          rowCounts.get(r.orderId) || 1,
          rowQtySums.get(r.orderId) || 1
        );
      if (incomplete && !seenNeed.has(r.orderId)) {
        seenNeed.add(r.orderId);
        missingOrderIds.push(r.orderId);
      }
    }

    if (missingOrderIds.length === 0) return rows;

    const shopId = detectShopId();
    if (shopId && !jsonEndpointBroken) {
      const probe = await probeJsonEndpoint(missingOrderIds[0], shopId);
      if (probe) {
        const jsonMap = new Map();
        jsonMap.set(missingOrderIds[0], probe.receipt);
        const remaining = missingOrderIds.slice(1);
        for (let i = 0; i < remaining.length; i += 1) {
          const batch = remaining.slice(i, i + 1);
          await pause(ORDER_PAUSE_MS);
          const results = await Promise.all(
            batch.map((id) => fetchJsonReceipt(probe.endpointTemplate, id))
          );
          for (let j = 0; j < batch.length; j++) {
            if (results[j]) jsonMap.set(batch[j], results[j]);
          }
        }

        const expandedRows = [];
        const seenExpandedOrder = new Set();
        for (const row of rows) {
          const jr = jsonMap.get(row.orderId);
          if (!jr) {
            expandedRows.push(row);
            continue;
          }
          const txs = Array.isArray(jr.transactions) ? jr.transactions : [];
          if ((rowCounts.get(row.orderId) || 1) === 1 && txs.length > 1) {
            if (!seenExpandedOrder.has(row.orderId)) {
              seenExpandedOrder.add(row.orderId);
              txs.forEach((_tx, tIdx) => {
                expandedRows.push(applyJsonReceiptToRow({ ...row, _itemIdx: tIdx }, jr));
              });
            }
          } else {
            expandedRows.push(applyJsonReceiptToRow(row, jr));
          }
        }
        rows = expandedRows;
      }
    }

    if (autoClickOrders && isLiveDoc) {
      rows = await clickOrdersForDetails(rows, cards, pageNum, dateFrom, dateTo);
    }

    return rows;
  }

  const idsOnPage = () => findAllOrderCards(document).map((c) => c.orderId);

  // Down to the last order and back: Etsy can draw the rows below only then.
  async function scrollThroughList() {
    const startY = window.scrollY;
    const totalH = document.body ? document.body.scrollHeight : 0;
    const steps = Math.min(15, Math.ceil(totalH / Math.max(400, window.innerHeight)));
    for (let i = 1; i < steps; i++) {
      window.scrollTo(0, Math.round((totalH * i) / (steps - 1)));
      await sleep(40);
    }
    const cards = findAllOrderCards(document);
    if (cards.length) {
      cards[cards.length - 1].card.scrollIntoView({ block: 'end' });  // also when only the list itself can be scrolled
      await sleep(40);
      cards[0].card.scrollIntoView({ block: 'center' });
    }
    window.scrollTo(0, startY);
  }

  // Etsy draws the list in steps. Wait until it stays the same, and longer while orders are missing and there is no next
  // page to find them on. ``missing(ids)``: does Etsy's New tab say that there are more than these.
  async function listIsDrawn(missing) {
    let before = null;
    let same = 0;
    for (const end = Date.now() + LIST_WAIT_MS; Date.now() < end; ) {
      await scrollThroughList();
      const ids = idsOnPage();
      same = ids.join() === before ? same + 1 : 0;
      before = ids.join();
      if (same >= SAME_LOOKS && (!missing(ids) || (ids.length && findNextPage()))) return;
      await sleep(500);
    }
  }

  function findNextPageUrl(doc, currentUrl) {
    const nextAnchor = doc.querySelector(
      'a[rel="next"], a[aria-label*="Next"], nav[aria-label*="Pagination"] a.is-selected + a, a[data-page-next]'
    );
    if (nextAnchor && nextAnchor.getAttribute('href')) {
      try {
        return new URL(nextAnchor.getAttribute('href'), currentUrl).toString();
      } catch {
        return null;
      }
    }
    return null;
  }

  const NEXT_NAME = /^(?:go to )?(?:the )?next(?: page)?(?: of (?:orders|results))?$|^next page\b/i;
  const NEXT_ARROW = /^[>›»→]$/;
  const PAGE_NUMBERS = '[aria-label*="pagin" i], [class*="pagin" i], [data-clg-id*="pagin" i], [data-test-id*="pagin" i]';

  // What opens the next page of the list: its Next button or link, or the number after the page that is open.
  function findNextPage() {
    const names = (el) => [el.getAttribute('aria-label'), cleanText(el), el.getAttribute('title')].map((n) => (n || '').trim());
    const usable = (el) =>
      !el.disabled && el.getAttribute('aria-disabled') !== 'true' && !/\bdisabled\b/i.test(el.getAttribute('class') || '');
    const shown = (list) => list.find((el) => el.getClientRects().length > 0) || list[0] || null;
    const all = Array.from(document.querySelectorAll('a, button, [role="button"], [role="link"]')).filter(
      (el) => usable(el) && !el.closest('[role="dialog"], [aria-modal="true"]')
    );
    const inNumbers = all.filter((el) => el.closest(PAGE_NUMBERS));
    const next =
      shown(inNumbers.filter((el) => el.getAttribute('rel') === 'next' || names(el).some((n) => NEXT_NAME.test(n) || NEXT_ARROW.test(n)))) ||
      shown(all.filter((el) => el.getAttribute('rel') === 'next' || names(el).some((n) => NEXT_NAME.test(n))));
    if (next) return next;
    const numberOf = (el) => Number((/^(?:(?:go to |current )?page )?(\d{1,3})$/i.exec(cleanText(el)) || [])[1] || 0);
    const open = Array.from(
      document.querySelectorAll('[aria-current="page"], [aria-current="true"], [aria-selected="true"], .is-selected, .wt-is-selected')
    ).find((el) => el.closest(PAGE_NUMBERS) && numberOf(el));
    return open ? shown(inNumbers.filter((el) => numberOf(el) === numberOf(open) + 1)) : null;
  }

  async function until(check, ms) {
    for (const end = Date.now() + ms; ; ) {
      const got = check();
      if (got || Date.now() >= end) return got;
      await sleep(250);
    }
  }

  const withoutHash = (url) => String(url || '').split('#')[0];

  // Open the next page and wait for other orders. Pressed once more when nothing changes. False when it does not open.
  async function openNextPage(presses = 2) {
    const before = idsOnPage().join();
    const changed = () => {
      const now = idsOnPage().join();
      return Boolean(now) && now !== before;
    };
    for (let turn = 0; turn < presses; turn++) {
      const next = await until(findNextPage, BACK_WAIT_MS);  // drawn after the orders
      if (!next) return false;
      await pause(ORDER_PAUSE_MS);
      // A link that Etsy's page does not open by itself would load the page again and end the reading.
      let loads = false;
      const onlyInPage = (e) => {
        const link = !e.defaultPrevented && e.target.closest && e.target.closest('a[href]');
        loads = Boolean(link) && withoutHash(link.href) !== withoutHash(location.href);
        if (loads) e.preventDefault();
      };
      window.addEventListener('click', onlyInPage);
      try {
        next.click();
      } finally {
        window.removeEventListener('click', onlyInPage);
      }
      if (await until(changed, loads ? 1000 : NEXT_WAIT_MS)) return true;
      if (loads) return false;
    }
    return false;
  }

  // Closing an opened order can show another page of the list, or draw this one again. Goes on to the page with ``ids``.
  async function backOnPage(ids, pageNum) {
    const here = () => {
      const now = new Set(idsOnPage());
      return ids.filter((id) => now.has(id)).length * 2 >= ids.length;
    };
    for (let turn = 1; turn < pageNum; turn++) {
      if (await until(here, BACK_WAIT_MS)) return true;
      if (!(await openNextPage())) break;
    }
    return until(here, BACK_WAIT_MS);
  }

  // The order's box in the list as it is now.
  async function cardOnPage(orderId, card, allPageIds, pageNum) {
    if (card && card.isConnected) return card;
    await backOnPage(allPageIds, pageNum);
    const found = () => findAllOrderCards(document).find((c) => c.orderId === orderId);
    return (await until(found, BACK_WAIT_MS))?.card || null;
  }

  async function scrapeOrders({
    autoPaginate,
    autoClickOrders = true,
    maxPages,
    statusFilter,
    dateFrom = '',
    dateTo = '',
    known = [],
    everyPage = false,
    shown = 0,  // how many orders Etsy's tab says there are; 0 when it does not say
  }) {
    knownOrders = new Set(known);
    wholeOrders = new Set();
    const listed = new Map();  // every order on the pages: its number and its day ('' when the page does not say it)
    const shipBy = new Map();  // known orders: their Ship by day as the list shows it now
    jsonEndpointBroken = false;
    cachedJsonTemplate = '';
    const { from: normFrom, to: normTo } = normalizeDateRange(dateFrom, dateTo);
    const hasDateFilter = Boolean(normFrom || normTo);
    const rowsOf = new Map();  // order number -> its rows
    const countRows = () => Array.from(rowsOf.values()).flat();
    const missing = (ids) => new Set([...listed.keys(), ...ids]).size < shown;
    let notOpened = 0;  // the page of the list that did not open
    let currentDoc = document;
    let currentUrl = window.location.href;
    let pagesScanned = 0;
    let rawRowsCount = 0;
    let usingLiveDomPagination = false;
    let sawDateAtOrAfterFrom = false;

    await listIsDrawn(missing);

    while (currentDoc && pagesScanned < (autoPaginate ? maxPages : 1)) {
      pagesScanned += 1;
      const isLiveDoc = currentDoc === document;
      const cards = findAllOrderCards(currentDoc);
      let pageRows = extractOrdersFromDocument(currentDoc);
      pageRows = await enrichMissingRows(pageRows, cards, {
        autoClickOrders,
        isLiveDoc,
        pageNum: pagesScanned,
        dateFrom: normFrom,
        dateTo: normTo,
      });
      rawRowsCount += pageRows.length;

      const pageRowsOf = new Map();
      const seenOrderItems = new Set();
      let pageValidDates = 0;
      let pageDatesAllOlderThanFrom = Boolean(normFrom);
      for (const row of pageRows) {
        const isoDate = parseOrderDateToIso(row.orderDate);
        if (!listed.get(row.orderId)) listed.set(row.orderId, isoDate || '');
        if (isoDate) {
          pageValidDates += 1;
          if (normFrom && isoDate >= normFrom) {
            sawDateAtOrAfterFrom = true;
            pageDatesAllOlderThanFrom = false;
          }
        } else {
          pageDatesAllOlderThanFrom = false;
        }

        if (knownOrders.has(row.orderId)) {
          if (row.shipByDate) shipBy.set(row.orderId, row.shipByDate);
          continue;
        }
        if (hasDateFilter && !isOrderDateInRange(row.orderDate, normFrom, normTo)) continue;
        if (statusFilter && statusFilter !== 'all') {
          if (statusFilter === 'open' && row.status !== 'Open') continue;
          if (statusFilter === 'completed' && row.status !== 'Completed' && row.status !== 'Shipped') continue;
        }
        const dedupKey = row._txId
          ? `${row.orderId}::tx::${row._txId}`
          : `${row.orderId}::${(row.itemTitle || '').toLowerCase()}::${(row.sku || '').toLowerCase()}::${(row.variations || '').toLowerCase()}::${(row.personalization || '').toLowerCase()}::${row.quantity}::${row.itemPrice}`;
        if (!seenOrderItems.has(dedupKey)) {
          seenOrderItems.add(dedupKey);
          const cleanRow = { ...row };
          delete cleanRow._detailUrl;
          delete cleanRow._itemIdx;
          delete cleanRow._txId;
          delete cleanRow._qtyMatched;
          pageRowsOf.set(row.orderId, [...(pageRowsOf.get(row.orderId) || []), cleanRow]);
        }
      }
      // An order can be on two pages, when a new one came in meanwhile: the whole one counts.
      for (const [id, orderRows] of pageRowsOf) {
        if (wholeOrders.has(id)) continue;
        const whole = !orderRows.some(whyIncomplete);
        if (whole || !rowsOf.has(id)) rowsOf.set(id, orderRows);
        if (whole) wholeOrders.add(id);
      }

      reportProgress({
        type: 'HARVEST_PROGRESS',
        pagesScanned,
        totalRows: countRows().length,
      });

      if (!autoPaginate || pagesScanned >= maxPages) break;
      // Not when the list can be sorted another way than by order date (Etsy's New tab): newer orders can come after.
      if (!everyPage && normFrom && sawDateAtOrAfterFrom && pageValidDates > 0 && pageDatesAllOlderThanFrom) {
        break;
      }

      if (!usingLiveDomPagination && !autoClickOrders) {
        const nextUrl = findNextPageUrl(currentDoc, currentUrl);
        if (nextUrl && nextUrl !== currentUrl) {
          await pause(ORDER_PAUSE_MS);
          const res = await fetch(nextUrl, { credentials: 'include' });
          if (res.ok) {
            const html = await res.text();
            const parsedDoc = new DOMParser().parseFromString(html, 'text/html');
            const testCards = findAllOrderCards(parsedDoc);
            if (testCards.length > 0) {
              currentDoc = parsedDoc;
              currentUrl = nextUrl;
              continue;
            }
          }
        }
      }

      // Live React SPA pagination (also allows autoClickOrders on every page!)
      if (isLiveDoc && cards.length) {
        await backOnPage(cards.map((c) => c.orderId), pagesScanned);
        // The page buttons are drawn last: not seen yet is not the last page.
        if (!findNextPage() && (missing([]) || cards.some((c) => !c.card.isConnected))) await listIsDrawn(missing);
      }
      const next = isLiveDoc ? findNextPage() : null;
      const nextUrl = isLiveDoc ? next?.href : findNextPageUrl(currentDoc, currentUrl);
      const hasUrl = Boolean(nextUrl) && withoutHash(nextUrl) !== withoutHash(currentUrl);
      if (!next && !hasUrl) break;  // this was the last page
      if (next && (await openNextPage(shown && !missing([]) ? 1 : 2))) {
        usingLiveDomPagination = true;
        await listIsDrawn(missing);
        continue;
      }
      notOpened = pagesScanned + 1;
      if (!hasUrl) break;
      await pause(ORDER_PAUSE_MS);
      const res = await fetch(nextUrl, { credentials: 'include' });
      if (!res.ok) break;
      const html = await res.text();
      const parsedDoc = new DOMParser().parseFromString(html, 'text/html');
      if (findAllOrderCards(parsedDoc).length === 0) break;
      notOpened = 0;
      currentDoc = parsedDoc;
      currentUrl = nextUrl;
    }

    return {
      rows: countRows(), pagesScanned, rawRowsCount, listed: Array.from(listed), shipBy: Array.from(shipBy),
      exactDays: Array.from(exactDays), notOpened,
    };
  }

  window.__ORDER_HARVEST_LISTENER__ = (msg, _sender, sendResponse) => {
    if (msg && msg.type === 'EXTRACT_ETSY_ORDERS') {
      scrapeOrders(msg.options || {})
        .then((result) => sendResponse({ ok: true, ...result }))
        .catch((err) => sendResponse({ ok: false, error: err?.message || 'Extraction failed' }));
      return true;
    }
  };

  // For the button on the page.
  window.__ORDER_HARVEST__ = { scrapeOrders, countOrders: () => findAllOrderCards(document).length };

  chrome.runtime.onMessage.addListener(window.__ORDER_HARVEST_LISTENER__);
})();
