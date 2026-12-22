using Google.Apis.Drive.v3;
using Google.Apis.Gmail.v1;

class Program {
  async Task Run(DriveService _drive, HttpClient http) {
    var service = new GmailService(new BaseClientService.Initializer());
    service.Users.Messages.Send(message, "me").Execute(); // => gmail.users.messages.send
    FilesResource.ListRequest list = _drive.Files.List(); // => drive.files.list
    var up = _drive.Files.Create(meta, stream, "text/plain"); // => drive.files.create
    await http.GetAsync($"https://tasks.googleapis.com/tasks/v1/lists/{id}/tasks"); // => tasks.tasks.list
    var r = new Request { AddSheet = new AddSheetRequest() };
  }
}
