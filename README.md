# RandomCoffeeBot
This is a bot I made to help with the process of pairing people up for coffee in a slack channel where I work. 
Every week on Monday everyone in the #random-coffee channel gets paired up and over the course of the week will go out to coffee with that person.

A Slack bot that runs a /pair slash command in a designated "random coffee" channel. 
When someone runs it, the bot pulls the channel's active members, randomly pairs them up while avoiding repeat pairings from the last 4 weeks, posts the pairings to the channel, and saves the results to a local SQLite database (pairings.db, auto-created on first run) so future runs know who's already been paired.

# 1. Prerequisites
- Python 3
- A Slack workspace where you can create/install an app (If you are doing this for your job, consider contacting the CIO or whoever runs your slack workspace)

# 2. Create a Slack App

This uses Socket Mode, so no public URL/webhook is required, it just needs to run somewhere with outbound internet access.

1. Go to https://api.slack.com/apps -> Create New App
2. Enable Socket Mode (this generates an app-level token starting with xapp-)
3. Add a slash command: /pair
4. Under OAuth & Permissions, add bot scopes: commands, chat:write, channels:read (or groups:read if private), users:read
5. Install the app to your workspace — this gives you a bot token (xoxb-...)
6. Grab the signing secret from Basic Information

# 3. Configure environment variables

Create a .env file in the project root with:
- SLACK_BOT_TOKEN=(xoxb)
- SLACK_APP_TOKEN=(xapp)
- SLACK_SIGNING_SECRET=
- COFFEE_CHANNEL_ID=(C0)   
- DB_PATH=pairings.db           # optional, defaults to pairings.db in the working dir

4. Invite the bot and run it

1. Invite the bot to the target channel (/invite @YourBotName)
2. Run: python3 main.py
This initializes the database schema and starts listening via Socket Mode.

5. Use it

In the configured channel, run /pair. The bot replies with the week's pairings and remembers them so it won't re-pair the same two people again within 28 days 
(falls back to a best-effort match if strict no-repeat pairing isn't possible with the group size).

# If you have any questions please contact me at
### nholmquist50@gmail.com

Have fun!

