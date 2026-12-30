# Packs

`rules.example.toml` is the core: what works with only Termux:API and an assistant (the
morning summary, the secretary, urgent messages from people close to you, appointment texts
to the calendar, the weather, reminders, clearing known noise, the weekly 💡 ideas).

Everything else is a pack: one file here, switched on by name in your `rules.toml`:

```toml
packs = ["groups", "school"]
```

Then `bin/automations validate` and `bin/automations restart`. A pack's rules run after
your own. To change one of its rules, copy that rule into `rules.toml`: a rule there with
the same name takes the pack's place. Each file says at its top what it needs.

| Pack | What it does | Needs |
| --- | --- | --- |
| `groups` | WhatsApp groups and Telegram channels you keep silent, read for you: what matters gets a card or a line on the 📰 summary | `[groups]` in private.toml; adb to clear what's read |
| `school` | School WhatsApp groups read for what a parent must do, the school app's notes, a child's screen-time texts | `[school]`, `[contacts]`; adb |
| `google` | Personal events copied to a family calendar, ✨ proposals, the morning brief, the evening summary of tomorrow, emails waiting on an answer | the assistant's Gmail and Calendar connectors; `[calendars]` |
| `israel` | Clinics' "press 1 to confirm" texts, Israel Post parcel texts, when to leave by bus | `[travel]` for the buses |
| `tasker` | Spam texts: the copy in Messages is marked read | Tasker and AutoNotification |
| `calls` | Recorded calls transcribed on the phone overnight, read for what was agreed | call recording, whisper.cpp |
| `ai-news` | 🤖 A few AI headlines on the morning summary, from the labs' own pages, early signs included | nothing; `[ai_news]` says what matters to you |
| `backup` | A nightly encrypted backup of your settings | your own age key in `backup.pub`, a private repo |
| `ensemble` | One live card for the Ensemble VS Code extension | Ensemble on an ssh-reachable box |

Every table a pack names is described in `private.example.toml`.
