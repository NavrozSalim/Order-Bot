chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === 'DOWNLOAD_CSV') {
    const dataUrl = 'data:text/csv;charset=utf-8,' + encodeURIComponent(msg.csvText);
    chrome.downloads.download(
      {
        url: dataUrl,
        filename: msg.filename || 'etsy-orders.csv',
        saveAs: false,
      },
      (downloadId) => {
        if (chrome.runtime.lastError || !downloadId) {
          sendResponse({ ok: false, error: chrome.runtime.lastError?.message });
        } else {
          sendResponse({ ok: true, downloadId });
        }
      }
    );
    return true;
  }
});
