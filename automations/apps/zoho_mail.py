from . import App

# Its "Mark as read" is pressed only when that email's notification has it.
APP = App(key="zoho_mail", name="Zoho Mail", packages=("com.zoho.mail",), kind="email", mark_read="Mark as read")
