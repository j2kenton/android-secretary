from . import App

APP = App(key="samsung_messages", name="Messages", packages=("com.samsung.android.messaging",), kind="sms",
          chat_card=True, chat_words=True, urgent=True, mark_read="Mark as read")
