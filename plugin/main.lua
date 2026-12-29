-- Keeps /mnt/us/Library up to date with the Kindle library on the server. A sync starts when
-- KOReader opens, when the Kindle wakes, and when Wi-Fi connects. The copying happens in sync.lua,
-- a separate process, so reading is never held up. To remove this, delete the plugin's folder.

local InfoMessage = require("ui/widget/infomessage")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local logger = require("logger")

local SCRIPT = "/mnt/us/koreader/plugins/kindlelibrary.koplugin/sync.lua"
local PID_FILE = "/tmp/kindle-library-sync.pid"
local RESULT_FILE = "/tmp/kindle-library-sync.result"
local LOG_FILE = "/tmp/kindle-library-sync.log"
local POLL_SECONDS = 5
local MAX_POLLS = 400

-- KOReader reloads this file each time it switches between the file browser and a book.
local state = package.loaded["kindlelibrary_state"] or {}
package.loaded["kindlelibrary_state"] = state

local function refreshFileBrowser()
    local FileManager = require("apps/filemanager/filemanager")
    if FileManager.instance and FileManager.instance.file_chooser then
        FileManager.instance.file_chooser:refreshPath()
    end
end

local function checkResult(polls)
    local file = io.open(RESULT_FILE, "r")
    if not file then
        if polls < MAX_POLLS then
            UIManager:scheduleIn(POLL_SECONDS, checkResult, polls + 1)
        else
            state.polling = false
        end
        return
    end
    local added, failed = file:read("*n", "*n")
    file:close()
    os.remove(RESULT_FILE)
    state.polling = false
    added, failed = added or 0, failed or 0
    logger.info("Kindle library sync finished:", added, "added,", failed, "failed")
    if added > 0 then
        refreshFileBrowser()
        UIManager:show(InfoMessage:new{
            text = added == 1 and "1 new item in your Library" or (added .. " new items in your Library"),
            timeout = 3,
        })
    elseif failed > 0 then
        UIManager:show(InfoMessage:new{
            text = "Some Library items couldn't download. They'll be tried again next time.",
            timeout = 3,
        })
    end
end

local function startSync()
    -- Children must not inherit KOReader's bundled libraries, or the system's curl may not start.
    local command = string.format(
        "( if [ -e %s ] && kill -0 $(cat %s) 2>/dev/null; then exit 0; fi; "
        .. "cd /mnt/us/koreader; "
        .. "LD_LIBRARY_PATH= sh -c 'echo $$ > %s; exec ./luajit %s' >> %s 2>&1 & )",
        PID_FILE, PID_FILE, PID_FILE, SCRIPT, LOG_FILE)
    os.execute(command)
    if not state.polling then
        state.polling = true
        UIManager:scheduleIn(POLL_SECONDS, checkResult, 0)
    end
end

local KindleLibrary = WidgetContainer:extend{
    name = "kindlelibrary",
    is_doc_only = false,
}

function KindleLibrary:init()
    if not state.started then
        state.started = true
        UIManager:scheduleIn(3, startSync)
    end
end

function KindleLibrary:onResume()
    UIManager:scheduleIn(5, startSync)
end

function KindleLibrary:onNetworkConnected()
    UIManager:scheduleIn(1, startSync)
end

return KindleLibrary
