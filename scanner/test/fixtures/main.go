package main

import (
	"google.golang.org/api/drive/v3"
	"google.golang.org/api/gmail/v1"
	"google.golang.org/api/sheets/v4"
)

func run(ctx context.Context, sh *sheets.Service) {
	srv, err := gmail.NewService(ctx)
	srv.Users.Messages.Send("me", &gmail.Message{}).Do() // => gmail.users.messages.send
	d, err := drive.NewService(ctx)
	d.Files.List().Q("x").Do() // => drive.files.list
	d.Files.Update("id", &drive.File{Name: "x"}).AddParents("p").Do() // => drive.files.update
	sh.Spreadsheets.BatchUpdate("id", &sheets.BatchUpdateSpreadsheetRequest{ // => sheets.spreadsheets.batchUpdate
		Requests: []*sheets.Request{
			{AddSheet: &sheets.AddSheetRequest{}}, // => sheets.spreadsheets.batchUpdate#addSheet
		},
	}).Do()
	req, _ := http.NewRequest("DELETE", "https://www.googleapis.com/calendar/v3/calendars/primary/events/"+id, nil) // => calendar.events.delete
}
