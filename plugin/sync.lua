-- Copies new files from the server into /mnt/us/Library, keeping its folders.
-- Runs as its own process, so KOReader stays responsive. Each file is copied once: anything
-- deleted from the Kindle stays deleted, and files removed from the server stay on the Kindle.

local HOST = "@HOST@"
local AUTH = "Authorization: Bearer @KEY@"
local LIBRARY = "/mnt/us/Library"
local SEEN_FILE = "/mnt/us/koreader/settings/kindle_library_seen.lua"
local RESULT_FILE = "/tmp/kindle-library-sync.result"
local ATTEMPTS = 6        -- Wi-Fi can take a moment to come back after the Kindle wakes.
local WAIT_SECONDS = 5

local function quote(text)
    return "'" .. text:gsub("'", "'\\''") .. "'"
end

local function succeeded(...)
    local status = ...
    return status == 0 or status == true
end

local function run(command)
    return succeeded(os.execute(command))
end

local function read_feed()
    local process = io.popen("curl -fsS -H " .. quote(AUTH) .. " --connect-timeout 5 --max-time 30 " .. quote(HOST .. "/opds") .. " 2>/dev/null")
    if not process then return nil end
    local body = process:read("*a")
    process:close()
    return body and body:find("<feed", 1, true) and body or nil
end

local function url_decode(text)
    return (text:gsub("%%(%x%x)", function(hex) return string.char(tonumber(hex, 16)) end))
end

-- Turns a feed link into a path under Library, or nil if it points anywhere it shouldn't.
local function local_path(href)
    local relative = href:match("^/files/(.+)$")
    if not relative then return nil end
    local parts = {}
    for part in url_decode(relative):gmatch("[^/]+") do
        if part == "." or part == ".." or part:sub(1, 1) == "." then return nil end
        parts[#parts + 1] = part:gsub('[%c\\:*?"<>|]', "_")
    end
    if #parts == 0 then return nil end
    return LIBRARY .. "/" .. table.concat(parts, "/"), parts
end

local function read_seen()
    local ok, seen = pcall(dofile, SEEN_FILE)
    return ok and type(seen) == "table" and seen or {}
end

local function write_seen(seen)
    local keys = {}
    for key in pairs(seen) do keys[#keys + 1] = key end
    table.sort(keys)
    local temporary = SEEN_FILE .. ".new"
    local file = assert(io.open(temporary, "w"))
    file:write("return {\n")
    for _, key in ipairs(keys) do
        file:write(string.format("    [%q] = true,\n", key))
    end
    file:write("}\n")
    file:close()
    os.rename(temporary, SEEN_FILE)
end

local function file_size(path)
    local file = io.open(path, "rb")
    if not file then return nil end
    local size = file:seek("end")
    file:close()
    return size
end

local function download(href, path, parts, expected)
    local folder = LIBRARY
    for index = 1, #parts - 1 do folder = folder .. "/" .. parts[index] end
    local temporary = folder .. "/.partial-" .. os.time()
    if not run("mkdir -p " .. quote(folder)) then return false end
    local ok = run("curl -fsS -H " .. quote(AUTH) .. " --connect-timeout 5 --max-time 1800 -o " .. quote(temporary) .. " " .. quote(HOST .. href))
    if ok and (not expected or file_size(temporary) == expected) and os.rename(temporary, path) then
        return true
    end
    os.remove(temporary)
    return false
end

-- KOReader can start two syncs in a row, so add to a count it hasn't shown yet.
local function write_result(added, failed)
    local previous = io.open(RESULT_FILE, "r")
    if previous then
        added = added + (previous:read("*n") or 0)
        previous:close()
    end
    local temporary = RESULT_FILE .. ".new"
    local file = assert(io.open(temporary, "w"))
    file:write(string.format("%d %d\n", added, failed))
    file:close()
    os.rename(temporary, RESULT_FILE)
end

local body
for attempt = 1, ATTEMPTS do
    body = read_feed()
    if body then break end
    if attempt < ATTEMPTS then os.execute("sleep " .. WAIT_SECONDS) end
end
if not body then
    print(os.date(), "the library isn't reachable, so this Kindle is probably away from home")
    write_result(0, 0)
    return
end

local seen = read_seen()
local added, failed = 0, 0
for entry in body:gmatch("<entry>(.-)</entry>") do
    local href = entry:match('href="(/files/[^"]+)"')
    local expected = tonumber(entry:match('length="(%d+)"') or "")
    local path, parts
    if href then
        href = href:gsub("&amp;", "&")
        path, parts = local_path(href)
    end
    if path and not seen[href] then
        if file_size(path) then
            seen[href] = true
        elseif download(href, path, parts, expected) then
            seen[href] = true
            added = added + 1
            print(os.date(), "added", path)
        else
            failed = failed + 1
            print(os.date(), "failed", path)
        end
        write_seen(seen)
    end
end
print(os.date(), "added", added, "failed", failed)
write_result(added, failed)
