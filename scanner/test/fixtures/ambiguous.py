from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/chat.spaces", "https://www.googleapis.com/auth/meetings.space.created"]


def run(client):
    client.spaces().get(name="spaces/A").execute()  # => chat.spaces.get|meet.spaces.get
    chat = build("chat", "v1")
    chat.spaces().get(name="spaces/A").execute()  # => chat.spaces.get
