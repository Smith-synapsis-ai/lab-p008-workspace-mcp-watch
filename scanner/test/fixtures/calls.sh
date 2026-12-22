curl -X POST \
  -H "Authorization: Bearer $TOKEN" \
  "https://gmail.googleapis.com/gmail/v1/users/me/messages/send" # => gmail.users.messages.send
curl -s "https://www.googleapis.com/drive/v3/files/$ID/permissions" # => drive.permissions.list
curl https://slides.googleapis.com/v1/presentations -d '{"title": "x"}' # => slides.presentations.create
