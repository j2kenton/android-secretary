from . import App

APP = App(key="whatsapp", name="WhatsApp", packages=("com.whatsapp",), kind="chat",
          chat_card=True, chat_words=True, urgent=True, snooze=False,
          mark_read="Mark as read", launcher="com.whatsapp/.Main")
