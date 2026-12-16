# Changelog

## 0.10.0

- **Run the check-in on another computer**: the new `pc_worker/` runs the same check-in
  and coin tasks in a Chromium on any Windows, macOS or Linux computer, started over MQTT
  (Home Assistant can wake it with Wake on LAN first and turn it off afterwards). The add-on keeps the login, the
  panel and the sensor. See `pc_worker/README.md`.
- On the extension port (8100), for the worker and with the same token:
  `GET /api/worker/login` hands out the login's cookies and `POST /api/worker/state`
  takes the worker's status, which the panel and the sensor then show.
- `sensor.aliexpress_coins` has a new `ran_on` attribute: `Home Assistant` or the computer's name.

## 0.9.0

- **Coupons are gone**: the panel's Coupons card, `POST /api/coupons`, the
  `{"coupons": ..., "url": ...}` stdin input, `/last_coupons.json` and the sensor's
  `coupons_*` attributes. The add-on is back to the check-in, the coin tasks and the
  login.
- Progress you can see: a sweeping bar under the status while a check-in runs (with
  how long ago it started) and one on the coin tasks while they run. A sent form's
  button shows a spinner until the page answers.
- Errors as one clear box: an icon, a headline, the first part of the reason, the
  rest under **Details**, and the button that helps (**Retry extra tasks**, **See
  screenshot**).
- Login needed: the status card says what to do, and **Open browser to log in** and
  **Import login** come before **Check in now**.
- Tidier: the check-in's technical detail ("Clicked 'Coletar'") shows only when
  something went wrong; the login import card stays folded while the login is valid
  for more than 14 days; shorter notes; a "1 of 2 done today" line on the tasks.

## 0.8.2

- Panel: a long error no longer pushes the coupons card off the screen; links in
  errors are cut to their host and path.
- Coupons: the form comes first and a failed run shows as a red box. In the last
  run's results, accepted and below-minimum codes stay in view and the rest fold
  under one line ("9 codes · 9 not tried").
- Coin tasks: a list that did not load shows one warning instead of two notes.
- The login import card moves under the tasks, so the two columns are about as tall.

## 0.8.1

- New panel look, in Home Assistant's style: the status, its numbers and the main
  buttons in one card at the top, then the coin tasks beside the coupons and login
  import on a wide screen, stacked on a phone. Task states show as coloured dots.
- The login import card is always open; pasting cookies by hand is folded under it.
- The Chrome extension matches: blue bar, status card with icons, and a shorter
  **Send login** button.

## 0.8.0

- New login import, replacing 0.7.0's. A Chrome extension (in the repository's
  `extension/` folder) sends the AliExpress login from Chrome on a computer straight
  to the add-on, or copies it for pasting in the panel's **Import login from a
  computer** card. The card also takes JSON from cookie editors and Netscape
  `cookies.txt` files, but no longer a DevTools Cookie header.
- Direct sending uses a new port, `8100/tcp`, off by default. It only serves the
  login import and needs a token; the panel shows address and token as one setup code
  to paste in the extension, and **Make a new token** replaces it. The extension opens a
  step-by-step tutorial when installed.
- The `{"cookies": ...}` stdin input and the `browser_extension` folder are gone; use the
  new `extension` folder.

## 0.7.0

- Log in with your own browser: paste its AliExpress cookies (Cookie-Editor JSON, a
  DevTools Cookie header or a cookies.txt file) under **Log in with your own browser**
  in the panel. The add-on loads them into its Chromium and checks in right away to
  confirm. The noVNC login still works as before.
- Automatic login sync: a Chrome extension (`browser_extension` in the repository)
  sends your AliExpress login to the add-on whenever it changes, through
  `hassio.addon_stdin` with `{"cookies": ...}`. A login already imported is skipped.

## 0.6.6

- Fix the "Unclosed connection" warnings: each sensor update now releases its
  connection to Home Assistant.
- Fix a login panel that opened blank when stopped and reopened quickly: the old VNC
  server now gives up its port before the new one starts.
- Much quieter log: Chromium no longer reports every missing D-Bus/GPU feature, push
  messaging and update checks are off (they only failed and cost the Pi resources),
  and Xvfb's keyboard-symbol warnings are dropped. A failed Xvfb start is still reported.

## 0.6.5

- Check-in: wait until the coins page has settled before tapping "Collect". On a Pi
  that is short on memory the page could stop answering for 30 s and more while it
  built itself, so reading it or tapping timed out. Slow reads are now retried for up
  to 4 minutes.

## 0.6.4

- Check-in: when tapping "Collect" times out (the page is still busy loading ads), click
  the button from JavaScript instead.

## 0.6.3

- Check-in: don't wait for the coins page to finish loading (it keeps loading ads and
  timed out after 90 s); wait for its check-in button or "done" text instead, and retry
  the page once if even its DOM is slow.

## 0.6.2

- Coupons, matched to the real order page: run as a desktop browser (the mobile product
  page hides "Buy now" behind an app banner), open the order page straight from the
  product id, reopen the "Promo codes · Enter" box before each code, and confirm the
  "you'll lose R$X from your discount" prompt that a smaller valid code brings up.
- A code counts as accepted when AliExpress says so or the order's "Saved" amount
  changes; refused codes show AliExpress's message.

## 0.6.1

- Coupons: don't wait for product and order pages to finish loading (they keep loading
  ads for minutes and timed out); wait for their buttons instead.
- Coupons: read each code's answer from the messages that appear after tapping Apply, so a
  message repeated from the previous code is no longer missed.
- Coupons: a failed run now says which step it reached. `GET /last_coupons.json` returns
  the last run's page text and AliExpress API answers.

## 0.6.0

- New **Coupons** card in the panel: paste a product link and a list of coupon codes, and the
  add-on adds the product to the cart, opens its order page and tries each code there, so
  accepted codes are saved on the account. Each code shows whether AliExpress accepted it,
  said the order is below its minimum, or refused it, with AliExpress's own message.
- No order is ever placed: place-order and pay buttons are never tapped, and order-creation
  requests are aborted for the whole run.
- Also available as `POST /api/coupons` and as stdin
  `{"coupons": "<codes>", "url": "<product link>"}`. Results are in the sensor's
  `coupons_*` attributes.

## 0.5.3

- Fix: the drawer with the rest of the tasks is labelled "Earn more >", not
  "Earn more coins", so it never opened and its tasks timed out.
- Tap a task's "+5" reward pill instead of its title; tapping the title opened
  some tasks without AliExpress counting them. The pill is only used when it sits
  on the title's own line, so a row without one never taps another task's pill.

## 0.5.2

- Fix: tasks failed with "Element is not visible" when the first match for a task's
  title was a hidden copy (for example inside the closed "Earn more coins" drawer).
  The add-on now taps the visible copy, opens the drawer when there is none, and as a
  last resort sends the click to the element directly.
- Error reasons no longer repeat the error name ("Error: Error: ...").

## 0.5.1

- The panel says why each task was not done: AliExpress refused it (with its message),
  it never counted it (usually app-only), the task could not be found or tapped, the
  25-minute limit ran out, or the error.
- New sensor attribute `tasks_failed`: unfinished tasks the add-on tried, with the reason.

## 0.5.0

- The panel's task card is always open and lists every coin task from the last run
  with its state (done, not done, skipped) and why a task is skipped.
- New: **Retry extra tasks** button. It runs only the coin tasks, without a new check-in.
  Also available as `POST /api/tasks` and as stdin input `tasks`.
- New: **Try anyway** button on skipped game, order and app-only tasks. The add-on taps
  the task and browses the page it opens; many of these still need the app or a
  purchase, so they may stay not done. Ad tasks never get this button.
- New: **Do tasks myself in the browser** opens the panel's browser on the coins page,
  so you can do the ad tasks (or any other) by hand.
- A failed tasks-only run is reported on the tasks, and leaves the check-in state alone.

## 0.4.0

- New, opt-in: `extra_tasks` option. After the check-in, the add-on works through the
  coins page's task list and does every task that only asks to open or browse a page.
  It reloads the list after each one, because finishing a task often reveals another.
  Tasks that involve ads, games or orders are never done.
- New sensor attributes: `tasks_status`, `extra_coins`, `tasks_done`, `tasks_skipped`,
  `new_tasks` and `tasks_checked_at`. `new_tasks` lists tasks seen for the first time,
  so you can be notified when AliExpress adds one.
- The panel shows today's extra coins and the task list.
- The check-in result is reported as soon as the check-in is done, before the tasks start.

## 0.3.1

- Fix: Chromium processes left over from each run were never cleaned up and piled
  up as zombies until the add-on restarted. The add-on now runs under Docker's init,
  which reaps them.

## 0.3.0

- New: `login_expires` attribute on `sensor.aliexpress_coins`, read from the
  login cookies. The panel shows it as **Login valid until**. The docs include an
  automation that warns 7 days before.

## 0.2.0

- Breaking: the sensor is now `sensor.aliexpress_coins`, with English states
  (`collected`, `session_expired`, `button_not_found`, `error`, `running`, `never_run`)
  and attributes (`last_success`, `checked_at`, `detail`).
- New: start a check-in with `hassio.addon_stdin` (input `collect`). You no longer
  need a `shell_command`.
- New: `locale` option. The browser uses Home Assistant's time zone.
- New: redesigned panel in English and Portuguese, with light and dark themes.
- New: amd64 support.

## 0.1.7

- Fix: on a new day, click the pulsing **Collect** button (forced click) and confirm
  the check-in with the sign API response.
- Save the screenshot and run log on failures too.

## 0.1.0

- First version: noVNC login panel, Playwright check-in, sensor pushed to Home Assistant.
