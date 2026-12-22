from googleapiclient.discovery import build

service = build("sheets", "v4", credentials=None)
sheet = service.spreadsheets()
values = sheet.values().get(spreadsheetId="x", range="A1:B2").execute()  # => sheets.spreadsheets.values.get
service.spreadsheets().values().append(spreadsheetId="x", range="A1", body={}).execute()  # => sheets.spreadsheets.values.append
requests = [
    {"addSheet": {"properties": {"title": "New"}}},  # => sheets.spreadsheets.batchUpdate#addSheet
    {"deleteNamedRange": {"namedRangeId": "n"}},  # => sheets.spreadsheets.batchUpdate#deleteNamedRange
]
note = "Use addSheet: {...} to add one"
sheet.batchUpdate(spreadsheetId="x", body={"requests": requests}).execute()  # => sheets.spreadsheets.batchUpdate
