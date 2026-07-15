import os
from twilio.rest import Client

account_sid = os.environ.get("TWILIO_ACCOUNT_SID")
auth_token = os.environ.get("TWILIO_AUTH_TOKEN")

client = Client(account_sid, auth_token)

call = client.calls.create(
    to="+919082741050",
    from_="+15712523272",
    twiml="""
<Response>
    <Say>Hello Niraj. Twilio test successful.</Say>
</Response>
"""
)

print(call.sid)
