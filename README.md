# Discord Disk Monitor

A small Docker container that posts disk usage for your drives to Discord and
**edits the same message every hour** instead of posting a new one each time.

```
🟢 Media (D:)
████████████▌░░░░░░░  62.4%
Used :     2.27 TiB
Free :     1.37 TiB
Total:     3.64 TiB
```

The embed color and each drive's icon go 🟢 → 🟡 (≥80%) → 🔴 (≥90%). A drive
that isn't mounted shows as ⚠️ Unavailable.

## 1. Create the Discord bot
1. Go to https://discord.com/developers/applications → **New Application** → **Bot** → **Reset Token**, then copy the token.
2. **OAuth2 → URL Generator**: tick scope `bot`, then permissions **View Channel**, **Send Messages**, **Embed Links** and **Read Message History**. Open the URL and invite the bot to your server.
3. In Discord, turn on **Settings → Advanced → Developer Mode**, then right-click the channel and choose **Copy Channel ID**.

No privileged intents are needed. The bot only uses the REST API.

## 2. Configure
```bash
cp .env.example .env                 # add your token + channel ID
mkdir -p config
cp config.example.yml config/config.yml   # list your drives
```

Each entry in `config/config.yml` points to a path **inside the container**. Map the
host drive to that path in `docker-compose.yml`:

| Host | compose `volumes:` line | config.yml `path` |
|---|---|---|
| Linux disk | `/mnt/media:/drives/d:ro` | `/drives/d` |
| Windows (Docker Desktop) | `D:/:/drives/d:ro` | `/drives/d` |
| SMB / network share | named `cifs` volume (example in compose) | `/drives/nas` |
| Unraid / NAS share | `/mnt/user/media:/drives/media:ro` | `/drives/media` |

> **Windows mapped network drives (e.g. `Z:`)** are per-user and Docker can't see
> them. Mount the share with the `cifs` volume in the compose file (`//server/share`) instead.

Options in `config.yml`: `interval_seconds` (default 3600), `bar_width`,
`warn_percent`, `critical_percent`, `units` (`binary` = GiB like Windows,
`decimal` = GB like drive labels) and `title`.

## 3. Run
```bash
docker compose up -d --build
docker compose logs -f
```

To preview the report in the terminal without touching Discord:
```bash
docker compose run --rm -e DRY_RUN=1 disk-monitor
```

## How the persistent message works
The message ID is saved in `./config/state.json`, next to `config.yml`. Each cycle the bot edits that
message:
- If the state file is lost, the bot finds its own message among the last 50 in the channel.
- If someone deletes the message, a new one is posted.
- If you change the channel ID, a new message is posted in the new channel.

Tip: pin the message so it stays easy to find.

## Unraid

Unraid installs a published image plus a template, so there is a one-time publish step.

### 1. Publish the image (once)
1. Create a GitHub repo named `discord-disk-monitor` and push this folder to its `main` branch.
2. Replace every `wir3dal` with your GitHub username in `unraid/discord-disk-monitor.xml` and `Dockerfile`.
3. The included workflow (`.github/workflows/docker-publish.yml`) builds the image and publishes it to
   `ghcr.io/<you>/discord-disk-monitor:latest` on every push.
4. On GitHub, go to **Packages → discord-disk-monitor → Package settings** and set visibility to **Public**,
   so Unraid can pull it without logging in.

### 2. Install on Unraid
Copy the template to your flash drive, from the Unraid terminal:
```bash
wget -O /boot/config/plugins/dockerMan/templates-user/my-discord-disk-monitor.xml \
  https://raw.githubusercontent.com/wir3dal/discord-disk-monitor/main/unraid/discord-disk-monitor.xml
```
Then open **Docker → Add Container**, choose **discord-disk-monitor** from the Template list, fill in the
bot token and channel ID, and click **Apply**.

### Choosing drives on Unraid
Each path mapped under `/drives/` is reported as one drive, named after its folder.
The template maps two by default:

| Name in Discord | Host path | Container path |
|---|---|---|
| Array | `/mnt/user` | `/drives/Array` |
| Cache | `/mnt/cache` | `/drives/Cache` |

To add more, click **Add another Path, Port, Variable…**, choose **Path**, and set access to **Read Only**, e.g.
`/mnt/disk1` → `/drives/Disk 1`, or a second pool `/mnt/fast` → `/drives/Fast Pool`.
Delete **Cache** if you don't have a pool named `cache`.

If `config.yml` exists in appdata with a `drives:` list, it is used instead of auto-discovery.

### Getting it into Community Applications (optional)
To make it searchable in the Apps tab, put the template in a public GitHub repo with a
`ca_profile.xml` and submit that repo through the Community Applications support thread on the
Unraid forums.

## Environment variables
| Var | Default | |
|---|---|---|
| `DISCORD_BOT_TOKEN` | required | Bot token |
| `DISCORD_CHANNEL_ID` | required | Target channel |
| `REPORT_INTERVAL_SECONDS` | from config | Overrides `interval_seconds` |
| `DRY_RUN` | off | Print the report and exit |
| `RUN_ONCE` | off | Send or update once and exit (cron-style) |
| `WARN_PERCENT` / `CRITICAL_PERCENT` | 80 / 90 | Override thresholds |
| `UNITS` | binary | `binary` (TiB) or `decimal` (TB) |
| `REPORT_TITLE` | 💾 Disk Usage Report | Message title |
| `DRIVES_ROOT` | /drives | Folder scanned for drives when `config.yml` lists none |
| `PUID` / `PGID` | unset | Owner of `state.json` (Unraid: 99 / 100) |
| `LOG_LEVEL` | INFO | |
