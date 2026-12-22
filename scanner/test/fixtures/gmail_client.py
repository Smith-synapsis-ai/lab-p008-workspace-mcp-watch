"""Docstrings do not count: service.users().messages().send(userId="me")."""
from googleapiclient.discovery import build
from openai import OpenAI

ai = OpenAI()


def get_drive(creds):
    return build("drive", "v3", credentials=creds)


def main(creds, body):
    service = build("gmail", "v1", credentials=creds)
    service.users().messages().send(userId="me", body=body).execute()  # => gmail.users.messages.send
    # service.users().messages().trash(userId="me", id="1").execute()
    print("then call service.users().drafts().send() by hand")
    results = (
        service.users()
        .messages()
        .list(userId="me", q="is:unread")  # => gmail.users.messages.list
        .execute()
    )
    messages = service.users().messages()
    messages.modify(userId="me", id="1", body={}).execute()  # => gmail.users.messages.modify
    raw = service.users().messages().import_(userId="me", body=body)  # => gmail.users.messages.import
    history = service.users().history().list(userId="me", startHistoryId="1").execute()  # => gmail.users.history.list

    drive = get_drive(creds)
    drive.files().list(q="trashed=false").execute()  # => drive.files.list
    get_drive(creds).files().delete(fileId="1").execute()  # => drive.files.delete
    ai.files.list()
    ai.files().list()

    with build("calendar", "v3", credentials=creds) as cal:
        cal.events().insert(calendarId="primary", body=body).execute()  # => calendar.events.insert
    return results, raw, history
