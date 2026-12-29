# Kindle Bridge

Send a file, article link or note from your phone. A Python process on your computer keeps a library and turns articles and notes into EPUBs. Each Kindle pulls new items when KOReader opens, wakes or connects to home Wi-Fi. You can submit while away if the computer is online.

## What you need

- A Mac or Linux computer with Python 3.11+ and OpenSSH. Keep it awake while serving.
- A jailbroken Kindle with working SSH, KOReader under `/mnt/us/koreader`, its bundled `luajit`, and system `curl`. Open KOReader once to create its settings. Confirm SSH works and verify the host key before installing. Use an SSH config alias for custom ports or identities.
- A trusted home network where the Kindle can reach the computer. Reserve the computer's LAN IPv4 address in your router if possible.
- Optional Tailscale on the computer and sending devices for remote access. The Kindle only needs home Wi-Fi.

## First run

From the extracted project directory, replace both example addresses. LAN is the computer's address. KINDLE is the SSH destination for the reader.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
LAN=192.0.2.10
KINDLE=root@192.0.2.20
python bridge.py init
python bridge.py install --lan "$LAN" --ssh "$KINDLE"
cat ~/.kindle-bridge/sender
python bridge.py serve --lan "$LAN"
```

The installer copies three Lua files over SSH. It refuses to replace an unrelated `kindlelibrary.koplugin` folder. Repeat the install command for any other reader with its own SSH destination. SSH can be turned off afterward.

Open **http://127.0.0.1:8099/** on the computer. Enter the sender key printed above and send a short note. Watch the terminal for the result. Restart KOReader on Wi-Fi and look in **/mnt/us/Library/Documents**. Later, wake the reader to sync. If it stays empty, check the computer firewall allows TCP 8098 from the Kindle, confirm both devices can reach each other, and inspect `/tmp/kindle-library-sync.log` on the reader.

Stop with Ctrl+C. To restart, activate the environment, set LAN and run the serve command again. A process manager can run the same command with absolute paths to the virtual environment's Python and bridge.py. Use one instance. If the computer address or catalog port changes, reinstall the plugin on each Kindle. Set `--port` on both commands for the catalog and `--send-port` on serve for submissions.

## Send from a phone or another app

In another terminal on the computer, check existing routes first. If the default HTTPS route is free, run the second command. See the [Tailscale Serve guide](https://tailscale.com/docs/reference/tailscale-cli/serve) for other port options.

```sh
tailscale serve status
tailscale serve --bg http://127.0.0.1:8099
```

Open the HTTPS URL printed by Serve on your phone, enter the sender key and bookmark it. Keep access restricted to your own devices. Avoid public Funnel, public proxies and router port forwarding.

For integrations, replace the example server URL with that same HTTPS origin. POST one form field named `url`, `text` or `file`. Use the bearer header or a form field named `key`.

```sh
SERVER=https://example.invalid
curl -fS -H "Authorization: Bearer $(cat ~/.kindle-bridge/sender)" \
  -F 'text=Remember to read this later' "$SERVER/api/kindle/share"
```

HTTP 202 confirms queuing. Completion and errors appear in the computer terminal. If interrupted, resubmit unfinished items. Supported files include PDF, EPUB, MOBI, TXT, CBZ and saved HTML. Files are limited to 1 GiB. Short articles, login pages and dynamic sites may fail extraction. Paste their text instead.

On iPhone, create a Shortcut that receives share-sheet input and uses **Get Contents of URL** with POST, Form, your sender key as `key`, and Shortcut Input as `text` for links or notes. For PDFs use a File field named `file`. An optional generator builds an unsigned multi-format shortcut for signing on a Mac. It embeds your sender key, so keep both outputs private.

```sh
python make_shortcut.py "$SERVER" unsigned.shortcut
shortcuts sign --mode people-who-know-me --input unsigned.shortcut --output Send.shortcut
```

## Library and privacy

- Copy files into `~/.kindle-bridge/library/` or run `python kindle.py add /path/to/book.epub`. Run `python kindle.py list` to see recent additions. The CLI also accepts article URLs and Markdown via `python kindle.py add-text --title "Notes" < notes.md`.
- Each Kindle remembers downloaded paths independently. Deletions stay local. Use a fresh filename to resend a deleted item. To uninstall, close KOReader and remove only `/mnt/us/koreader/plugins/kindlelibrary.koplugin`. Books and sync history remain.
- Set `BRIDGE_HOME` to a dedicated private directory outside the repository to move keys, library, logs and work files. Use the same setting for every command. Keep the default directory private too. To rotate a key, stop the server, move its key file away, run init and restart. Update sender clients or reinstall readers as appropriate.
- Only the submission service listens on loopback. The read-only catalog uses a separate key and **unencrypted HTTP** on the selected LAN address. Anyone able to monitor that traffic could read books and capture the reader key. Use a trusted network. The sender can cause the computer to fetch URLs including internal resources. Keep the sender key private and submit trusted links and documents only.
- Optional English YouTube transcription runs locally using `uvx` (yt-dlp), Node.js, FFmpeg and the Whisper CLI on PATH. `BRIDGE_WHISPER` defaults to `base`, `BRIDGE_DEVICE` to `cpu`. Check the YouTube folder for completed EPUBs and `work/*/job.log` for failures. Old job directories may be cleaned after 14 days.
- Run `python test_bridge.py` for a local smoke test using a disposable library.

## Optional AI summaries

Full transfers make no LLM calls. To send a summary instead, configure a local or cloud server that accepts [OpenAI-compatible Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create). Set these variables in the process environment before starting Bridge or running a CLI command.

```sh
export BRIDGE_LLM_BASE_URL=http://127.0.0.1:11434/v1
export BRIDGE_LLM_MODEL=your-model-id
# Only for endpoints requiring a bearer token, supplied by your environment
export BRIDGE_LLM_API_KEY="${MY_PROVIDER_KEY:-}"
python bridge.py serve --lan "$LAN"
```

Replace the example URL and model with your server's settings. Use HTTPS for remote providers. The server appends `/chat/completions` unless already present. It sends only `model` and `messages` in a non-streaming JSON POST and reads `choices[0].message.content`. There is no default provider or fallback. Keep keys outside Git and off the phone.

- **Browser** — check **Send an AI summary only** for that item.
- **API** — include `-F 'summarize=true'` in the curl example above.
- **CLI** — run `python kindle.py add --summarize book.pdf` or `python kindle.py add-text --summarize --title Notes < notes.md`.
- **iPhone** — add a text form field named `summarize` with value `true`, or generate a separate shortcut with `python make_shortcut.py --summarize "$SERVER" summary.shortcut` and sign it as above.

Summary mode accepts pasted text, articles, saved HTML articles, UTF-8 TXT and Markdown files, text-based PDFs, readable EPUBs and locally transcribed YouTube videos. Image-only scans need OCR first. Full video transfers save the local transcript.

The selected endpoint receives the extracted text. Long items use multiple requests for section notes and a final synthesis. Adjust `BRIDGE_LLM_CHARS` (default 10000 characters per section, minimum 1000) for your context window. Cloud services may retain content or charge per call. Only enable this for senders you trust.

The library receives a labeled summary EPUB. A failed summary never silently files the full item. Files and URLs track summaries separately from full copies, so you can still send the original later. Check the computer log for processing errors.
