import { google, gmail_v1, drive_v3 } from "googleapis";
import OpenAI from "openai";

const gmail = google.gmail({ version: "v1", auth });
const openai = new OpenAI();
const slides = google.slides({ version: "v1", auth });

export async function run(d: drive_v3.Drive, id: string) {
  await gmail.users.messages.send({ userId: "me", requestBody: { raw } }); // => gmail.users.messages.send
  await gmail.users.messages.attachments.get({ userId: "me", messageId: id, id }); // => gmail.users.messages.attachments.get
  await google.drive({ version: "v3", auth }).files.list({ q: `'${id}' in parents` }); // => drive.files.list
  await d.files.update({ fileId: id, addParents: "x" }); // => drive.files.update
  await d?.permissions
    .create({ fileId: id }); // => drive.permissions.create
  await openai.files.list();
  await openai.files.create({ purpose: "x" });
  const re = /["'`]/; const half = 4 / 2;
  const msg = `sent ${(await gmail.users.getProfile({ userId: "me" })).data.emailAddress}`; // => gmail.users.getProfile
  /* gmail.users.messages.trash({}) */
  const request: gmail_v1.Params$Resource$Users$Messages$Send = {};
  await slides.presentations.batchUpdate({ // => slides.presentations.batchUpdate
    presentationId: id,
    requestBody: { requests: [
      { createSlide: { insertionIndex: 1 } }, // => slides.presentations.batchUpdate#createSlide
      { insertText: { objectId: "a", text: "hi" } }, // => slides.presentations.batchUpdate#insertText
    ] },
  });
}
