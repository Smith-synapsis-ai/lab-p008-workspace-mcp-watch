function run() {
  Gmail.Users.Messages.send({ raw: raw }, "me"); // => gmail.users.messages.send
  Drive.Files.update({ title: "x" }, id); // => drive.files.update
  Drive.Files.insert({ title: "x" }, content); // => drive.files.create
  Calendar.Events.remove("primary", id); // => calendar.events.delete
  Sheets.Spreadsheets.batchUpdate({ requests: [ // => sheets.spreadsheets.batchUpdate
    { setDataValidation: { range: r } }, // => sheets.spreadsheets.batchUpdate#setDataValidation
  ] }, id);
  People.People.Connections.list("people/me"); // => people.people.connections.list
  UrlFetchApp.fetch("https://www.googleapis.com/drive/v3/files/" + id, { method: "delete" }); // => drive.files.delete
  GmailApp.sendEmail("a@example.com", "s", "b");
}
