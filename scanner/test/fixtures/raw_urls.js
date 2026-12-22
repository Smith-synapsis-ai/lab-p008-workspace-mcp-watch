const BASE = "https://gmail.googleapis.com/gmail/v1/users/me";
const headers = { Authorization: `Bearer ${token}` };
const SCOPE = "https://www.googleapis.com/auth/drive.readonly";
const MCP = "https://drivemcp.googleapis.com/mcp/v1";

async function run(id, spaceName, qs) {
  await fetch(`${BASE}/messages/send`, { method: "POST", headers, body }); // => gmail.users.messages.send
  await fetch(`${BASE}/messages?q=is:unread`, { headers }); // => gmail.users.messages.list
  await fetch(BASE + "/messages/" + id + "/trash", { method: "POST", headers }); // => gmail.users.messages.trash
  await fetch("https://www.googleapis.com/drive/v3/files/" + id + "/copy", { method: "POST" }); // => drive.files.copy
  await fetch(`https://www.googleapis.com/drive/v3/files/${encodeURIComponent(id)}?alt=media`, { headers }); // => drive.files.get
  await fetch(`https://www.googleapis.com/drive/v3/files${qs}`); // => drive.files.list
  await axios.patch(`https://www.googleapis.com/calendar/v3/calendars/primary/events/${id}`, body); // => calendar.events.patch
  await axios({ url: "https://www.googleapis.com/upload/drive/v3/files?uploadType=media", method: "post" }); // => drive.files.create
  await fetch(`https://sheets.googleapis.com/v4/spreadsheets/${id}/values/Sheet1!A1:D10:append?valueInputOption=RAW`, { method: "POST" }); // => sheets.spreadsheets.values.append
  await fetch(`https://sheets.googleapis.com/v4/spreadsheets/${id}/values/Sheet1!A1:D10`, { headers }); // => sheets.spreadsheets.values.get
  await fetch(`https://chat.googleapis.com/v1/${spaceName}/messages`, { method: "POST" }); // => chat.spaces.messages.create
  await send(`https://www.googleapis.com/drive/v3/files/${id}`, opts); // => drive.files.delete|drive.files.get|drive.files.update
  const url = "https://www.googleapis.com/drive/v3/files/generateIds";
  await axios.get(url); // => drive.files.generateIds
  const options = { method: "post", headers };
  console.log(`will call ${FORMS}`);
  UrlFetchApp.fetch(FORMS, options); // => forms.forms.create
  const plain = { headers };
  UrlFetchApp.fetch(`${FORMS}/${id}/responses`, plain); // => forms.forms.responses.list
}
const FORMS = "https://forms.googleapis.com/v1/forms";
const DISCOVERY = "https://forms.googleapis.com/$discovery/rest?version=v1";
