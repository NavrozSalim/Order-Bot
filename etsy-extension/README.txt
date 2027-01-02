OrderHarvest — Etsy Order CSV Exporter (Chrome Extension)
=========================================================

ENGLISH INSTALLATION GUIDE
1. Unzip this folder somewhere safe on your computer (e.g. Documents/OrderHarvest).
2. Open Google Chrome and go to: chrome://extensions
3. Turn ON "Developer mode" (top-right switch).
4. Click "Load unpacked" and select the unzipped OrderHarvest folder.
5. Sign in to Etsy and open: https://www.etsy.com/your/orders/sold
6. Click the OrderHarvest icon in your Chrome toolbar and press "Extract Orders & Download CSV".

ROMAN URDU INSTALLATION GUIDE (Urdu)
1. Is ZIP file ko apne computer par extract/unzip kar lein.
2. Google Chrome mein ja kar address bar mein likhein: chrome://extensions
3. Top-right corner par "Developer mode" ko ON karein.
4. "Load unpacked" button par click karein aur unzip kiya hua folder select karein.
5. Etsy Seller account login karein aur Orders page kholein: https://www.etsy.com/your/orders/sold
6. Chrome toolbar mein OrderHarvest extension par click karein aur "Extract Orders & Download CSV" dabayein — aapki CSV file download ho jayegi!


VERSION 1.5.5 (SellerPilot)
- The file also has the Ship by day of the orders on the New tab that SellerPilot has already (Status "In SellerPilot", no
  address), so that a day that was changed on Etsy is changed in SellerPilot too. These orders are still not opened.

VERSION 1.5.4 (SellerPilot)
- An order whose buyer typed the state in the city field too ("Springfield, CT, CT") is read. Before, its ZIP code was read
  wrongly and the order was left out as "no ZIP code". The city in the file is Springfield. The same for the state's full
  name, the ZIP code or USA in the city.
- The list shows only the name and the city. That is no longer taken for an address, so an opened order whose address comes
  late really gets the 3 more seconds and the second try of 1.5.3.
- An address that is not clear (the street and the city on one line, or another country without state or ZIP code) is left
  out and named, never saved in the wrong fields.

VERSION 1.5.3 (SellerPilot)
- Every order of the New tab is read. Before, orders could be missed when Etsy was slow: the reading began with the first
  order on the page, stopped without a word when the next page came late, and lost its place when Etsy showed the first page
  again after an order was opened. Now it waits until the list is drawn and has the number of orders of the New tab, scrolls
  to its end, presses Next once more when nothing happens, and goes back to the page where it was.
- An opened order whose address or SKU comes late is looked at for 3 more seconds, and opened a second time when needed.
- The word "tracking" on an order no longer makes it a shipped one. A tracking number has at least 6 digits.
- All orders in one box (all that ship on one day) are read, not only the first.
- A page of the list that did not open is named in the line next to the button. The line shows the version.

VERSION 1.5.2 (SellerPilot)
- Order Date is the day the order was placed on Etsy, in New York, from the order time in Etsy's own data when the page
  has it. Otherwise it is the day that the page shows. "Today" and "Yesterday" are days in New York too. Before, they
  followed the clock of the computer. The line next to the button says how many dates came from the order time.

VERSION 1.5.1 (SellerPilot)
- "Ship today" and "Ship tomorrow" are read too. Before, such an order was saved without its Ship by day. The day is the
  one in New York, whatever the clock of the computer.

VERSION 1.5.0 (SellerPilot)
- The button saves the open orders of the New tab that were placed today or in the 2 days before. It looks at every page of
  the list, but opens only the orders that go in the file.
- The fetch bot also says since which day and which orders SellerPilot has already: those are not opened.
- An older order that SellerPilot does not have yet is named in the line next to the button, not saved.
- The button no longer works on the Completed tab.
- Chrome keeps the old version until you open chrome://extensions and click the round reload arrow of this extension.

VERSION 1.4.0 (SellerPilot)
- With only one order on the page the whole page was taken for that order: Etsy's search panel opened and the order was
  not saved. The order's box now ends where the page's menu, tabs and search box begin, and only a link or button of the
  order itself is pressed to open it.
- The number on Etsy's "New" tab is compared with the orders that were read. The button says so when one is missing.

VERSION 1.3.0 (SellerPilot)
- On the Completed tab the button also saves the canceled orders of the last 2 days. No order from that tab is ever
  called "Open", so the web app never buys one by itself.

VERSION 1.2.0 (SellerPilot)
- On the Completed tab the button is "SellerPilot: download shipped orders": the orders placed in the last 2 days that
  are already shipped. The fetch bot presses it after the open orders. The web app adds the ones it does not have and
  never buys them by itself.
- An order is only opened with its own "order details" link: buttons such as Refund, Mark as complete or Buy shipping
  label are never pressed.
- Chrome keeps the old version until you open chrome://extensions and click the round reload arrow of this extension.

VERSION 1.1.0 (SellerPilot)
- A button on the Etsy orders page: "SellerPilot: download open orders". The fetch bot presses it; you can too.
- The file goes straight to Downloads. Only open orders. Orders are opened one after the other, with pauses.
- An address with an apartment line and no country is read correctly. An order without a full address, SKU or price is
  left out of the file, and the line next to the button names it.
- Fetch laptops load it from %USERPROFILE%\SellerPilotFetchBot\app\etsy-extension.
