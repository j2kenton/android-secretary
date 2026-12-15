from . import App

APP = App(key="google_messages", name="Messages", packages=("com.google.android.apps.messaging",), kind="sms",
          chat_card=True, chat_words=True, urgent=True)
