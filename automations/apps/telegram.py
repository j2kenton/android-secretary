from . import App

APP = App(key="telegram", name="Telegram", packages=("org.telegram.messenger",), kind="chat",
          chat_card=True, chat_words=True, snooze=False, mark_read="Mark as Read")
