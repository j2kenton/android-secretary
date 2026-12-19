# To do on the phone

Things the cloud session couldn't do or check, because they need the phone itself.
Tick them off, or delete this file once they're done.

## After pulling this branch

- [x] Restart the daemon so the new code runs. (2026-12-15)
- [x] Run `python -m unittest discover -s tests` on the phone (it passed in the cloud). (2026-12-15: OK)

## Taps should open the source

- [ ] Tap a 💼 Jobs page and a 🟢 job card: LinkedIn should open on the job search for that
      company and role. Tap an email's 🗂 line: Gmail should open on that email.
- [x] If a tap does nothing at all, give Termux "Display over other apps" (2026-12-15: already allowed)
      (Settings → Apps → Termux → Display over other apps). Android blocks an app in the
      background from opening another app without it.
- [x] (2026-12-15: mail.google.com is verified for Gmail) If a mail.google.com link opens in the browser instead of Gmail: Settings → Apps →
      Gmail → Open by default → turn on "Open supported links".
- [x] (2026-12-15: taps are logged; the cards with nothing to open were the 🏫 school summary, the 🔋
      AI allowance card and one 💬 chat card once, posted without its chat button) `var/taps.log` shows every tap; `var/automations.log` shows "card without a place to
      open" for a card that still has no place to open.

## Emails marked read after their card

- [ ] Check that an email on a 🗂 card gets marked read and Gmail's own notification goes.
- [ ] Marking read goes through the assistant's Gmail connector. If it fails in the log, check
      which assistant `[assistant]` in private.toml uses for Gmail.
- [ ] To keep them unread: `read_after_card = false` under `[secretary]`, and under
      `[gmail_review]`.

## Heads-up an hour before

- [ ] Watch the next in-person event: the first card should come at least an hour before it.
      An event with no clear place should get a ⏰ card an hour before.

## Blind on the summary only

- [x] (2026-12-15) Add "Blind" to `summary_max` under `[secretary]` in private.toml (as in private.example.toml).
      Its posts then get a line on 🗂 at most, never a card of their own.

## The way home and late buses

- [x] (2026-12-15: not needed: routes start at `home_stop`, and Maps' own saved Home is what the owner
      uses) Add your street address as `home_address` under `[travel]` in private.toml. 🗺 Routes home
      then opens directions there, and the way home is worked out to your door. Without it, Maps
      gets "Home": check that it opens your saved Home in Google Maps.
- [x] (2026-12-15: set) Check `google_key` is set under `[travel]`. Without it the 🏠 card can't show the bus home,
      and now says so. If it's set and the card still has no bus, look in `var/automations.log`
      for "no Google route home".
- [ ] Try "⏰ 30 min" on a 🏠 card: it should come back half an hour later with the bus then.
- [ ] The ⚠️ late-bus warning needs the live feed for your stop; watch for it on the next trip.

## Filled-in replies to requests for details

- [ ] Add your details to private.toml under `[details.people.me]` (see private.example.toml),
      and a second person, if useful, as `[details.people.<name>]` with its own `label`.
      These stay on the phone only. Never put them in a tracked file.

## Family Link screen-time requests (research, nothing built)

- [ ] When a child next asks for more time, run `termux-notification-list` (or
      `adb shell dumpsys notification --noredact`) and look at the Family Link notification:
      its package, its text and whether it has an action button ("Approve", "Add time").
- [ ] If you want a card for these, say so: a rule can catch the Family Link notification,
      or an SMS or WhatsApp from the child that asks for time, and post a card that opens Family
      Link straight away.
- [ ] Auto-approving within set hours only makes sense if that notification has its own
      approve button. Then Tasker + AutoNotification could press it, like Mark as read does.
      Without one, it would mean AutoInput tapping through the Family Link app, which breaks
      when the app changes and may ask for your PIN.

## ℹ️ Info docs instead of ▶ Start (2026-12-16)

- [ ] Check that Claude Code on the phone has the Google Drive connector (in Ubuntu: `claude`, then `/mcp`,
      and look for claude.ai Google Drive). Without it, ℹ️ Info falls back to a Gmail draft with no recipients.
- [ ] Tap ℹ️ Info on the next ✨ follow-up: the card should say "Preparing an info doc", then show
      📄 Info doc. A doc called "ℹ️ <the task>" should be in your Drive.
- [ ] Add the apps you pay with under `[pay]` in private.toml (bank, bit, paybox: each app's package, from
      `adb shell pm list packages | grep -i <name>`). A payment reminder then has a button for that app.
- [ ] Next time a family event is offered, check the card says "to Family" and the event lands there.
      It needs `family` set under `[calendar_copy]`; without it, it goes on Personal.

## Ideas for later (not to build yet)

- A screen of its own, like Claude Duet: past cards, and a fuller view of any card (what came in, what was
  found, the draft reply, what's left). Its shape isn't clear yet; using the cards and info docs will show
  what it needs.
- Calendar events written without asking at all, with the card saying so afterwards. For now a tap on
  ✓ Add it is still asked first.

## Watchdog: start the secretary again if it stops (2026-12-16)

- [x] Scheduled 2026-12-19 (from Ubuntu works too; Android's own job list shows job 4747).
  - In Termux (not Ubuntu): `cd ~/android-secretary && git pull && bin/watchdog install`.
      It should say "watchdog scheduled: every 15 minutes, also after a reboot".
- [x] `bin/watchdog status` should say "scheduled" (it now asks Android's own list over adb). `bin/automations doctor` shows it too.
- [ ] To try it: `tmux kill-session -t automations` (not `bin/automations stop`, which the watchdog
      respects), then wait up to 15 minutes. A 🔁 Secretary started again card should appear, and
      `bin/watchdog status` lists the restart.
- [ ] If it never runs: check Android's battery settings let Termux:API run in the background
      (Unrestricted). With the phone idle for a long time, Android may run the check a little late.

