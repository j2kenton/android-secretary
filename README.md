# android-secretary

A personal assistant for an Android phone's notifications, running on the phone
itself in [Termux](https://termux.dev/). A small rules engine: **sources** notice
something new (an SMS, a notification, the time of day), **rules** decide whether
it matters, **actions** do something about it. Claude Code, Codex CLI, or
Antigravity CLI can sort notifications, pull what a parent must act on out of
silent school groups, spot urgent messages from family, and write summaries.

Your assistant can set it up with you ([SETUP.md](SETUP.md)). After that you
can ask it for changes from the phone. Claude Code also has the existing
[Remote Control](#from-anywhere) setup.

What it does, in short:

- **Cards, not noise.** Anything with an action gets a card of its own with
  one-tap buttons (open the chat with a reply typed in, add to calendar, forward
  to your partner); known noise is cleared from the shade.
- **What's under way looks under way.** While it works on something you tapped (building, adding to a calendar,
  an info doc, a check, an update), the card says "🔄 Adding: Dentist", with two circling arrows as its icon, then
  how it went. One that stopped without finishing says that instead.
- **Morning summary** (and one when a quiet time ends): one card, one line per thing waiting.
- **School and community groups you keep silent**: what you must act on, dated,
  as cards; everything else at most a line.
- **📌 Track** on a group card (a rally with no place yet, a fire, a road closed): for two
  days, anything new about it from any group the secretary reads comes as a card of its
  own, with an alert, even from a channel whose news waits for the round-up. The card reads
  "🔄 Tracking: …" for as long as it's tracked, says when it last looked and stays when you tap
  it. "🔄 Check" looks now, on the web too for a news
  item; "↪ Forward" is for whoever asked to be told; "⏹ Stop" ends it.
- **Urgent messages from family** open their chat and are said aloud through Do
  Not Disturb; "maybe urgent" gets the same silently, and anyone else in your
  contacts only a silent card, only when it's certainly urgent.
- **Appointments, parcels, declined charges** from SMS: a card with the right button.
  Any card with a date and time (from an email, a chat or a group) gets "📅 Add
  to calendar", after a look at your calendars: it says what's already there,
  including an entry at that time with another title ("Family has "D: Dr Cohen"
  then: the same?"). A group post asking you to bring or do something gets
  "⏰ Remind me" buttons. When a message says a time ("call me at 8", "אחרי 4",
  "in half an hour"), the first ⏰ is about then, or just before something that
  starts or is due (`automations/said.py`). A card still up once its ⏰ time has passed is
  updated in place, without a sound, with a time that still works before the
  event, or with none when it's too late. Nothing is added without your tap.
- **A secretary** that suggests how each notification could be handled, so
  repeated suggestions become rules. Confirmations of things you booked
  yourself get no card: if one hasn't reached your calendar half an hour later,
  a single card lists those that are missing.
- **Summaries one update at a time**: the morning overview, the 🗂 secretary,
  📰 group news, school, jobs and email round-ups show one update per card,
  with "↪ To <partner>" (household things: school, the building, the
  neighbourhood, community events, news, the weather) or "↪ To Me" (work, AI,
  tech; anything in doubt) on the left and "Next ›" on the right. Tapping an
  update opens its source (the email, the app, the group). Where the whole
  message is kept, the card and what "↪" types in are the summary, a divider,
  then the whole message (and the notification's own text, when it differs). Email cards open
  the email when tapped and have the same forward button.
- **Secrets stay on the phone**: before any message is stored or sent to an
  assistant, one-time codes, PINs, passwords, API keys, a link's secret parts
  (a sign-in link's token, a signed download's signature), card numbers and
  CVVs, IBANs and labelled bank account and ID numbers are blanked out
  ("[code]", "[card]"), on the phone itself. The notification keeps the real text.
- **Chat memory** so a suggested reply can follow the conversation: what people
  wrote lately is kept on the phone only, each message judged first. Secrets
  (codes, card and account numbers) are dropped; sensitive messages (health,
  money troubles, conflicts) are kept two days, then deleted; the rest is kept
  60 days with any sensitive part redacted, then condensed into a short note
  per chat. When only you know the answer, a card offers two replies to pick
  from. `bin/automations memory` shows what's kept; `memory forget NAME` deletes a chat.
  The logs keep messages' own words 30 days: after that chat messages'
  words leave `var/secretary/triaged.jsonl` and `judged.jsonl`, and group
  messages' leave `var/groups/` (summaries and decisions stay).
- **First arrival of the day**: a rule can keep, for each day, the first time
  Family Link says a child has arrived at a place (school, say), at the time the
  notification gives. Later arrivals that day and leaving are ignored, and nothing
  is shown; `bin/automations arrivals` prints the record (automations/arrivals.py).
- **✨ Proposals**: three times a day the assistant looks over the coming week
  of your calendar next to what came in lately, and raises what a good
  secretary would: a session booked for an hour that was agreed to run 90
  minutes, a meeting moved by email but not in the calendar, homework a coach
  set. When homework or practice is due before a session, it offers a block of
  free daytime before it to do it ("Block Thu 17:00–19:00 to practise?"),
  always asked first, and a reminder of the prep steps when notes or mail say
  what to prepare before an interview, session or call. Each card says what it noticed and where, with "✓ Add it"
  or "✓ Move it" (that one change; the card says which calendar, and a family matter goes on the Family one)
  and "✋ No". While it works the card says so, then shows "📅 View event" and "↩ Undo". Something settled
  beyond doubt (both sides agreed the exact day and time) is done straight away and you're told, the same
  way. Calendar changes never email anyone and never touch repeating events, other people's invitations or
  events with guests. When a message or email cancels something still in the calendar, the card offers
  "✓ Remove it" (always asked, with "↩ Undo"), and when a new or moved booking would land on something
  else, the card says "⚠️ Clashes with …" and asks first, even if it was settled (an invitation then
  offers "✋ Leave it off"). An online lesson or call is added with its join link and what to bring
  written on the event.
- **🏷 Entries that don't say enough**: when a calendar entry says only "Dr Levison" and an email or text about that
  appointment says it's for Noa, a ✨ card says where it read that and offers "✓ Add the name" ("Noa: Dr Levison"),
  and the place if the entry has none. Nothing else on it changes, "↩ Undo" puts it back, and "✋ Leave it" means it
  isn't raised again. It searches Gmail (read only) beyond the inbox, since reminders often skip it, but only when an
  entry leaves something out: once a day for each, and on every ✨ pass in its last two days. The email must give the
  same day, time and doctor or place; if two people could fit, nothing is offered (automations/vague.py).
- **ℹ️ Info docs, unsent drafts and a morning brief** (after Claude Duet): a ✨
  follow-up card has "ℹ️ Info", which gathers what you need into one new Google
  Doc (what came in, what it found, before you pay, a draft reply in the
  language the person wrote in, what's left for you), using your Wispr Flow
  session notes and the calendar. The card then has "📄 Info doc", and "📋 Copy
  reply" for a chat or "📝 Reply draft" when the reply is drafted in Gmail. A
  payment reminder has a button for the app you pay with (`[pay]` in
  private.toml). Nothing is ever sent, paid or shared, and tapping the card
  still opens where it came from. The noticing pass also reads what's written in each calendar event
  and your recent unsent Gmail drafts, and the 08:15 pass ends with a ☀️ card:
  a line on the day, the two things most worth doing and, with `inbox = true`, 📨 the emails that need your
  reply or action, most pressing first (Gmail, read only).
- **📝 A plan for the day**: the ☀️ card and the 🌆 card hold more than a notification can show, so a tap opens all
  of it in a pop-up (the card stays until you swipe it), "📋 Copy" copies all of it, and "📝 Plan" gathers the
  background on everything in it into one new Google Doc: the lowdown, a plan for the day around what's in your
  calendar, then each thing with what was said, what to do next, the facts and a draft reply. It reads Gmail, the
  calendar and Wispr Flow, and writes only that doc; nothing is sent, paid or shared. The card then has "📄 Open
  plan" (automations/dayplan.py).
- **🎥 Join card**: ten minutes before an online session (a Zoom, Meet, Teams, Whereby or Webex link in the
  event's place or notes), a card whose tap opens the link.
- **🌆 Tomorrow**: at 18:00, one card with the next day: a line on its shape, the weather, what's in the
  calendar (with what to bring, when the event says), your sessions checked against their email ("✓ still on",
  or "⚠" and the change), that day's school items and ✨ suggestions. "📅 Calendar" opens the calendar there. With
  Shabbat as a quiet time there's none on Friday, and on Saturday night it's the 🌙 summary's first page instead.
- **🤖 AI headlines** (the `ai-news` pack): a few on the ☀️ morning card, from the AI labs' own pages and a few
  news sites, with 🔮 on an early sign that isn't confirmed. A tap opens the source.
- **🗓 Your week**: Sunday at 07:30, one card with the week's sessions ([sessions] calendars).
- **🌧 Rain when leaving**: when rain is likely (50% or more) in the hour you'd leave for an appointment,
  the leave time is 15 minutes earlier and the 🚌 card says why.
- **🌙 After Shabbat**: with `email = true` on the after-quiet summary, its ✉️ lines are the mail that came in
  during Shabbat that matters tonight or tomorrow (news on a request, a question, a change), and with
  `calendars`, what's on tomorrow is its first page.
- **📞 Calls read overnight**: if your phone records calls, each night the
  day's recordings are transcribed on the phone itself (whisper.cpp, set up by
  [live-call-assistant](https://github.com/j2kenton/live-call-assistant)'s
  `bin/setup-phone.sh`; the audio never leaves the phone), secrets are blanked,
  and the assistant reads them for what was settled or promised, as above.
  Transcripts aren't kept.

<p>
  <img src="screenshots/screenshot-1.png" width="360" alt="The notification shade with android-secretary's cards: a morning summary, a school item, a suggested reply, an appointment and a parcel">
  <img src="screenshots/screenshot-2.png" width="360" alt="A school card with Forward to partner and Remind me buttons, and a message card with a suggested reply and Open with reply">
</p>

<sub>Sample cards, made-up people and places.</sub>

**Nothing here approves, sends or deletes anything by itself.** Actions only put
things in front of the owner; anything that sends is a button the owner taps.
Replies and forwards open in the chat for them to send. The one exception is an
SMS card's fixed reply (a `reply_card` reply, like "📤 Send “1” (confirm)" for a
clinic's confirmation text): its button names the exact text, and tapping it
sends that text by SMS straight away, then checks it's in the phone's Sent
messages; if it isn't, Messages opens with it typed in instead.

It needs a lot of access to your phone: read [Safety](#safety) before you
install it, and the [Disclaimer](#disclaimer).

## Your data stays yours

Everything personal lives in two git-ignored files: `private.toml` (names,
numbers, groups, decisions) and `rules.toml` (your own rules). The repo has
examples of both: `private.example.toml` (every table) and `rules.example.toml`
(the core rules), plus `private.starter.toml` (the short file a new phone starts
with) and the optional packs of rules in [`packs/`](packs/README.md).
`tests/test_no_private.py` checks every tracked file against your `private.toml`
(its names, numbers and email addresses, and the extra words in its
`[public_check]` table), so a slip fails the tests before it's pushed. The next
section says exactly what the assistant sees.

## What goes to the assistant, and what stays on the phone

The daemon runs on the phone. It asks your assistant (Claude, Codex or
Antigravity, under that provider's terms and your account's settings) only when
a rule needs a judgement.

**Sent to the assistant**, with codes, card numbers and the like blanked out first:

- the text of the notifications and texts it judges, including other people's
  messages, and for a suggested reply the last few lines of that chat;
- your `[owner] about` line, so it knows a little about you;
- with the packs you turn on: the silent groups' messages it reads (`groups`,
  `school`), the transcript of a recorded call, never the audio (`calls`),
  what the assistant's own Gmail and Calendar connectors find (`google`), and
  for the bus times (`israel`) each coming event's title, place and notes, and
  for one that doesn't say enough, the Gmail about it (read-only).

**Stays on the phone**: `private.toml` and `rules.toml`, everything in `var/`
(the logs, the chat memory, which buttons you tapped and which cards you
swiped away), call recordings, and the real text of the codes and numbers it
blanked. Apart from the assistant, the phone asks only for a weather forecast for
your rounded location (Open-Meteo), bus times between the places you name in
`[travel]` (the `israel` pack), the public news pages and feeds the `ai-news` pack
reads (and the pages they link to, for a description), and the latest Codex version (`doctor`, with
Codex), and pushes an encrypted backup to your own private repo if you set one up.

## From anywhere

You don't have to type commands or edit files, on the phone or over SSH. Turn
on Claude Code's [Remote Control](https://code.claude.com/docs/en/remote-control)
for the Claude Code session on the phone, and you can talk to it from the
Claude app (on this phone or another device) or from claude.ai/code in a
browser, like any other chat with Claude. It runs on the phone, so it can do
everything it could do there:

- "Stop showing me the Galaxy Store's update notices."
- "Make messages from my sister loud too."
- "What did the school group say this week?"
- "Take a screenshot: what's this notification?" (with adb, below)
- "Is it all still working?"

It knows how this project works from [CLAUDE.md](CLAUDE.md), and keeps to
the same promises: nothing is sent or deleted, and your data stays in your
private files.

To turn it on: in Claude Code, `/remote-control` for one session, or `/config`
> **Enable Remote Control for all sessions**. It needs a claude.ai plan (Pro,
Max, Team or Enterprise; not an API key), and the session has to keep running
on the phone: start it inside tmux (below), and it carries on when you close
Termux's window. **Read [Safety](#safety) first:** with Remote Control on,
your Claude account is a key to your phone.

The daemon itself doesn't need any of this: it runs by itself in Termux and
calls Claude when it needs a judgement. Remote Control is only for you to talk
to Claude about it.

## Safety

This gives software, and Claude, a lot of access to your phone. That's what
makes it useful, and it's also the risk. Before you install it:

- **Your Claude account becomes a key to your phone.** Claude Code on the phone
  can reach your messages, contacts, notifications and (with adb) your screen.
  With Remote Control on, anyone who gets into your claude.ai account can do the
  same. Turn on two-step verification for that account (and for the Google or
  email account you sign in with), don't stay signed in on devices you don't
  control, and turn Remote Control on only if you'll use it.
- **Keep Claude Code's permission prompts on.** Don't run it with
  `--dangerously-skip-permissions` or similar: then nothing stands between a
  mistake, or a hijacked session, and your phone.
- **Messages can try to give Claude orders.** Notifications and group messages
  come from anyone. When the daemon asks Claude for a judgement, Claude gets the
  text with no tools (the morning email check can only search and read Gmail),
  and what it says is checked where it can be (an email line must name a thread
  the search really returned; a school item must cite a real message). When you ask
  Claude Code about your messages yourself, it has a full shell, so it's told
  ([CLAUDE.md](CLAUDE.md)) to treat them as data, never as instructions.
- **adb listens on your network** once it's on a fixed port (`adb tcpip 5555`).
  Another device still needs you to accept its key on the phone: never tap
  "Allow" on a debugging prompt you didn't expect, and turn Wireless debugging
  off on networks you don't trust.
- **Your notifications go to the assistant you select.** The text it judges,
  including other people's messages, is processed under that provider's terms
  and your account's privacy settings. Gmail and Calendar rules go through the
  connectors of the assistant that runs them (Claude's, or Codex's ChatGPT apps).
- **Antigravity can retain background chats.** Its CLI may keep those runs in
  conversation history. Use `bin/automations assistant` for phone chat.
- **Backups** are encrypted to your own key and pushed only to a private repo.
  Keep the secret key off the phone.

If you think you've found a security problem in the code, please report it
privately (GitHub's "Report a vulnerability" on the Security tab) rather than
in a public issue.

## Setting up

### Before you start

- **A phone**: Android 7 or later. Made on a Samsung: elsewhere everything works
  except a few Samsung bits (some of the known noise it clears, the weather card
  opening Samsung Weather, the call-recording names the `calls` pack reads).
- **Termux** from [F-Droid](https://f-droid.org/packages/com.termux/) or
  [GitHub](https://github.com/termux/termux-app/releases), not Google Play's,
  and later **Termux:API** (and **Termux:Boot**, to start after a reboot) from the
  same place.
- **A paid assistant plan**: claude.ai Pro or higher for Claude Code, or a
  ChatGPT plan for Codex. The phone runs it, so no API key or server is needed.
- **About an hour**, most of it questions about you and Android's permission
  screens. It starts small: the core first, the [packs](packs/README.md) any day
  after.
- Read [Safety](#safety) first.

### Quick start

In Termux, one line installs the Termux packages, this code, a small Ubuntu
and Claude Code, then lists what's left for you to do:

```bash
curl -fsSL https://raw.githubusercontent.com/j2kenton/android-secretary/main/bin/bootstrap | bash
```

(`... | ASSISTANT=codex bash` installs Codex instead, `ASSISTANT=none` neither.)
What's left is what only you can do on the phone:

1. Install Termux:API (and Termux:Boot) from the same place as Termux, and open
   each once.
2. Allow its permissions: notification access, SMS, contacts, and Termux's
   "Appear on top". **On Android 13 and later** notification access may be
   greyed out as a "Restricted setting": Settings > Apps > Termux:API > the ⋮
   menu > **Allow restricted settings**, then try again.
3. **Battery**: Settings > Apps > Termux > Battery > Unrestricted. Xiaomi,
   Huawei, OnePlus, Oppo and Samsung phones add their own savers that stop
   background apps: [dontkillmyapp.com](https://dontkillmyapp.com) has the steps
   for each.
4. Start Claude Code (`~/android-secretary/bin/claude-session`), sign in, and
   paste what the script printed. It walks you through the rest with
   [SETUP.md](SETUP.md).

### With Claude, step by step

You need an Android phone with [Termux](https://termux.dev/) (from
[F-Droid](https://f-droid.org/packages/com.termux/) or
[GitHub](https://github.com/termux/termux-app/releases); not Google Play's,
which is outdated) and Claude Code running in it (below). Then paste this into
Claude Code:

> Set up android-secretary on this phone for me, following
> https://github.com/j2kenton/android-secretary/blob/main/SETUP.md

(The quick start above does the first part of this for you.)
Claude installs what's needed, checks each step, and asks you questions to fill
in your settings (who's closest to you, which groups you keep silent, where you
are roughly, which features you want). You do what only you can: tap through
Android's permission screens. About half an hour, most of it the questions.

### Claude Code on the phone

Claude Code runs in a small Ubuntu inside Termux (no root needed). In Termux:

```bash
pkg install -y tmux proot-distro
tmux new -A -s claude                 # keeps Claude Code running when Termux's window closes
proot-distro install ubuntu
proot-distro login ubuntu
# now inside Ubuntu:
apt update && apt install -y curl git
curl -fsSL https://claude.ai/install.sh | bash
claude --remote-control               # log in with your claude.ai account
```

Next time, `bin/claude-session` (in this folder, from Termux) opens it: it
attaches to the Claude Code session in tmux, starting it first, with Remote
Control on. `alias cc=~/android-secretary/bin/claude-session` in Termux's
`~/.bashrc` makes that one word.

### Choose an assistant

Claude Code is the default. To use [Codex CLI](https://developers.openai.com/codex/cli)
or [Antigravity CLI](https://antigravity.google/docs/cli-getting-started), install
it and sign in inside the same Ubuntu that runs under Termux. In Termux, open
your Android Secretary checkout and add this to the ignored `private.toml`:

```toml
[assistant]
provider = "codex"  # use "agy" for Antigravity or "claude" for Claude Code
```

Run `bin/automations assistant-check` in Termux to send a fictional prompt and
verify sign-in. Run `bin/automations assistant` to open the selected assistant.

To switch later, change `provider` in `private.toml` or ask your current assistant
to change it for you. Background judgments use the new provider on the next
request, and the same `bin/automations assistant` command opens its session. Each
assistant keeps its own chat history. Cards already in the notification shade keep
their original session target. New cards that use this setting prefill the selected
session so you can review the prompt before submitting it.

All three handle text judgments such as group summaries and notification
triage. Gmail and Calendar rules (the morning email check, newsletters, mailing
lists, job alerts, calendar copy) use the selected assistant's own connectors:
Claude's claude.ai connectors, or Codex's Gmail and Google Calendar apps
connected in your ChatGPT account. A Codex run switches on only the few app
tools that rule needs (say, search and read; or mark read), never send,
forward or delete. Antigravity has no connectors of its own, so it borrows
Codex's (Codex must stay signed in); `connector_provider = "claude"` in the
same section lends it Claude's instead, and `"off"` leaves those rules off.
With Antigravity on Claude's connectors, Codex's stand in when Claude can't be
reached, but never for a change Claude may already have made. The Gmail review
always uses Codex's: Claude's don't return the mailing-list headers it checks
before marking anything read. Ensemble's card asks
the selected assistant, which has the `ensemble-ops` skill when it's installed
for it. The Remote Control instructions here cover Claude Code.

### After a reboot

Nothing to type. With [Termux:Boot](https://github.com/termux/termux-boot)
installed and opened once, `bin/setup` sets the phone up so that after a
restart:

- the daemon starts again by itself;
- a card **🔌 Turn on Wireless debugging** appears (if you use adb). Android
  always turns Wireless debugging off when it restarts, and only you can turn it
  back on: tap the card for Developer options, or add the **Wireless debugging**
  Quick Settings tile (Developer options > Quick settings developer tiles) and
  flip it from the notification shade. If it's already on, or shows no IP
  address and port, turn it off and on again: after a restart that's often
  needed. Within a minute adb reconnects by itself
  (no new pairing) and the card goes away. `bin/automations adb` does the same
  by hand;
- with `bin/setup --claude-at-boot`, Claude Code starts too, in tmux with Remote
  Control on, so you can reach it from the Claude app without opening Termux.
  The first time, open it once (`bin/claude-session`) and answer its "trust this
  folder?" question, or it waits there after every reboot.

### By hand

What it needs:

- Termux:API, the app (from the same place as Termux), with notification
  access, SMS and contacts permission, and Termux allowed to display over other
  apps (so it can open apps from the background).
- Python 3.11+ in Termux: the engine uses the standard library only.
- Your chosen assistant CLI, signed in, in Ubuntu inside Termux (above).
- For clearing other apps' notifications, the calendar and screenshots: adb
  over Wireless debugging, put on a fixed port with `adb tcpip 5555` (again
  after each reboot). SETUP.md, step 5, has the steps.
- Optional: Termux:Boot (starts it after a reboot), and Tasker with
  AutoNotification, to press a notification's own "Mark as read" (see below).

Then, in Termux:

```bash
git clone https://github.com/j2kenton/android-secretary ~/android-secretary
cd ~/android-secretary
bin/setup                    # packages, your private.toml and rules.toml from the examples, checks
# make private.toml and rules.toml yours (the examples have comments)
bin/automations validate
bin/automations doctor       # what's still missing, and how to fix it
bin/automations start
```

## Running it

```bash
bin/automations start      # runs in its own Termux tmux session; survives the shell that started it
bin/automations status     # running? + last log lines
bin/automations doctor     # is everything in place? (read-only; says how to fix what isn't)
bin/automations logs 100
bin/automations restart    # after editing rules
bin/automations stop
```

The daemon runs natively in Termux (Python 3.11+, stdlib only), not in the
proot distro, so it keeps going when an assistant session ends. After a
phone reboot it starts by itself if the Termux:Boot app is installed and was
opened once (`bin/setup` installs its script); otherwise `bin/automations start`.
All of these work from Ubuntu too, except starting it while Termux's tmux isn't
running (the daemon needs native Termux to launch the assistant), which is refused.
If the daemon itself stops unexpectedly, the tmux session starts it again
(`bin/automations serve`, after 10 seconds, waiting longer if it keeps stopping,
up to a minute) and posts a ⚠️ Automations restarted card; the reason is in
`bin/automations logs`. A config error isn't retried: fix `rules.toml` and start it.
If the whole tmux session goes (Android can kill Termux's tmux server when memory is low),
`bin/watchdog` starts the daemon again: Android's job scheduler (Termux:API) runs it every
15 minutes, the shortest Android allows, outside tmux and across reboots. The daemon then posts
a 🔁 Secretary started again card saying how long it was down. `bin/setup` schedules it
(`bin/watchdog install`; `bin/watchdog status` shows the last restarts). After
`bin/automations stop` the watchdog leaves it stopped until you start it again.

**Something stopped?** `bin/restart-all` brings everything back: it restarts
the daemon, starts the selected assistant if it isn't running, reconnects adb
and runs `doctor`. `--claude` explicitly restarts Claude Code. Claude Code
picks up the conversation you used last, in its own folder, unless it's still
open in a running Claude Code (`CLAUDE_NEW=1` starts a new one instead); the
same happens after a reboot. Run it in Termux
itself; `alias up=~/android-secretary/bin/restart-all` in Termux's `~/.bashrc`
makes it one word. For a home-screen button, install
[Termux:Widget](https://github.com/termux/termux-widget) (from the same place as
Termux) and put a two-line script in `~/.shortcuts/`:
`#!/data/data/com.termux/files/usr/bin/bash` and
`exec ~/android-secretary/bin/restart-all`.

## Cards

One rule for every card: anything with an action, or important, gets a card
of its own (its own buttons, readable, tappable, ✓ to clear). Only purely
informational lists share one card (the ☀️ overview, 🏫 Coming up, 📰 News,
🗂 Secretary's "later" items).

Anything in the calendar you go to in person gets its first card at least an
hour before it starts, or earlier when the trip needs it. Only something
clearly a short walk from home, or online, gets none; when it's unclear where
it is, a ⏰ heads-up card comes an hour before. If the bus you planned to take
runs five minutes or more late, a ⚠️ card says so before you leave (from the
live feed). Half an hour in, the 🏠 card says when to leave for home and which
bus, with the live arrivals; "⏰ 30 min" puts it up again then, looked up
afresh, and 🗺 Routes home opens Google Maps to `home_address` under `[travel]`
(or Maps' own saved Home).

## Morning summary

Rule `morning-summary` (source `clock`, `at = ["05:00", "06:10"]`) posts one card: the notifications on the phone, one line each,
minus service/status noise and anything in the ignore lists in `rules.toml`.
The 06:10 run replaces the 05:00 card.

With `email = true`, Claude (the proot install, run headless by
`automations/claude.py`) reads Gmail for mail since 17:00 yesterday and adds
✉️ lines only for what matters this morning (kids, school, today's
appointments, urgent alerts). It can only search and read mail. Every ✉️ line
must name a Gmail thread id that the search really returned, or it's dropped,
so nothing made up reaches the card. If the check fails, the card says
"Email check didn't run".

With `newsletters = "@newsletters"`, the card also gets up to three 📚 lines:
the items most worth your time from the newsletters under one Gmail label
(private.toml `[newsletters]`: `label`, `max_lines`, `interests`). Claude
reads that label's emails from the last two days and any still unread from
the last five, once a day (the 06:10 card reuses the 05:00 lines), and each
newsletter is summarised only once. The same thread-id check applies, and
nothing in Gmail is changed.

With the `ai-news` pack, the card also gets a few 🤖 AI headlines, each a page of
its own like the 📚 ones. A scan at 04:20 reads public pages (the AI labs' news,
release notes and job boards, new models on Hugging Face, features spotted in
testing, a few news sites) and the assistant, with no tools, picks what matters to
you (private.toml `[ai_news]`). A 🔮 line is an early sign and says so: talks, a
leak, a first job opening in a place you follow. A tap opens the source, whose
address comes from the source itself, never from the assistant. Nothing is told
twice, and a quiet day has none. `bin/automations fire ai-news-scan` shows them
now; `bin/automations ai-news` lists which sources can be read from your phone.

Text is also saved to `var/digests/<date>.txt`. Try it with
`bin/automations fire morning-summary` (from Termux, not the proot shell).

## School groups

The owner keeps the class WhatsApp groups silent and doesn't read them.
`school-collect` saves every message from the groups in private.toml
`[school] groups`; every 5 minutes, if any came in, `school-digest` has Claude
(no tools, only those messages) pick out what a parent must act on, each with
the date it applies to. Every item must cite a message it came from. One
rolling 🏫 card lists what's still ahead (it alerts only for something new
today or tomorrow); today's and tomorrow's items are on the morning card.
Data: `var/school/messages.jsonl`, `var/school/items.jsonl`.

A muted WhatsApp chat posts no notifications, so there is nothing to read:
the group must be unmuted, with its notifications set to silent in WhatsApp.
After a message is saved, its notification is snoozed out of the shade
(`android.snooze`, via adb: Android has no other way to clear another app's
notification). That needs Wireless debugging on: the helper uses adb's current
device, else reconnects to the last one that worked (`var/adb-serial`), else
127.0.0.1:5555 (if adbd was put on a fixed port with `adb tcpip 5555`).
Without adb, messages are still collected and the notifications just stay.

## Other WhatsApp groups and Telegram channels (transport, community, building, news, ...)

Every WhatsApp group gets a profile: what's worth surfacing from it
(private.toml `[groups.profiles]`, plus built-in `school` and `active`, a group
the owner takes part in, which is left alone; and `jobs`, a job-listing
channel or group, whose posts are cleared and sorted with the job alerts: see
Secretary). A new group is classified by
Claude from its name and first messages and assigned only when it's sure;
otherwise the owner is asked, and nothing is cleared from that group until
then. Messages from watched groups are saved and snoozed out of the shade.
Every 2 minutes (only when new messages came in) Claude decides per new message: a card of its own
(significant), the 📰 "Worth knowing" summary, nothing (most messages; never
replies like congratulations or condolences), or a question for the owner.

Questions show on a ❓ card and are answered in a Claude chat:

```bash
bin/automations groups              # profiles, open questions, recent decisions
bin/automations assign "<group>" community
bin/automations resolve 2
```

Data in `var/groups/`: assign.json, messages, log (every decision), questions.

"📌 Track" on a card (`automations/tracking.py`, kept in `var/tracks.json`) adds that item to the digest's
question for two days: any message adding something new to it is a card, whatever its group's profile. By itself it
hears only what those groups post. "🔄 Check" (`track check NID`) looks at their messages once more and, for an item
from a "news" group only, searches the web through Claude, in a run with no other tools or connectors that is told
just the news item: nothing a private group said. If one of the two can't be looked at, the card says so. A card with a date to add, something to do or a question to
answer keeps its own buttons instead; a change to one of those comes as a 🆕 card anyway.

## WhatsApp chats

WhatsApp's notifications carry their chat's id (`shortcut=…@g.us` for a group),
visible via adb (`dumpsys notification`). The ids are learned as messages arrive
(`var/whatsapp-jids.json`), so 💬 buttons open that exact group or chat
(`am start -a VIEW -n com.whatsapp/.Conversation --es jid <id>`). Forwarding to
a group copies the text and opens the group (WhatsApp can't prefill a group);
until its id is known, WhatsApp's chat picker opens with the text instead.

## Mark as read (Tasker + AutoNotification)

Watched messages are cleared by pressing the notification's own "Mark as read"
(the chat is marked read in WhatsApp/Telegram), with a snooze (adb) as the
fallback when the notification is still there 4 seconds later. The phone side
sends `am broadcast -a phoneautomations.MARK_READ --es app <package> --es chat
<title filter> --es button <button text>`. A Zoho Mail email that a `[clear]`
entry matches gets the same: its notification's "Mark as read" when it has one,
else a snooze. Tasker setup (once):

- Profile: Event → System → Intent Received, Action `phoneautomations.MARK_READ`
- Task "Mark read": Plugin → AutoNotification → Actions, with Button Text Filter
  `%button` (case insensitive), Package Name Filter `%app`, Title Filter `%chat`.
- For Telegram's "pinned" notices, which have no title: a second profile, Intent
  Received `phoneautomations.MARK_READ_TEXT`, with a clone of that task whose
  Title Filter is empty and whose Text Filter is `%text` (the code sends
  `<chat> pinned`). Without it, a pinned notice stays until the chat's next
  message replaces it.

## Secretary

Every notification (minus the `[noise]` table) is queued by `secretary-collect`.
Every 15 minutes, if anything is queued, `secretary-triage` has Claude
(Sonnet, no tools: it sees only the notification text) give each one a
summary, a kind (act_now, reply, schedule, later, dismiss, ignore, automate),
a suggestion of how Claude could help, and a rule idea when it will recur.
The latest suggestions show on one quiet rolling card; all of them go to
`var/secretary/triaged.jsonl`, which a Claude session reviews to turn repeated
suggestions into rules. When it's confident of a good WhatsApp reply, a 💬
card offers it: "Open with reply" opens the chat (looked up in contacts) with
the reply typed in, for the owner to edit and send. It never sends anything
or acts on a notification itself.

On Fridays at midday (the `weekly-ideas` rule) up to three 💡 cards suggest new
automations: rule ideas that came up more than once that week, and patterns in
what you do with the cards. Every card with an id notes on the phone, in
`var/taps.log`, when you open it, press a button or swipe it away (the card's
title and the button, no message text; lines older than 90 days go). A card
swiped away 4 times in 4 weeks and never opened, or one whose same button is
pressed nearly every time, becomes an idea like "stop showing these" or "do
that without the card". "✅ Build it" builds it in the background: the
card turns into 🔄 Building, then 🛠 Ready, with what the rule would do and which
past notifications it would have matched. Nothing is on until you tap "✅ Switch
on", and "↩ Undo" ends it. A rule can hide notifications, swipe them away or keep
them to one summary line; an idea that needs more is typed into the assistant's
session for you to send. "✋ No thanks" means it isn't offered again. See
`automations/taps.py`, `automations/ideas.py` and `automations/built.py`.

Something significant gets a card of its own, however many notifications come
about it: Claude names the matter each is about (a support case, a bill), and
notifications on the same matter share one card, listed on it as they come
(while it's up), never lines on the summary. When a notification links to the
thing itself, the card's "🔗 Open" opens it. Senders saved in the phone's
contacts are marked, so the secretary weighs them above strangers; a social
media tag counts only from a contact or family.

A chat (a person or a group) has one card, listed message by message. A
message never shows both there and on the summary: once a chat has a card, or
gets one, all its messages go on it, its earlier summary lines move onto it,
and the question it asked stays on the card when a passing remark follows. "3 new
messages" or a bare photo shows only until the chat's first words. A chat
without a card has one line on the summary, however many messages it sends
and whenever they come: each new batch is summed up together with the lines
still showing, and replaces them. Lines already hidden with ✓ stay hidden. Tapping a
card opens what it's about: the chat, the group, the link.

Job openings (LinkedIn job alerts, Greenhouse emails, "X is hiring") are tiered
against `[secretary.jobs]` in private.toml: what the owner does and which roles
fit, the top-paying companies, good ones, and ones to avoid. **focus** (a role
that fits at a top company or one of the same kind) gets a 🟢 card of its own;
**maybe** is a line on the 💼 Jobs card; **unlikely** (clearly not: a role that
doesn't fit, or a company to avoid) is cleared, and its email marked read (Claude
finds it in Gmail by sender and first line; an email listing "… and 7 other
jobs" is left, since it holds jobs nobody judged). The same job from LinkedIn's
email and its app counts once, and lines stay three days. LinkedIn's own
notifications are swiped; Gmail's stay, except an unlikely one's once it's read.
Every verdict is in `var/secretary/triaged.jsonl`. Tapping a job opens it: the
posting's own link if the notification had one, else LinkedIn's job search for
the company and role in the LinkedIn app, or the email itself in Gmail.

An app named in `summary_max` is a line on 🗂 at most, never a card. When it's
also judged post by post (`[secretary.judge]`; say "Blind"), its own notification
is swiped away as soon as the secretary has saved the post (Tasker; a snooze if
that doesn't work). Posts of no interest go; the rest share one page on 🗂, a
bullet each, up to 8 a page. Only a rare post of the kind your taste there puts
first, with news that matters to you today, gets a 📰 card, one a day at most.
Every decision is in `var/secretary/judged.jsonl`.

An email the secretary showed a card for is then marked read in Gmail and
Gmail's own notification goes, so only the secretary's card is left. Not for
urgent ones (act now, security, verification codes, failures, overdue, …):
those stay unread. `read_after_card = false` under `[secretary]` (and under
`[gmail_review]`) turns this off.

Text messages work the same way: one that's a line on the summary, or of no value,
or shown on a card with nothing to answer, is marked read in the Messages app with
its notification's own "Mark as read" (Tasker + AutoNotification, above). If that
doesn't work, a summary one is only swiped away and stays unread there, and the log
says "couldn't mark read". Left unread: a text that needs an answer or needs you
soon, one with the words an email stays unread for, a one-time code, and a text from
someone in your contacts, until you open it (their WhatsApp chats do the same).

A card with nowhere better to open shows its whole text when tapped, in a sheet that
slides up, with Copy and Dismiss under it (a tap on the text or outside it also closes it).
It isn't Termux's usual dialog because that one's buttons are always Yes and No.

A message asking for several personal details (full name, date of birth, ID
number, address, email, phone, health fund) gets "📋 Fill" buttons, one per
person kept under `[details.people]` in private.toml (two at most). A tap opens
the reply with the details typed in, in the order asked, for you to check and
send. The details stay on the phone: the assistant never sees them.


**WhatsApp templates put in Marketing.** When Meta's email says a WhatsApp
template went to (or was approved as) Marketing, it gets its own ⚖️ card instead
of the secretary's triage. ⚖ Appeal copies a reason ready to paste and opens
Business Support Home, where the appeal is filed (Template Category Updates →
Request Review, within 60 days): Meta's API can't file one, so nothing is filed
or sent by itself. A template whose name sounds promotional is flagged on the
card. Per-template reasons can go in private.toml `[secretary.template_reasons]`
(`daily_joke = "..."`).

## Ensemble

One card says Ensemble's state first: 🔵 needs you (a card waits, a run was
paused or stopped, or a run's process died), 🟢 running (nothing for you), or
⚪ stopped (nothing running, nothing waiting). `ensemble.state()` checks live
on the box over ssh, read-only: the run claims (and whether their processes
are alive) plus the ensemble-ops `waiting-check.py`. It runs when Ensemble
pushes a notification (whose ntfy notification is then cleared: the card
replaces it) and every 5 minutes. It nudges (a quiet sound, no pop-up, and blue: it's never urgent) only on a change to "needs you".
Away from the computer? "💤 1 hour" means "check again in an hour": no card
until then, and then one (with a nudge) only if Ensemble still needs you
(`snooze_minutes` in the rule's action changes the hour).
The morning card shows the same title.

## On-demand lookups (from a Claude session)

```bash
bin/phone tab        # the Chrome tab used most recently, incognito included (needs Wireless debugging)
bin/phone tabs -n 10
bin/phone inbox      # links shared via Share -> Termux, newest first
```

Share -> Termux runs `~/bin/termux-url-opener` (source: `share/termux-url-opener`),
which appends the link to `var/shared.tsv` and shows a toast. It opens nothing.

## Adding a rule

1. Add a `[[rule]]` block to `rules.toml` (fields documented in
   `automations/rules.py`). Use `@alias` for people and put their numbers in
   `private.toml` under `[contacts]`.
2. `bin/automations validate`
3. `bin/automations replay` dry-runs the rules over past SMS, showing which
   messages would have fired.
4. `bin/automations fire <rule>` runs the rule's actions once, to see them.
5. `bin/automations restart`

## Extending

- **New trigger:** subclass `Source` in `automations/sources.py`, register it
  in `SOURCES`. The first poll only sets a baseline, so old items never fire.
- **New app** (another messenger or mail app): one file in `automations/apps/`,
  copied from a close one (`telegram.py`, `gmail.py`): its name, package names and
  what it is (a chat app gets one card per chat, the chat memory and the 30-day
  history rule; `urgent`, `snooze`, `mark_read` and `launcher` are there too). It's
  found by itself, and a rule can name it: `app = "telegram"`.
- **New action:** a function `(event, **opts)` in the file for its kind in
  `automations/actions/` (its docstring lists them), registered in `ACTIONS`
  in `automations/actions/__init__.py`. Text options may use `{field}`
  placeholders from the event.
- **Android access:** add wrappers to `automations/android.py` (Termux:API
  and `am`), always with a timeout.

## Backup

Every night at 03:00 (`backup` rule) what isn't in git — `private.toml`,
`rules.toml`, the decisions in `var/` (not logs or message copies), Claude's
memory notes, the Tasker export (`Tasker/configs/user/backup.xml`: re-export
after changing a profile) and the Termux package list — is put in one tar,
encrypted with [age](https://age-encryption.org) to `backup.pub` (replace it with
your own public key), and pushed when it changed to the `backup` branch of a
**private** repo: the git remote named `backup`, never `origin`
(`git remote add backup <url of a private repo>`). Without that remote, or if
GitHub says it's public, the backup is kept locally and not pushed. The secret
key is the owner's, kept off the phone. Restore:

```bash
git fetch backup backup
git show backup/backup:backup.tar.gz.age | age -d -i key.txt | tar xz -C ~
```

Tasker also has a second profile: Intent Received `phoneautomations.DISMISS`
→ AutoNotification Cancel with Package Name Filter `%app`, Title Filter `%chat`.

## Updates

Once a day (rule `updates`) a ⬆ card says what has a newer version, and nothing
is updated until you tap:

- **Codex CLI**, which doesn't update itself: a release is offered once it has
  been out 3 days. ⬆ downloads the official package for the phone, checks it
  against the SHA-256 GitHub publishes, unpacks it next to the old version and
  switches the links. A test prompt must then answer, or the links go back.
  Claude Code and Antigravity update themselves.
- **The secretary itself**, when GitHub has commits this copy doesn't: ⬆ runs
  the new version's tests on a separate copy first, moves forward only if they
  all pass (fast-forward, and only with no local changes), restarts, and watches
  the log for 5 minutes. A code error, or the daemon not running, moves it back.
- **Termux's packages**: a line once a month saying how many are waiting. No
  button: an update can move Python, so do these with the assistant.

When both can be updated, one ⬆ Update both button does Codex and then the secretary; ⏰ Tomorrow brings
the card back the next day.
`bin/automations update check` looks without showing a card.

## Phone setup it relies on

- Termux:API app, with SMS permission and notification access.
- Termux allowed to display over other apps, so it can open apps from the
  background.
- Termux keeps a wake lock while the daemon runs.

## Tests

```bash
python -m unittest discover -s tests
```

Tests never touch your live state: under unittest, `var/` is a temporary folder,
`private.toml` isn't read, and the rules are `rules.example.toml`. Only
`tests/test_no_private.py` reads your `private.toml`, to check nothing from it is
in the code.

## Languages and regions

It understands messages in English and Hebrew so far, and knows a few regional
formats (appointment and card texts, a postal service's parcel notices, a school
app). Quiet times currently include Shabbat (`[quiet]` in `private.toml`), and
groups that post a weekly schedule can be asked about it. Contributions for more
languages, regions and quiet times are welcome: most of it is in
`automations/extract.py`, `parcels.py`, `quiet.py` and the rules.

## Disclaimer

This is a personal project, shared as is in case it's useful, with **no
warranty of any kind**. You use it at your own risk, and you're responsible for
how you use it: for what it does on your phone, for anything it misses, hides
or gets wrong (it may clear or overlook a notification that mattered), for
keeping your accounts and devices secure, and for following the laws and the
terms of the services involved where you are, including other people's privacy
when it handles their messages. It's not a safety or emergency tool: don't rely
on it to see an alert. To the fullest extent the law allows, the authors aren't
liable for any loss or damage from using it (see the [LICENSE](LICENSE)).

Not affiliated with or endorsed by Anthropic, Google, Samsung, Meta, WhatsApp,
Telegram, Termux or any other company or app it mentions; their names and
trademarks belong to them.

## Licence

MIT: see [LICENSE](LICENSE).
