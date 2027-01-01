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

- [x] Check that an email on a 🗂 card gets marked read and Gmail's own notification goes. (2026-12-20: 166 marked read in the log over the week)
- [ ] Marking read goes through the assistant's Gmail connector. If it fails in the log, check
      which assistant `[assistant]` in private.toml uses for Gmail. (2026-12-20: works on Codex; while Codex's
      allowance is used up it goes through Claude, and the Gmail review fails then: 19 Dec 19:00 to 20 Dec 08:00)
- [ ] To keep them unread: `read_after_card = false` under `[secretary]`, and under
      `[gmail_review]`.

## Heads-up an hour before

- [ ] Watch the next in-person event: the first card should come at least an hour before it.
      An event with no clear place should get a ⏰ card an hour before.

## Blind on the summary only

- [x] (2026-12-15) Add "Blind" to `summary_max` under `[secretary]` in private.toml (as in private.example.toml).
      Its posts then get a line on 🗂 at most, never a card of their own (since 2026-12-31: except a rare top one).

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

- [x] Check that Claude Code on the phone has the Google Drive connector (in Ubuntu: `claude`, then `/mcp`,
      and look for claude.ai Google Drive). Without it, ℹ️ Info falls back to a Gmail draft with no recipients. (2026-12-20: `claude mcp list` shows it connected)
- [ ] Tap ℹ️ Info on the next ✨ follow-up: the card should say "Preparing an info doc", then show
      📄 Info doc. A doc called "ℹ️ <the task>" should be in your Drive.
- [x] Add the apps you pay with under `[pay]` in private.toml (bank, bit, paybox: each app's package, from
      `adb shell pm list packages | grep -i <name>`). A payment reminder then has a button for that app. (2026-12-20: done, two banks: bank and uk_bank)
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
- [x] If it never runs: check Android's battery settings let Termux:API run in the background
      (Unrestricted). With the phone idle for a long time, Android may run the check a little late. (2026-12-19: not needed, Android ran it at 21:13)

## Ideas from Muse, round 1 (2026-12-19)

On main once merged: a ✓ Remove it card for an event the mail says was cancelled, "⚠️ Clashes with …" on a
booking that lands on something else, a 🎥 join card ten minutes before an online session, and 📨 Needs you
(emails that need a reply, ranked) on the ☀️ morning brief.

- [x] `git pull` in Termux, then `bin/automations restart`.
- [x] Turn on 📨 Needs you: in your rules.toml, under the morning-brief rule's `proposals_notice` action, add
      `inbox = true` (packs/google.toml has it). It's one more read-only Gmail pass each morning. (on since 2026-12-20)
- [ ] Next time a cancellation email comes for something in the calendar, check the ✨ card offers
      ✓ Remove it, and that ↩ Undo puts it back.
- [ ] Before the next online session, check the 🎥 card comes ten minutes before and its tap opens the call.

## Ideas for later (Muse, not built yet)

- A watch list: "tell me when this parcel, reply or renewal changes", one card when it does.
- A dashboard: one page of everything the secretary is doing, what needs you first, refreshed each morning
  (the ℹ️ Info docs could grow into it, or the history screen idea above).
- Muting newsletters and alerts in Gmail itself (filters): changes your Gmail, so only with you. The Gmail
  cleanup filters skill does it today.
- Deliveries on the morning brief: the post-office parcels are known, but not when one is collected, so
  they'd linger there. Needs a way to say "picked up" first.
- A prep line on the 🎥 join card from the last session's notes (Wispr Flow).
- Skipped as not fitting the secretary: the podcast, the interests feed, the "what I learned about you" read,
  the 2FA nudge and Muse's own app tour.

## Ideas from Muse, round 2 (2026-12-20)

On main: 🌙 the after-Shabbat summary can list the mail that came in during Shabbat and tomorrow's sessions,
an invitation that clashes offers ✋ Leave it off, an online lesson is added with its join link and what to
bring, 🗓 a Sunday card of the week's sessions, and 🌧 rain at the leave time makes it 15 minutes earlier.

- [x] `git pull` in Termux, then `bin/automations restart`.
- [ ] In your rules.toml, under the after-quiet-summary rule's `after_quiet` action, add:
      `email = true` and `calendars = "@calendars"` (rules.example.toml shows them).
- [x] If you run the 🗓 week card from your own rules.toml rather than packs/google.toml, copy its week-ahead rule. (2026-12-20: added to rules.toml)
- [x] 🌧 needs `[location]` in private.toml (it's there if Shabbat times work). (2026-12-20: it's there)

## The dashboard (Muse, not built yet)

One page, refreshed each morning, opened from the ☀️ brief. Outline from Muse's:
- a header with when it was updated and "N things need you", with a button to go through them;
- filters: All, Needs you, In progress;
- items grouped by area (family, interview prep, projects, money), each with a one-line status, a
  "Needs you" badge and a due date;
- "Today at a glance": a few lines;
- a countdown of the next few milestone dates;
- "Coming up": the next events.
Most of it can come from what the secretary already keeps (✨ proposals, ⏳ waiting on others, 📨 needs you,
the calendar), as a page on the phone or a Google Doc. Left for a round of its own: grouping by area and
picking milestones need the assistant, and how it opens from a card needs trying on the phone.

- Watching a Marketplace listing for a price drop fits the watch list idea above, not built yet.
- Skipped: the rehearsal suggestion and setting a default assistant (both Muse's own app).

## Taps open the source, ↪ keeps the card (2026-12-22)

Once merged: tapping a card opens where it came from wherever that's known, and the pop-up that only copies
the text is left for cards with nothing to open. ↪ Forward leaves the card on screen.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] Tap a few lines on tomorrow's ☀️ morning card: a WhatsApp line should open the chat, a Gmail line the
      email (a search for it), another app's line that app, a ✉️ line the email, a 📚 line the newsletter label.
- [ ] Press ↪ on a card: WhatsApp opens with the text, and the card should still be there afterwards.
- [ ] Any card that still shows the copy pop-up: `grep "card without a place to open" var/automations.log`
      names it, so it can be given a source.

## Snoozes that fit an event (2026-12-22)

Once merged: a card about an event starting within 3 hours offers ⏰ 15 and 5 minutes before it starts,
never "Tonight" or "Tomorrow". An interview or school email about an event already in your calendar shares
one card with the calendar's own reminder for it.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] On the next session-day morning, check the email card offers ⏰ times just before the session, and that
      the calendar's reminder replaces it rather than adding a second card.

## 🔋 AI allowance card every morning (2026-12-22)

Once merged: the 🔋 card comes back every morning at 06:10 with fresh figures, even if it was swiped or
snoozed the day before, quietly (the morning summary already buzzes). Not on Shabbat.

- [ ] `git pull` in Termux.
- [ ] Copy the ai-usage-morning rule from rules.example.toml into your rules.toml (a clock rule at 06:10
      with an `ai_usage` action and `morning = true`), then `bin/automations restart`.


## 🌆 Tomorrow, the evening before (2026-12-29)

Once merged: a card at 18:00 with the next day (its shape, the weather, the calendar, sessions checked against
their email, school items). None on Friday; on Saturday night it's the first page of the 🌙 after-Shabbat summary.

- [ ] `git pull` in Termux.
- [ ] Copy the evening-summary rule from packs/google.toml into your rules.toml (a clock rule at 18:00 with an
      `evening_summary` action, `calendars = "@calendars"` and `sessions_cfg = "@sessions?"`).
- [ ] For Saturday nights: under the after-quiet-summary rule's `after_quiet` action, have
      `calendars = "@calendars"`. Without it, Saturday's card comes at 18:00 when Shabbat is out by then, and not
      at all in summer.
- [ ] `bin/automations validate`, `bin/automations restart`, then `bin/automations fire evening-summary` to see
      the card now.


## 🤖 AI headlines in the morning (2026-12-30)

Once merged: a scan of the web at 04:20 leaves a few AI headlines for the 05:00 card, each a page of its own after
the 📚 lines, with 🔮 on early signs. Not tried on the phone yet.

- [ ] `git pull` in Termux.
- [ ] Copy the ai-news-scan rule from packs/ai-news.toml into your rules.toml, and add an `[ai_news]` table to
      private.toml (private.example.toml shows it).
- [ ] `bin/automations validate`, `bin/automations restart`, then `bin/automations fire ai-news-scan`: a 🤖 card with
      today's headlines should come within a few minutes.
- [ ] `bin/automations ai-news` shows a ✓ or ✗ for each source. Any that stays ✗ can go in `skip`.


## 🏷 Calendar entries that don't say whose they are (2026-12-30)

Once merged: when an entry says only the doctor, and an email or text about that appointment says who it's for (or
where it is, when the entry has no place), a ✨ card offers to add it. It runs with the ✨ passes you have already,
so rules.toml needs no change. Not tried on the phone yet.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] `bin/automations fire proposals`, then `grep "vague" var/automations.log`: how many entries it looked up, and how
      many answers held up. No line means no entry in the coming week leaves anything out.
- [ ] On the first card, tap ✓ Add the name, check the entry in the calendar, then try ↩ Undo. Undoing a place it
      added (making it empty again) is the least certain part.


## ⏰ Snoozes that fit a time someone gives (2026-12-30)

Once merged: when a message says a time ("call me at 8", "אחרי 4", "in half an hour"), its card's first ⏰ is about
then: at it for "call me at" and "after", 15 minutes before something that starts, an hour before something due or
somewhere to be. It's read in the assistant run that already happens for the message, so rules.toml needs no change.
Not tried on the phone yet, nor with a real assistant's answers.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] Next time someone writes a time, look at the first ⏰ on the card. One that's missing or wrong is worth a
      screenshot. `grep "didn't hold up" var/automations.log` counts the times that were read and left out.
- [ ] Neighbourhood bulletin cards (email lists) keep the usual ⏰ times for now.


## ✉ Texts marked read (2026-12-31)

Once merged: a text the secretary has dealt with is marked read in Messages, not just swiped away. It uses the
Tasker "Mark read" task that WhatsApp uses, so there's nothing to add there or in rules.toml. Not tried on the
phone yet.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] After a shop's or a bank's text arrives, check it shows as read in Messages, and look in the log:
      `grep -E "marked read|mark read|button on this" var/automations.log | tail -20`
- [ ] Texts swiped away before this stay unread: clear those once in Messages itself.

## 📌 Track this (2026-12-31)

A group card has "📌 Track": for two days, news of it from any group the secretary reads comes as a card with an
alert. No change to rules.toml.

- [ ] Tap 📌 Track on a real group card: it should turn into a "🔄 Tracking: …" card with "↪ Forward", "🔄 Check" and
      "⏹ Stop".
- [ ] Tap "🔄 Check": the card should read "🔄 Checking: …", then what it found, in about a minute.
- [ ] Tap the card itself: its group opens, and the card is back in the shade without a sound.
- [ ] When news of it comes, check that it says what's new. A repeat that came as news is worth a screenshot.

## 📰 Blind: cleared and on one page (2026-12-31)

Once merged: Blind's own notifications are swiped away as soon as they're saved, its posts share one page on 🗂, and
only a rare top post gets a 📰 card, one a day at most. It uses the Tasker DISMISS task that's there already, and Blind
in `summary_max` and in `[secretary.judge]`, so there's nothing to add. Not tried on the phone yet.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] Swipe away the Blind notifications that are in the shade already: only new ones are cleared.
- [ ] When Blind next posts, its notification should go within a few seconds. If it stays, Tasker's swipe isn't
      reaching it: a screenshot helps.
- [ ] Too many cards, or a miss: say so. `tail var/secretary/judged.jsonl` shows what was decided for each post.

## 🔄 In progress looks the same everywhere (2027-01-01)

Once merged: anything under way reads "🔄 Building: …", "🔄 Adding: …", "🔄 Tracking: …", with two circling arrows as
the notification's icon, until the card says how it went. No change to rules.toml. Not tried on the phone yet.

- [ ] `git pull` in Termux, then `bin/automations restart`.
- [ ] Look at the icon while something is under way: Samsung may show the app's own icon on the card and the arrows
      only in the status bar. The 🔄 in the title is there either way.
- [ ] Cards tracked before the update change at their next check, or after "🔄 Check".

## 📝 The day's card: all of it on a tap, Copy and Plan (2027-01-01)

Once merged: a tap on "☀️ Good morning" or "🌆 Tomorrow" opens all of it in a pop-up, 📋 Copy copies all of it, and
📝 Plan puts the background and a plan for the day in a Google Doc. Every pop-up now ends with Copy and Dismiss
instead of Yes and No. No change to rules.toml. Not tried on the phone yet, nor with a real assistant's plan.

- [ ] `git pull` in Termux, then `bin/automations restart`. A card already in the shade stays as it was; for a new one
      now, not in a quiet time: `bin/automations fire morning-brief`.
- [ ] Tap the card: a sheet slides up with the text, then "📋 Copy" and "✖️ Dismiss". Look at how it reads: its letters
      are bigger than the old dialog's, and for a long text the two choices are at the end, after scrolling.
- [ ] Close it: the card should be back in the shade without a sound.
- [ ] Tap 📝 Plan: "🔄 Planning", then "📄 Plan ready" with 📄 Open plan. It reads every email behind the card, so it
      can take several minutes.
- [ ] In the doc, tap a link to an email. Gmail on this phone has crashed or opened the inbox on links to one email,
      so each email's sender, subject and date are written next to it, to search for.
