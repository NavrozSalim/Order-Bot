# Order bot

Reads a marketplace order export plus a SKU mapping file, checks vendor stock, fills the vendor checkout from the
order, and (only with `--place`) places the order on a purchase account you already own.

* `run_us.py` — marketplaces `sears`, `reverb`; vendors `amazon`, `ebay`
* `run_au.py` — marketplaces `kogan`, `bigw`; vendors `amazon_au`, `ebay_au`, `costco_au`, `costway_au`, `vevor_au`

**Default is a dry-run**: the cart and ship-to are filled and the bot stops before the final place-order click
(status `ready_for_payment`). A real purchase happens only when the command includes `--place`.

## One-time setup

```
pip install -U -r requirements.txt            # keeps Playwright new enough for the installed Chrome
copy accounts.example.json accounts.json      # local only, git-ignored; no passwords or card numbers
copy portals.example.json portals.json        # local only, git-ignored
```

1. Edit `accounts.json`: one entry per purchase account (`name`, `chrome_profile`, `email`). The account name selects
   the vendor. Optional per-account keys: `user_data_dir`, `debug_port` (default 9222 + position in the file),
   `chrome_path`.
2. **Sign in to each bot profile once.** Every account and seller portal has its own folder
   `chrome-profiles/<chrome_profile>` (separate from your normal Chrome). Open it with the shop's name, e.g.
   `python open_profile.py "Profile 2" ebay` (or `amazon`, `costway`, `costco`, `vevor`, a web address, or nothing).
   It opens the bot's own kind of Chrome with the sign-in the bot saved last time, opens the shop and says
   "signed in as …", "NOT signed in" or "blocked page". Sign in to the **website only** (not to Chrome / Google),
   tick "Stay signed in" / "remember me", and close the window: the sign-in is saved for the bot every 5 s and when
   the window closes, also the shop's "session" sign-in that a plain Chrome window forgets on closing (`--plain`
   opens the old plain window, nothing saved). Leave the command window open until Chrome is closed. A shop's
   blocked / error page is reported as "blocked", not as "Sign-in needed" (signing in again does not help there).
   **If a shop blocks the bot's own Chrome** (eBay's "Something went wrong on our end" page while you are signed in),
   start a normal Chrome instead: `python open_chrome.py "Profile 2" ebay`, sign in in that window and leave it open.
   The bot attaches to it for that profile (it has its own debugging port, the same every time); close it and the
   bot goes back to starting its own Chrome.
   The bot starts Chrome on that folder itself (or
   attaches when a Chrome is already open on the account's `debug_port`). It never logs in, never types a card
   number, and does not solve captchas or 2FA. Keep the window visible while the bot runs.
   Your normal Chrome profiles cannot be used directly: Chrome blocks automation on its default profile folder.
   To reuse their logins, close Chrome and run `python copy_profiles.py`: it copies `Default`, `Profile 1` ...
   into `chrome-profiles/<same name>`, so `"chrome_profile": "Profile 4"` works. The copy is a snapshot.
3. Costco AU needs an active member login. Vevor may use guest checkout.

## AU laptop and US laptop

Each laptop runs its own agent (`run_agent.bat`) with its own `agent.json` and its own order-bot token:

* AU laptop: `"regions": ["au"]`, plus the AU VPN (`vpn_account`, `vpn_ip`).
* US laptop: `"regions": ["us"]` and `"vpn_account": ""` (no AU VPN).

The web app then hands each laptop only the orders of stores in its country. A laptop without `regions` takes jobs of
every country, so set it on both as soon as two laptops run. A job of the other country (from a web app that is not
yet updated) is refused before Chrome opens, and nothing is bought.

## Commands

```
python run_us.py --marketplace sears  --orders "path\to\orders.xlsx" --mapping "path\to\mapping.xlsx" --account company-a-amazon
python run_us.py --marketplace reverb --orders "path\to\orders.xlsx" --mapping "path\to\mapping.xlsx" --account company-a-ebay
python run_au.py --marketplace kogan  --orders "path\to\orders.xlsx" --mapping "path\to\mapping.xlsx" --account company-a-vevor
python run_au.py --marketplace bigw   --orders "path\to\orders.xlsx" --mapping "path\to\mapping.xlsx" --account company-a-costco
```

Add `--place` to really buy. **Use `--place` only after a dry-run looks right.**
`run_us.bat` / `run_au.bat` pass their arguments through to the matching script.

`--account` also selects the vendor. Lines whose mapped vendor differs stay in the remaining file as `wrong_vendor`;
run again with the other account to process them.

## Files

Order files: the marketplace is detected from the header row (row 1, one sheet) and must equal `--marketplace`,
otherwise the bot stops before opening a browser and prints what it detected.

Mapping file header: `SKU | Vendor | Vendor URL | Vendor SKU`. SKU matching is trimmed and case-insensitive; a SKU
listed twice, a vendor from the wrong region, or a URL host that does not belong to the vendor rejects the file.
Vendor SKU is checked on the page for Costway and Vevor.

A file with the same order id and SKU on more than one row is rejected as a whole (duplicate keys printed, nothing
written, browser never opened). The same order id with different SKUs is fine; each line is bought separately.

Output (git-ignored), rewritten after every line:

* `output/<marketplace>-done.xlsx` — `purchased` and `ready_for_payment` lines. Lines with a vendor order number
  are skipped on later runs (`skipped_already_purchased`).
* `output/<marketplace>-remaining.xlsx` — everything else, with its status.
* `output/<marketplace>-log.txt`, `output/screenshots/` (screenshots can show addresses; keep `output/` private).

Columns: `order_id, sku, buy_qty, vendor, vendor_url, stock_seen, status, vendor_order_number, error, screenshot`.
Statuses: `skipped_status, skipped_already_purchased, unmapped_sku, wrong_vendor, stock_unknown, out_of_stock,
ready_for_payment, purchased, failed`.

If the final click succeeded but the order number could not be read, the line is recorded as `purchased` with order
number `UNREAD` (so a rerun cannot buy it twice) and an error asking you to check the vendor account.

## Behaviour to know about

* A captcha, login wall, 2FA prompt, unconfirmable address widget or failed click marks that line `failed`, saves a
  screenshot and moves on.
* Before each purchasable line the bot **empties the cart** of the purchase account so leftovers from dry-runs are not
  bought with it. Do not use an account whose cart you care about. Amazon US: when Amazon still counts an item after
  that, the bot looks for the item's delete button in the page itself (`_CART_JS` in `vendors/amazon.py`). An item that
  stays stops the order and is named in the error. An account can have a second cart on the same page (Amazon Fresh,
  Whole Foods), which Amazon counts at the top too. The bot leaves it alone: when the normal cart is empty the order goes
  on, the normal cart must then show exactly this order's quantity, and only its own checkout button is clicked.
* Stock is read from the number the page shows. "In stock" with no number (Amazon) counts as 99, like the web
  app check; the quantity box still refuses a quantity the vendor cannot sell. Text with neither means `stock_unknown`
  and nothing is added to the cart.
* Costway / Vevor: the account email is optional. The signed-in Chrome profile fills the checkout email; only an
  empty email box with no account email fails the line.
* Costco AU / Costway AU refuse PO Box and Parcel Locker addresses. Costco AU only submits an address picked from a
  suggestion that matches suburb and postcode.
* **eBay AU checkout (PayPal, American Express).** Product page: postage to the customer's postcode is checked,
  stock / price / quantity as usual, then **Buy It Now**. Checkout "Send to": **Change** -> **Add a new address**
  -> the customer's details, "Save as primary address" **unticked** (the account's own address stays primary; the
  billing address is the account's) -> **Add**; the Send to box must then show the customer's address. "Review
  order": "Item (N)" must be the order's quantity; postage: the **free** option arriving within **7 days**, else the
  cheapest one within 7 days (the last day of "9 - 11 Dec" counts); none within 7 days: `delivery_too_late`, not
  bought. **Order total** (item + postage) must be within Max Total, or `loss_after_delivery`. With --place:
  **PayPal** -> **Pay with PayPal** -> in PayPal the **American Express** card -> **Pay**; the order number
  (`12-34567-89012`) is read from eBay's success page. A PayPal sign-in or security check waits for the person at the
  laptop; the bot never types a password. The eBay AU profile must be signed in to eBay and to PayPal (with the
  American Express card saved in PayPal).
* **Costway AU checkout (card, not PayPal).** The customer's address is added as the shipping address, **Standard
  Shipping** is always ticked (never Local Collection; no Standard Shipping: not ordered), payment **Credit Card**,
  "My billing and shipping address are the same" is unticked (the billing address stays the account's default), then
  the card is typed and **Place Order** is pressed; the order number is read from the success page. The card is typed
  only when the order is placed, right before Place Order (a dry run stops with the card boxes empty). A card Costway
  refuses fails the line; a bank check (3-D Secure) waits for the person at the laptop. No screenshot is taken of a
  page once the card is typed, and the card boxes are emptied when the order stops before paying.

  **Order number.** Read from the thank-you page. Costway sometimes shows "Something went wrong" after Place Order
  although the order was made: the bot then opens **My Orders** (in a new tab, same profile) and takes the one order
  that was not in the list before it paid (the list is read just before paying). Several new orders, none yet after
  30 s, or a list that was not readable: the number stays UNREAD (type it on the Orders page). **Recheck order ID**
  uses the same list: the one order whose row names the customer (and the product when several do); several orders
  for the customer are listed in the message, never guessed.

  **Set the card on the bot laptop** (never in the web app, never committed): Windows environment variables, or a
  `.env` file in the bot folder (ignored by git), then restart the agent:

  ```
  ORDERBOT_CARD_NUMBER=4111 1111 1111 1111
  ORDERBOT_CARD_EXPIRY=08/29
  ORDERBOT_CARD_CVC=123
  ORDERBOT_CARD_NAME=Name On Card        (only if Costway's card form asks for it)
  ```

  The values are never logged or shown; the window says "card ending 1111". Not set: the line fails before checkout
  with the names of the missing variables.
* **The right product (US only).** Right after the product page opens, the bot compares the ASIN (Amazon US) or the item
  number (eBay US) the page shows with the one in the order's product link (`vendors/product_id.py`). Another product:
  the link is opened one more time, then the line is `failed` ("Amazon opened ASIN ..., this order needs ...") and nothing
  is bought. A page that shows no ID is not bought from either. The same check runs before a price is reported to the web
  app. eBay has one item number for all colours and sizes of a listing, so a wrong choice there is not seen by this check.
* **US ZIP code with 9 digits.** Shops put their own last 4 digits on an address (the order says 06400-1111, Amazon shows
  06400-2222). The order is bought when the first 5 digits, the customer's name, the house number and the street name are
  on the checkout page; until 2027-01-02 it stopped with "address not confirmed (missing postcode)".
* **Customer postcode on the product page.** Right after the product page opens, before stock and price are read:
  * Amazon AU: "Deliver to" at the top of the page is set to the customer's postcode (the postcode,
    then the customer's suburb from Amazon's list for it, then Apply; no matching suburb picks that postcode's first
    one). If it does not change,
    or Amazon says the item cannot be delivered there, the line is `failed` and nothing is bought.
  * Amazon US: "Deliver to" is not touched, so the product page is opened once and stock and price are those of the
    account's own location. The customer's address is entered at checkout: no delivery date there, a date after the day
    limits or an Order Total above Max Total means nothing is bought.
  * eBay AU: the item's postage calculator is asked about the customer's postcode and quantity. "Doesn't post to" fails
    the line; no answer goes on to checkout, which uses the customer's address anyway.
  * Costco AU, Costway AU, Vevor AU: the product page has no postcode to set; the address is entered at checkout.
* **Amazon checkout: delivery, packaging, profit** (after the shipping address, before Place your order; also in a
  dry run). Days are counted from the day the bot buys:
  * The delivery option must arrive within 8 days; if none does, within 15 days (the date is saved and the Orders page
    shows it as later than 8 days). Nothing within 15 days: the line is `delivery_too_late` and nothing is bought.
    **Force process** on the Orders page then sends `Late Delivery OK` = yes (7th mapping column): the earliest option is
    taken, whatever its date (Amazon, eBay AU and US). Max Total still applies unless a loss was forced too.
  * Among the options inside the limit: the cheapest, then the earliest date, then the first one (two options with
    the same date and price: the first).
  * When Amazon asks how to pack, "Reduce packaging, dispatch in manufacturer's container" is selected.
  * The Order Total (items + delivery fee) must not be above the mapping's `Max Total` (6th column, written by the
    web app so the order keeps a profit). Above it: `loss_after_delivery`, nothing is bought, and the Orders page shows
    the loss for review (Force process buys it anyway and sends no Max Total). An unreadable Order Total with a
    Max Total set fails the line.
  * Result columns `delivery_date`, `delivery_days`, `delivery_fee`, `delivery_text`, `checkout_total` and `paid_with`
    ("Card-" and the last 4 digits of the card the bot chose, or "PayPal"; for the Excel export) go back to the
    web app, which shows the arrival date on the order.
* **Vendor selectors are best-effort.** They were written without access to logged-in vendor pages and will need
  adjusting in `vendors/*.py` on the first supervised dry-runs (Costco, Costway and Vevor often show no stock number,
  which yields `stock_unknown`). Run dry-runs on real lines and watch the window before ever using `--place`.

## Tests

```
python -m pytest
```

Tests use small synthetic workbooks (real headers, fake people) and a mocked browser; no vendor site is opened.
The real order exports are never copied into the repo, and `*order file*.xlsx` is git-ignored.

## Running from the web app (laptop agent)

The Auto Order Bot page does not start the bot on the web server. It queues the run, and this laptop picks it up:

1. Create a token on the server for the person who owns the stores (scope `order-bot`):
   `python manage.py create_ingest_token --label orderbot-laptop --scopes order-bot --owner-email you@example.com`
2. On the laptop: copy `agent.example.json` to `agent.json`, set `server` (the web app URL) and `token`.
3. Double-click `run_agent.bat` and leave it open. Chrome opens on this laptop when a run starts.
4. In the web app: upload the order file (new each day) and the mapping, pick the account, then Dry run or Place orders.

**The agent window shows every step.** While a run goes, the window prints the bot's steps as they happen
(`| ---- line 1 of 3: order ... sku ...`, `open product`, `set delivery postcode`, `read stock`, `add to cart`,
`click Proceed to checkout`, `checkout: delivery option`, `place order` ...). When a line fails it says the step and the
code line: `FAILED at step 'add to cart': VendorError: could not find: ... [vendors/amazon.py:512 in add_to_cart]`.
After each run a box gives the exit code, what it means (0 finished, 1 the bot stopped or was killed, 2 file refused,
3 Chrome did not start, 4 unexpected error) and every line's outcome. "ACTION NEEDED ON THIS LAPTOP" means the bot
waits for you (sign-in, captcha). If the agent itself crashes it prints `AGENT CRASHED` with the error, and
`run_agent.bat` shows the exit code and restarts it after 30 s. Everything the window shows is also saved in
`logs\agent-<date>.log` (kept 14 days), so the reason is there even after the window was closed.

**SoftEther VPN.** When `run_agent.bat` starts, the agent connects the SoftEther VPN Client connection `AU-OLD`
(`vpncmd localhost /CLIENT /CMD AccountConnect AU-OLD`) and waits until the laptop's public IP is `103.100.38.134`.
Before every job (Fetch, Process, Recheck order ID, Dry run) it checks the public IP again; on any other IP the job is
stopped and the web app shows "VPN AU-OLD is not connected". Nothing is bought or fetched off the VPN. It connects
only once: if the VPN drops, connect `AU-OLD` in SoftEther VPN Client Manager or restart `run_agent.bat`. The connection
itself (server, user, password) is set up in SoftEther VPN Client Manager; the agent stores no VPN password.
agent.json: `vpn_account` (default `AU-OLD`; `""` turns the step off), `vpn_ip` (default `103.100.38.134`),
`vpncmd` (full path to `vpncmd.exe`; blank looks in `Program Files\SoftEther VPN Client`), `vpn_wait_seconds` (60).

The agent downloads the two files and the generated accounts file, runs `run_us.py` / `run_au.py`, uploads the done,
remaining and log files while it works and again at the end, then deletes the order export and accounts file from
`work/`. Cancelling a run in the page stops the bot on the laptop. `chrome_profile` / `user_data_dir` on a purchase
account refer to folders on this laptop. Screenshots stay on the laptop under `work/<run id>/output/screenshots/`.

## One-click fetch laptops

US stores: a fetch laptop downloads the orders file of its account (WMS, ZAK, INHA, ...) and puts tracking numbers on its
Reverb and Etsy orders, both only on a click. One laptop can do it for one account or for several. Buying stays on the buying
laptops. A fetch laptop never gets a purchase, and a buying laptop never gets a Reverb or Etsy fetch or upload.

Set one up:

1. In the app: Orders, **Fetch laptops**, **Download setup** next to the account.
2. Copy the file to that laptop and double-click it. It installs its own Python, the libraries, Chrome if it is
   missing, and the bot, in `%USERPROFILE%\SellerPilotFetchBot`. Nothing on the laptop has to be there before.
3. Pick the SoftEther connection (IP) of the account, or "No VPN: this laptop's own internet". Setup connects it, shows
   the IP and asks if it is right. A laptop without any SoftEther connection that was set up before is not asked.
4. Pick the Chrome profile that is signed in to Reverb. If none is, pick one and sign in when Reverb opens. Chrome is
   not closed and nothing is copied. An account without a Reverb store in the app skips this.
5. Pick the Chrome profile that is signed in to the account's Etsy shop (it may be another one), or "No Etsy shop here".
   Setup then shows how to load the orders extension into that profile, once: Chrome lets only a person do that.

The setup makes two desktop icons: **<account> fetch bot** (starts by itself with Windows; keep the window open and the
laptop awake and unlocked) and **<account> Reverb sign-in** (opens Reverb in that profile, to sign in and to check it).

- **Several accounts on one laptop:** run the setup file of each account on it, one after the other. Setup asks "This
  laptop already fetches the orders of AMH. Add SSL to it too?". One window, **Fetch bot**, fetches for all of them, one
  at a time (`fetch_accounts.py`). Each account has its own token, Chrome profile, SoftEther connection and Reverb shop:
  the first one in `agent.json` and `shop.json`, the others in `accounts/<account>/`.
- **IP:** the bot connects the account's connection, turns the others off and checks the IP before it opens the shop
  (`core/softether.py`, `laptop_ip.py`). On another IP nothing is opened and the Orders page says why. Before it changes
  the IP it waits until a person has closed all Chrome windows, for at most `human_wait_minutes`, because an open shop
  would see the change. It never closes Chrome itself.
- **What Fetch does:** `reverb.com/my/selling/orders?status=awaiting_shipment`, Export, Orders, Download Export, then it
  sends the file to the app (`core/reverb_portal.py`). The file has only the orders that wait for shipment. The page with
  all orders is not used: for a shop with many orders Reverb only emails that file. It runs only when someone clicks Fetch.
- **What Upload does:** for each number the user sent with Upload or Upload tracking on the Orders page: opens the order,
  opens its form, chooses the carrier, fills in the number, reads both back and saves, once. Then it opens the order again
  to see that the shop shows the number (`core/upload_tracking.py`). The shop marks the order as shipped and emails the
  buyer, so nothing is saved when the page, the carrier or the number is not exactly right; the Orders page then says why.
  An order that already shows the number is left alone. If the click was made but the shop does not show the number, it says
  "look at the order" and does not click again. When the shop calls a carrier something else, set its name in Upload
  tracking, Couriers. Amazon's TBA numbers are never uploaded.
  - Reverb (`core/reverb_tracking.py`): `reverb.com/my/selling/orders/<order number>`, Add Tracking Info, Shipping Provider,
    Tracking Number, Add Tracking.
  - Etsy (`core/etsy_tracking.py`): `etsy.com/your/orders/sold?order_id=<order number>`, Complete order (in the opened order,
    or in the menu of the order's Update progress button), Shipping carrier, Tracking number, Complete order. The page also
    shows other orders: a button counts only when the nearest order number around it is this order's. Ship date and note stay
    as Etsy sets them. The orders extension is not used for this.
    On the real form the number box has a broken name ('[object Object]') and the lists have none, so the bot finds them by
    the words above them.
  - Reverb's form can be on a page of its own. It counts as this order's because the bot opened it with the only Add Tracking
    Info button of this order's page; an address with another order's number is refused.
  - When the click on the last button did nothing at all, the bot opens the order again and clicks once more, with the mouse.
  - First real tries on 2026-12-31: both stopped before the last click, for the reasons above. The next try is open.
- **Etsy:** Etsy gives no orders file, so the extension in `etsy-extension` reads `etsy.com/your/orders/sold`, opens the
  orders that lack details one after the other, and saves them as a CSV. The bot presses Etsy's **New** tab, then the
  extension's button, and reads the line next to it (`core/etsy_portal.py`). An order without a full address, SKU or price is left out, and the
  Orders page names it. After a change to the extension's files, click its reload arrow on chrome://extensions once:
  Chrome keeps the version it has loaded, also when its windows are closed and it runs on in the background.
- **Which Etsy orders:** every open order of the New tab that the app does not have yet, whatever its date (since 2027-01-01;
  before, only the last 2 days). The app sends a first day and the numbers of its orders with the job; the bot puts them at
  the end of the page's address (`#sellerpilot_2000-01-01_4200000001`), and the extension does not open the orders that the
  app has (`fetch-options.js`). The Completed tab is not read. When a person presses the extension's button, it still takes
  the last 2 days only. An extension before 1.5.0 opens every New order, also the ones the app has. When the New tab is not
  found, the tab that Etsy opened is read and the Orders page says so.
- **Ship by date of orders that are here:** the shop can change it on Etsy. Since extension 1.5.5 the file also has the Ship by
  day of the New orders that the app has (Status "In SellerPilot", without an address), and a Fetch puts it on the order.
  Nothing else of such an order changes, and it is not opened.
- **No Etsy order is missed:** the bot presses the extension's button when the list is drawn and has the number of orders that
  the New tab says. When the extension says that orders are missing ("Etsy shows 14 new orders, but only 12 could be read", or
  one without its address), the bot reads the list again for only those, twice at most, and puts them in the same file. What
  is missing after that is named on the Orders page. An order without a SKU is not looked for again. The bot window shows
  "orders are missing, so the list is read again for those". Needs extension 1.5.3 for the slow pages; with an older one in
  Chrome the Orders page asks for the reload arrow. Since 1.5.4 an order whose buyer typed the state in the city field too
  ("Springfield, CT, CT 06400") is read; before, it was left out with "no ZIP code".
- **Order date:** the file's Order Date is the day the order was placed, in New York. The extension takes it from the order
  time in Etsy's data when the page has it, else from the day that Etsy's page shows. The bot window says how many of each
  ("Order dates: 3 from Etsy's order time, 0 as the page shows them"). A day that the page shows can follow the clock of the
  laptop; that is not confirmed. The bot never changes the clock.
- **Which Chrome:** the laptop's normal Chrome, in a new window that the bot closes again (`core/own_chrome.py`). When
  Chrome was closed before, the bot closes it whole after the fetch or upload, also the old windows that Chrome brought
  back at its start. When a person had Chrome open, only the bot's page is closed. It
  presses the page's buttons by name through Windows UI Automation. A copy of the profile does not work: since Chrome
  136 a separate Chrome folder cannot read the normal one's sign-ins. Chrome's setting "Ask where to save each file"
  must be off.
- **Sign-in page, "are you human", "please wait":** the bot beeps and waits for a person (`human_wait_minutes`). It
  never solves a check or types a password. On Etsy also when it comes while the orders are read: the window stays open,
  and when the person is done the bot reads the orders from the start.
- **Wrong shop:** the first sign-in is remembered in `shop.json`; another shop stops the fetch. The app also refuses a
  file whose orders belong to another store.
- **Updates:** the app hands out the newest `main` of this repo. The laptop looks every minute, never during a job, and
  restarts with it (`laptop_update.py`), so a push to `main` reaches every one-click laptop by itself in about 2
  minutes. A version that cannot be installed is tried again after half an hour. `agent.json`, `shop.json` and the logs
  are kept.
- **New laptop for an account:** download a new setup file. The old laptop stops working at once.

## One-click buying laptop (US)

A laptop that buys the US orders of its stores, set up with one file. There can be several, each with its own stores,
purchase accounts and IP: an order goes only to the laptop of its store. The laptop that was set up before this could be
chosen has no list in the app and buys for every US store that no other laptop was given. The AU laptop and laptops set
up by hand (`run_agent.bat`) work as before.

1. In the app, open a US store on the Orders page, click **Buying laptops**, **Add laptop**, give it a name and its stores,
   then **Download setup**.
2. On the laptop, double-click the file. It installs Python, the libraries and Chrome when they are missing.
3. Type the last 4 digits of the card of each store, and the names on your own saved Amazon and eBay addresses.
4. Pick the SoftEther connection (IP) of this laptop, or "No VPN: this laptop's own internet". Add the connection in
   SoftEther VPN Client before the setup.
5. One window lists the stores. For each store, pick where its purchase account is signed in on this laptop: a **Chrome**
   or **Edge** profile, the bot's own Chrome (it opens empty: sign in there once), or "Nowhere yet", then nothing is
   bought for it. For each profile you picked, add Microsoft's Playwright Extension to it and copy its key into the setup
   window (both once per profile). Setup then looks whether every account is signed in, and offers to open it again or to
   choose another place when it is not. Purchase accounts in the app are not needed first: stores with the same profile
   have one login, and each login gets its own account in the app (`AMH Amazon`) when it shares one with other stores.

- **IP:** the bot checks it before every order and connects it again when it is off. On another IP it buys nothing and
  the order says so. Setup warns when a fetch bot or listing bot is on the same laptop: they would change the IP under
  each other.
- Everything is in `%USERPROFILE%\SellerPilotOrderBot`: `app` (this repo), `python`, `start.bat`, `settings.bat`. Desktop
  icons: **US order bot** (also starts with Windows) and **US order bot settings** (cards, IP and sign-in again, also
  after the laptop was given another store in the app).
- `agent.json` gets `"buy_laptop": true`. With it: a store without a card in `store_cards` buys nothing, every purchase
  account has its own Chrome profile made from its name in the app (rename the account there: choose and sign in again), only one
  such bot runs, and the bot updates itself from `main` when it has no order in work.
- **Addresses (Amazon US and eBay US, every US laptop):** the bot types each customer over an address it saved for an
  earlier customer (Edit), so the purchase account does not get a new address for every order. It remembers the
  addresses it typed in `work/bot-addresses.json`, the last 10 per purchase account. On eBay it also takes an older
  address whose phone is its own ZIP code, because only the bot saves that. An account without such an address gets one
  new address, which is then used for the orders after it. eBay's primary address is never edited.
  Before saving, nothing of the earlier customer may be left in the form, and the order page must show the customer's
  address. With names in `keep_addresses`, Amazon and eBay US also take the first address without such a name when none
  of the bot's own is in the list. Code: `vendors/typed_addresses.py`, `edit_typed_address` in the two US shops.
- **Tracking** (`run_tracking.py`, `core/tracking.py`): the laptop also reads the tracking number, carrier and arrival day of the
  orders it bought, in the same browser and account, so nobody signs in anywhere else. Get tracking on the Orders page
  starts it, and the app does so by itself twice a day per order. At most 10 orders per job, and an order that waits to be
  bought always goes first. It opens the order's own page on Amazon, or finds the order in eBay's Purchases (searched
  there when it is not one of the newest), and opens each Track package page; nothing is bought or changed. The arrival day
  is sent in the shop's own words ("Arriving Monday", "Arrives by Mon, Jan 4 8:00pm"), also for an order that has not
  shipped, and the app works out the date; eBay's order details are opened only when no other page shows it. A sign-in or
  captcha gets 3 minutes, then that job stops and the orders are tried again later. Readers: `vendors/tracking_amazon.py`,
  `vendors/tracking_ebay.py`. The AU Tracking Bot is its own repo and does not use them. The first real eBay try
  (2026-12-31) could not read, probably because the bot did not wait for eBay to draw the page; the new way is not yet
  confirmed on the real page.
- **A purchase account in a normal Chrome or Edge profile** (`core/normal_browser.py`): the bot opens its own tab in that
  profile through the [Playwright Extension](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp)
  (`extension://msedge/Profile 2`, needs Playwright 1.66.1, which setup installs only for this) and closes it after the
  order. When the browser was closed before, the bot opens it and closes it again when no order waits any more, also after
  Stop (`close_opened`, the windows are noted in `work/opened-browser.json`); a browser that a person had open stays open.
  The shops must keep the sign-in when the browser is closed: tick "Keep me signed in" / "Stay signed in", or set the
  browser to "Continue where you left off" at its start. It copies no cookies and leaves the other tabs alone. The browser shows a bar that it is being controlled; Cancel
  there stops the order. The key gives access to everything that is signed in in that profile, so use a profile that is
  only for buying. It is only in `agent.json` on the laptop (`browser_keys`; the choice is in `account_browsers`, by the
  account's name in the app). "Rotate token" on the extension's page makes it invalid. When the profile, the extension
  or the key is gone, nothing is bought and the order says so: run **US order bot settings** again.
- When an account of this laptop is also the one of another buying laptop, a store in a browser profile gets an account of
  its own. For the bot's own Chrome, setup asks first whether it is the same login.
- **Two groups of stores on one laptop**, for example one in Chrome and the other in Edge: one laptop in the app with the
  stores of both (Change stores), not two. Setup asks for each store which browser and profile it buys in. The
  orders are bought one after the other, all on the one IP of that laptop.
- Two laptops never share a store. The setup file of another buying laptop is noticed: setup asks before it changes which
  laptop this one is. Setup asks to close a `run_agent.bat` window, and never closes it itself.
- Code: `setup/buyer.ps1` (windows), `setup/common.ps1` (shared with the fetch laptop's `setup.ps1`), `buyer_setup.py`.

## Auto Purchasing (web app Orders page)

The laptop agent (`run_agent.bat`) now also takes two jobs from the Orders page of the web app:

* **Fetch** (`fetch_orders`): opens the Kogan or BigW seller portal in its own signed-in Chrome profile,
  downloads the open-orders file and uploads it. The web app imports it and checks every order.
* **Process** (`purchase`): buys one order the user clicked Process on. The web app sends a one-order orders file
  and a mapping whose fifth column, **Max Price**, is the vendor price it checked. The bot reads the price on the
  product page and does not buy when it is above Max Price (`price_changed`) or cannot be read (`failed`).
  `vendors/*.py` `price_selectors` are best-effort like the other selectors; check them in a supervised dry-run.

Seller portal setup (once per laptop):

```
copy portals.example.json portals.json      # local only, git-ignored
```

For each marketplace set `orders_url` (the page with the open orders). `chrome_profile` is already `Kogan Seller` /
`BigW Seller`. Leave `download_click` blank to let the bot click the first Export / Download button, or set it when
the page has several. Add `steps` only when a click is needed before the download. Sign in once with
`python open_profile.py "Kogan Seller"`. To see the page address and button names, run
`python inspect_portal.py kogan` (or `bigw`), go to the orders page, and press Enter. The agent never types a password: when the portal shows a
login page the Fetch stops with "Sign-in needed". Steps: `{"click": sel}`, `{"goto": url}`, `{"wait_for": sel}`,
`{"wait_ms": n}`, `{"fill": sel, "value": text}`.

The agent asks the server only for the job kinds it supports (`run,fetch_orders,purchase`). An older agent keeps
getting file runs only, so it never buys an order without the Max Price check.
