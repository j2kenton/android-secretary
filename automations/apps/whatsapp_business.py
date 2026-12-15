from . import App

APP = App(key="whatsapp_business", name="WhatsApp Business", packages=("com.whatsapp.w4b",), kind="chat",
          chat_card=True, snooze=False)
