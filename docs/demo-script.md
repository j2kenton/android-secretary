# Demo video script

About two and a half minutes, recorded with the phone's own screen recorder. Every name,
number and message in it is made up: Dana, Dov, Mum and Rina, the same people the tests use.

## Before you record

- **Use a phone with nothing real on it**: a spare phone, or a second Android user profile,
  with a fresh install (`bin/bootstrap`) and the starter settings. Your own phone's shade,
  chats and morning summary show real people.
- In `private.toml`: `[owner] about = "Lives in a city, works in software, two kids"`, a town
  centre in `[location]`, and Mum and Dana as contacts in `[urgent.people]`.
- Add contacts named Mum, Dana, Dov and Rina, with made-up numbers.
- Turn on Do Not Disturb, so nothing real pops up, and hide the status bar's clock if you can.
- Most cards below can be made on demand: `bin/automations fire RULE --body "TEXT"` posts the
  rule's card with that text, and its reply buttons only show a toast, so nothing is sent.
  A second phone, saved as Mum, sends the texts that need a real sender.

## Shots

**1. The problem (10 s).** A shade full of notifications: group chats, a parcel text, a
clinic reminder, a store update.
> Voice: "My phone gets about two hundred notifications a day. A few of them matter."

**2. Install (20 s).** Termux, the bootstrap line pasted, the output speeding by (cut it to a
few seconds), ending with its "What's left is yours to do" list.
> Voice: "It runs on the phone itself, in Termux. One line installs it."

**3. Permissions (15 s).** Notification access for Termux:API, and, on Android 13, the ⋮ menu
with "Allow restricted settings". Then battery set to Unrestricted.
> Voice: "Android asks you to allow a few things. Only you can tap those, and the assistant
> tells you where."

**4. The setup conversation (20 s).** Claude Code asking two or three questions ("Who's
closest to you? Their messages will be loud."), the answer "Mum and Dana", and the checklist
ticking.
> Voice: "Then your assistant asks about you and fills in the settings. It starts small."

**5. An appointment text (15 s).**
`bin/automations fire appointment-to-calendar --body "Your appointment with Dr Rina is on Tuesday at 10:30. Reply 1 to confirm."`
The card, a tap on "📅 Add to calendar", the calendar's new-event screen filled in, not saved.
> Voice: "A clinic text becomes a card. The calendar opens filled in, and nothing is saved
> until I tap Save."

**6. Urgent from family (15 s).**
From the second phone, Mum texts "Can you call me? It's about Dov's pickup". The loud card
from Mum, and the chat opening.
> Voice: "Messages from the people I chose come through even in Do Not Disturb."

**7. The secretary (20 s).**
Let a few made-up notifications arrive first (a parcel text from the second phone, a store's
update notice), then `bin/automations fire secretary-triage`: the 🗂 card with a suggested way
to handle each, and a tap on one of its buttons.
> Voice: "For everything else, it suggests what to do, and what I keep choosing can become a
> rule."

**8. The morning summary (15 s).**
`bin/automations fire morning-summary`, the card, "Next ›" through two or three lines.
> Voice: "Each morning, one card with what's waiting, one line each."

**9. Nothing is sent by itself (15 s).** A suggested reply card, "Open with reply": WhatsApp
opens with the text typed in, and the thumb stops above Send.
> Voice: "It never sends, approves or deletes anything for me. Replies open typed in, and I
> send them."

**10. Close (10 s).** The repo page, then the shade with three tidy cards.
> Voice: "It's free and open source. The link is below, with what it needs and what it sends
> to the assistant."

## After recording

Watch it once for anything real: a name in a chat list, a number in the status bar, a
calendar entry, an email address in Claude Code's header. Blur it or record that shot again.
