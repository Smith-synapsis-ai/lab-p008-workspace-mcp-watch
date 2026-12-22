import com.google.api.services.gmail.Gmail;
import com.google.api.services.calendar.Calendar;

class App {
  void run(Gmail service, Calendar cal) {
    service.users().messages().send("me", message).execute(); // => gmail.users.messages.send
    Gmail.Users.Messages.Send later = null;
    Events events = cal.events().list("primary").setMaxResults(10).execute(); // => calendar.events.list
    cal.events().delete("primary", "id").execute(); // => calendar.events.delete
    repo.files().get("x");
  }
}
