Monitor a linked platform board in a foreground terminal.

Help the player start the CTFd or rCTF v2 watch in a regular terminal with `ctf-agent watch` or `ctf-agent watch --event PATH --interval 120`. If the client cannot hand the player a foreground terminal, show the command for them to run. Avoid starting it in an agent-owned background session or repeatedly reading its output.

It refreshes the board while the terminal is open and uses no model calls. Stop with Ctrl+C. Organizer restrictions apply to the refresh rate. Run ctf-sync for an immediate refresh or to retrieve specific challenge details.

Watch output shows IDs, titles, and availability or point changes. Use ctf-sync to review unread history after switching clients.
