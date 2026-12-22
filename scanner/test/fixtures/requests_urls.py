import requests

API = "https://www.googleapis.com/drive/v3"


def run(file_id, session, headers, edits):
    requests.delete(f"{API}/files/{file_id}", headers=headers)  # => drive.files.delete
    session.post("https://docs.googleapis.com/v1/documents/%s:batchUpdate" % file_id, json=edits)  # => docs.documents.batchUpdate
    edits.append({"insertText": {"text": "a", "location": {"index": 1}}})  # => docs.documents.batchUpdate#insertText
    url = f"https://people.googleapis.com/v1/people:searchContacts?query={file_id}"  # => people.people.searchContacts
    return requests.get(url, headers=headers)


def first(headers):
    url = "https://www.googleapis.com/drive/v3/files"
    return requests.get(url, headers=headers)  # => drive.files.list


def third(service, scopes="https://www.googleapis.com/auth/calendar"):
    events = service.events()
    return events.get(calendarId="primary", eventId="1").execute()  # => calendar.events.get


def second(headers, body):
    url = "https://www.googleapis.com/calendar/v3/calendars"
    return requests.post(url, headers=headers, json=body)  # => calendar.calendars.insert
