<?php
$gmail = new Google_Service_Gmail($client);
$gmail->users_messages->send('me', $message); // => gmail.users.messages.send
$gmail->users_messages->listUsersMessages('me', []); // => gmail.users.messages.list
$drive = new \Google\Service\Drive($client);
$drive->files->listFiles(['q' => 'x']); // => drive.files.list
