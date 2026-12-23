const defaults = window.ORDER_HARVEST_DEFAULTS || {
  columns: [],
  delimiter: ',',
  dateFormat: 'YYYY-MM-DD',
  includeBom: true,
  autoPaginate: true,
  autoClickOrders: true,
  maxPages: 10,
  filenamePrefix: 'etsy-orders',
  defaultStatusFilter: 'all',
  dateFrom: '',
  dateTo: '',
};

const statusFilterEl = document.getElementById('statusFilter');
const delimiterSelectEl = document.getElementById('delimiterSelect');
const dateFormatSelectEl = document.getElementById('dateFormatSelect');
const dateFromInputEl = document.getElementById('dateFromInput');
const dateToInputEl = document.getElementById('dateToInput');
const clearDateRangeBtnEl = document.getElementById('clearDateRangeBtn');
const autoClickOrdersEl = document.getElementById('autoClickOrders');
const autoPaginateEl = document.getElementById('autoPaginate');
const includeBomEl = document.getElementById('includeBom');
const maxPagesLabelEl = document.getElementById('maxPagesLabel');
const statusBoxEl = document.getElementById('statusBox');
const statusTextEl = document.getElementById('statusText');
const progressWrapEl = document.getElementById('progressWrap');
const progressFillEl = document.getElementById('progressFill');
const extractBtnEl = document.getElementById('extractBtn');
const colCountEl = document.getElementById('colCount');
const openOrdersLinkEl = document.getElementById('openOrdersLink');

statusFilterEl.value = defaults.defaultStatusFilter || 'all';
delimiterSelectEl.value = defaults.delimiter || ',';
dateFormatSelectEl.value = defaults.dateFormat || 'YYYY-MM-DD';
dateFromInputEl.value = defaults.dateFrom || '';
dateToInputEl.value = defaults.dateTo || '';
autoClickOrdersEl.checked = defaults.autoClickOrders !== false;
autoPaginateEl.checked = Boolean(defaults.autoPaginate);
includeBomEl.checked = Boolean(defaults.includeBom);
maxPagesLabelEl.textContent = String(defaults.maxPages || 10);
colCountEl.textContent = `${defaults.columns.length} columns active`;

function syncDateRangeUi() {
  const hasAny = Boolean(dateFromInputEl.value || dateToInputEl.value);
  clearDateRangeBtnEl.classList.toggle('hidden', !hasAny);
  dateToInputEl.min = dateFromInputEl.value || '';
  dateFromInputEl.max = dateToInputEl.value || '';
}

syncDateRangeUi();
dateFromInputEl.addEventListener('change', syncDateRangeUi);
dateToInputEl.addEventListener('change', syncDateRangeUi);
clearDateRangeBtnEl.addEventListener('click', () => {
  dateFromInputEl.value = '';
  dateToInputEl.value = '';
  syncDateRangeUi();
});

function setPopupStatus(mode, text, percent) {
  statusBoxEl.className = mode ? `status-box ${mode}` : 'status-box';
  statusTextEl.textContent = text;
  if (typeof percent === 'number') {
    progressWrapEl.classList.remove('hidden');
    progressFillEl.style.width = `${Math.max(8, Math.min(100, percent))}%`;
  } else {
    progressWrapEl.classList.add('hidden');
  }
}

openOrdersLinkEl.addEventListener('click', (e) => {
  e.preventDefault();
  chrome.tabs.create({ url: 'https://www.etsy.com/your/orders/sold' });
});

chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === 'HARVEST_PROGRESS') {
    let pct = 28;
    if (msg.detailTotal && msg.detailIndex) {
      pct = 20 + Math.round((msg.detailIndex / msg.detailTotal) * 72);
    } else if (msg.pagesScanned) {
      pct = Math.min(92, 18 + msg.pagesScanned * 15);
    }
    const text = msg.detailText
      ? `Page ${msg.pagesScanned}: ${msg.detailText}`
      : `Scanning page ${msg.pagesScanned}... Found ${msg.totalRows} order rows.`;
    setPopupStatus('scanning', text, pct);
  }
});

extractBtnEl.addEventListener('click', async () => {
  extractBtnEl.disabled = true;
  extractBtnEl.textContent = 'Extracting Orders...';
  setPopupStatus('scanning', 'Checking active Etsy Seller Manager tab...', 12);

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url || !tab.url.includes('etsy.com/your/')) {
      setPopupStatus(
        'error',
        'Please open your Etsy Seller Orders page (etsy.com/your/orders/sold) first, then try again.'
      );
      extractBtnEl.disabled = false;
      extractBtnEl.textContent = 'Extract Orders & Download CSV';
      return;
    }

    const activeDateFrom = dateFromInputEl.value || '';
    const activeDateTo = dateToInputEl.value || '';

    // Ensure content script is injected even on already-open tabs
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ['config.js', 'orders-file.js', 'content.js', 'page-button.js'],
    });

    const response = await chrome.tabs.sendMessage(tab.id, {
      type: 'EXTRACT_ETSY_ORDERS',
      options: {
        autoPaginate: autoPaginateEl.checked,
        autoClickOrders: autoClickOrdersEl.checked,
        maxPages: defaults.maxPages || 10,
        statusFilter: statusFilterEl.value,
        dateFrom: activeDateFrom,
        dateTo: activeDateTo,
      },
    });

    if (!response || !response.ok) {
      throw new Error(response?.error || 'Could not read orders from this tab.');
    }

    if (!response.rows || response.rows.length === 0) {
      const emptyMsg =
        (activeDateFrom || activeDateTo) && response.rawRowsCount > 0
          ? 'No orders matched your selected date range or status filter.'
          : 'No orders found on this page. Make sure your orders list is visible and try again.';
      setPopupStatus('error', emptyMsg);
      extractBtnEl.disabled = false;
      extractBtnEl.textContent = 'Extract Orders & Download CSV';
      return;
    }

    const csvText = buildCsv(
      response.rows,
      defaults.columns,
      delimiterSelectEl.value,
      includeBomEl.checked,
      dateFormatSelectEl.value
    );

    const dateStamp = new Date().toISOString().slice(0, 10);
    const filename = `${defaults.filenamePrefix || 'etsy-orders'}-${dateStamp}.csv`;
    const rangeTag =
      activeDateFrom || activeDateTo
        ? ` (${activeDateFrom || '...'} to ${activeDateTo || '...'})`
        : '';

    chrome.runtime.sendMessage(
      {
        type: 'DOWNLOAD_CSV',
        filename,
        csvText,
      },
      (dlRes) => {
        if (dlRes && dlRes.ok) {
          setPopupStatus(
            'success',
            `Exported ${response.rows.length} rows${rangeTag} across ${response.pagesScanned} page(s) to ${filename}.`,
            100
          );
        } else {
          // Direct Blob fallback
          const blob = new Blob([csvText], { type: 'text/csv;charset=utf-8;' });
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          a.download = filename;
          a.click();
          setPopupStatus(
            'success',
            `Downloaded ${response.rows.length} order rows${rangeTag} as ${filename}.`,
            100
          );
        }
        extractBtnEl.disabled = false;
        extractBtnEl.textContent = 'Extract Orders & Download CSV';
      }
    );
  } catch (err) {
    setPopupStatus('error', err?.message || 'Unexpected error while extracting orders.');
    extractBtnEl.disabled = false;
    extractBtnEl.textContent = 'Extract Orders & Download CSV';
  }
});
