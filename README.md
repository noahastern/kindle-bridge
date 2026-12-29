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

Using an iPhone? [Set up both share-sheet shortcuts](#set-up-both-iphone-shortcuts).

For integrations, replace the example server URL with that same HTTPS origin. POST one form field named `url`, `text` or `file`. Use the bearer header or a form field named `key`.

```sh
SERVER=https://example.invalid
curl -fS -H "Authorization: Bearer $(cat ~/.kindle-bridge/sender)" \
  -F 'text=Remember to read this later' "$SERVER/api/kindle/share"
```

HTTP 202 confirms queuing. Completion and errors appear in the computer terminal. If interrupted, resubmit unfinished items. Supported files include PDF, EPUB, MOBI, TXT, CBZ and saved HTML. Files are limited to 1 GiB. Short articles, login pages and dynamic sites may fail extraction. Paste their text instead.

## Set up both iPhone shortcuts

After setup, tap **Share** in Safari or another app and choose one action per item.

| Shortcut | What arrives on the Kindle |
| --- | --- |
| **Send to Kindle** | The full item. No LLM call. |
| **Summarize for Kindle** | A summary EPUB only. The configured model receives the extracted text. |

### Before you start

1. Finish [Tailscale setup](#send-from-a-phone-or-another-app). Connect the iPhone to Tailscale and open the computer’s Serve HTTPS URL in Safari. Keep Bridge running.
2. Follow [Optional AI summaries](#optional-ai-summaries) on the computer. If Bridge is already running, stop it with Ctrl+C before restarting it with the model settings. Try a note in Safari with **Send an AI summary only** checked.
3. Have the sender key ready. On the computer, run `cat "${BRIDGE_HOME:-$HOME/.kindle-bridge}/sender"`. Keep this key and your shortcuts private. The model provider’s API key stays on the computer.

Choose **one** setup method. Method A works with a Linux or Mac server. Method B adds automatic file handling and requires a Mac for signing.

### Method A — Build both on the iPhone

**Create Send to Kindle for links and text**

1. Open **Shortcuts**, tap **+**, then tap the shortcut name and choose **Rename**. Enter **Send to Kindle**.
2. Open **Details** (ⓘ), turn on **Show in Share Sheet**, and return to the editor. Tap the input types in the new **Receive** row and select **URLs** and **Text**.
3. Search for the **URL** action and add it. Paste your Serve HTTPS URL with `/api/kindle/share` appended once. For example, replace the host in `https://example.invalid/api/kindle/share` with your own.
4. Add **Get Contents of URL**. Its URL should be the output of the URL action. Expand the action, set **Method** to **POST**, then **Request Body** to **Form**.
5. Tap **Add New Field** twice, choosing **Text** each time. Fill in these rows.

   | Field name | Value |
   | --- | --- |
   | `key` | Paste the sender key from the computer. |
   | `text` | Tap the value, choose **Select Variable**, and select **Shortcut Input** from the Receive row. This should be a variable chip, not typed words. |

6. Optionally add **Show Result** after the request to see the server reply. Save the shortcut and return to the shortcuts list.

**Duplicate it for Summarize for Kindle**

1. Touch and hold **Send to Kindle**, then tap **Duplicate**. Open the copy with **…** and rename it **Summarize for Kindle**.
2. Expand **Get Contents of URL** in the copy. Keep the same endpoint and both existing fields. Add one more **Text** field named `summarize` with the literal value `true`.
3. Check that **Show in Share Sheet** is on and save. The original shortcut should still have just `key` and `text`.

For file-only shortcuts, select **Files** and **PDFs** as the input types and replace the `text` row with a **File** field named `file` using **Shortcut Input**. Keep `key` and the summary setting unchanged. To handle links, notes and files in the same two shortcuts, use Method B.

### Method B — Generate both and sign on a Mac

Run this in the project folder on the Bridge computer after activating the virtual environment. Replace the example with your Serve origin, without the API path. Use a fresh output directory each time.

```sh
SERVER=https://example.invalid
OUT=$(mktemp -d)
python make_shortcut.py "$SERVER" "$OUT/full-unsigned.shortcut"
python make_shortcut.py --summarize "$SERVER" "$OUT/summary-unsigned.shortcut"
echo "$OUT"
```

Both files contain your sender key. [Apple receives a copy during signing](https://support.apple.com/guide/shortcuts-mac/apd455c82f02/mac). If you prefer to skip signing, use Method A.

1. If you generated the files on Linux, privately transfer both unsigned files to a folder on your Mac. In Terminal, change into that folder. If you generated them on the Mac, run `cd "$OUT"` in the same terminal.
2. Run both signing commands on the Mac.

   ```sh
   shortcuts sign --mode people-who-know-me --input full-unsigned.shortcut --output "Send to Kindle.shortcut"
   shortcuts sign --mode people-who-know-me --input summary-unsigned.shortcut --output "Summarize for Kindle.shortcut"
   open .
   ```

3. AirDrop the two **signed** files to your own iPhone. Open each file, review the actions and tap **Add Shortcut**. If a file lands in Files, tap it there to start the import.
4. In Shortcuts, open each shortcut with **…** and check **Details → Show in Share Sheet**. Keep the files private and remove temporary copies when finished.

### Test both shortcuts

1. With Tailscale connected, open a public article in Safari. Tap **Share**, scroll down to the actions and choose **Send to Kindle**. Allow the connection if prompted and the host matches your Serve URL.
2. Share the same article again and choose **Summarize for Kindle**. The server tracks the two versions separately. A reply with `ok: true` means the item was queued.
3. Watch the computer terminal for completion. Wake KOReader on home Wi-Fi and look in **Library → Articles** for the full article and a second EPUB labeled **Summary**.

If an action is missing, check [Show in Share Sheet and accepted input types](https://support.apple.com/guide/shortcuts/apd163eb9f95/ios). Try sharing a copied URL as text. If both fail, reopen the Serve URL in Safari and check the endpoint and sender key. If only summaries fail, check the third form field and the model settings in the running server.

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
- **iPhone** — follow [Set up both iPhone shortcuts](#set-up-both-iphone-shortcuts).

Summary mode accepts pasted text, articles, saved HTML articles, UTF-8 TXT and Markdown files, text-based PDFs, readable EPUBs and locally transcribed YouTube videos. Image-only scans need OCR first. Full video transfers save the local transcript.

The selected endpoint receives the extracted text. Long items use multiple requests for section notes and a final synthesis. Adjust `BRIDGE_LLM_CHARS` (default 10000 characters per section, minimum 1000) for your context window. Cloud services may retain content or charge per call. Only enable this for senders you trust.

The library receives a labeled summary EPUB. A failed summary never silently files the full item. Files and URLs track summaries separately from full copies, so you can still send the original later. Check the computer log for processing errors.
