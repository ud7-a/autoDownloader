-- Auto Episodes Downloader: skip an episode's opening / ending.
--
-- The app finds them from the audio (utils/intro_detect.py), or asks AniSkip
-- while a season has fewer than 3 episodes (utils/aniskip.py), and keeps the
-- times in a hidden .aed-skip.json beside the episodes; this reads the entry for the
-- file that's playing. What happens is set on the app's Video Player tab and
-- saved to script-opts/aed-skip.conf:
--   off   nothing
--   ask   "Skip opening  K" on screen for its first 10 seconds; K skips until
--         the song ends (default for openings -- a wrong guess is just a
--         prompt to ignore)
--   auto  skipped straight away; K within a few seconds goes back
-- Skipping goes to the end of the song, not of the file, so a scene after the
-- credits still plays. Seeking back into a segment never skips it again.
-- K is taken (forced) only while one of these shows; input.conf binds it to
-- "ignore" otherwise, or mpv.net's own K (open input.conf) would answer.
--
-- Seek bar: the opening and ending become chapters ("Opening", "Ending"...),
-- so they show as marks on the bar and their names over the preview. A
-- release's own named chapters stay; only missing or "Chapter 1"-style ones are
-- replaced. Shown whatever the skip settings are.
--
-- Next episode (up_next=no turns it off): when the ending starts -- or 15 s
-- before the end when the ending isn't known -- "Play next episode  K" shows
-- in place of "Skip ending", the same way: the text for 10 s, K until the
-- episode ends. ending=auto still skips the song first.
local utils = require "mp.utils"
local options = require "mp.options"

local o = {opening = "ask", ending = "off", prompt_seconds = 10, up_next = true}
options.read_options(o, "aed-skip")

local NAMES = {op = "opening", ed = "ending"}
local KEY = "k"

local segments = {}     -- {kind, start, stop}
local handled = {}      -- kind -> true once skipped (or gone back) in this file
local prompt = nil      -- segment K skips right now
local text_until = nil  -- its "Skip ..." text hides at this time-pos
local undo = nil        -- {seg, until} after an automatic skip
local overlay = mp.create_osd_overlay("ass-events")
local times = {}        -- kind -> {start, stop} from the file, whatever the modes
local skip_data = nil   -- the folder's .aed-skip.json

local function mode(kind) return kind == "op" and o.opening or o.ending end

local function read_json(path)
    local f = io.open(path, "rb")       -- mpv's io handles non-ASCII paths
    if not f then return nil end
    local text = f:read("*a")
    f:close()
    return utils.parse_json(text)
end

-- Bottom right, above the seek bar (osc.lua's bar covered it).
local function show(text)
    local w = mp.get_property_number("osd-width", 0)
    local h = mp.get_property_number("osd-height", 0)
    if w <= 0 or h <= 0 then w, h = 1920, 1080 end
    local k = h / 1080
    overlay.res_x, overlay.res_y = w, h
    overlay.data = string.format("{\\an3\\pos(%d,%d)\\fs%d\\bord%d\\shad0\\1c&HFFFFFF&\\3c&H202020&}",
                                 w - math.floor(48 * k), h - math.floor(110 * k),
                                 math.floor(45 * k), math.max(1, math.floor(3 * k))) .. text
    overlay:update()
end

local function hide()
    overlay:remove()
    mp.remove_key_binding("aed-skip")
end

local function clear()
    prompt, undo, text_until = nil, nil, nil
    hide()
end

local function seek(t)
    mp.commandv("seek", string.format("%.3f", t), "absolute+exact")
end

local function skip(seg)
    handled[seg.kind] = true
    clear()
    seek(seg.stop)
end

-- ------------------------------------------------------------ seek-bar marks

local function generic(title)
    title = (title or ""):gsub("^%s+", ""):gsub("%s+$", "")
    return title == "" or title:match("^[Cc]hapter[%s%d%.]*$") ~= nil or title:match("^%d+$") ~= nil
end

local function mark_chapters()
    if not times.op and not times.ed then return end
    if #(mp.get_property_native("edition-list") or {}) > 1 then return end
    for _, c in ipairs(mp.get_property_native("chapter-list") or {}) do
        if not generic(c.title) then return end         -- the release's own chapters stay
    end
    local duration = mp.get_property_number("duration") or math.huge
    local points = {{0, "Episode"}}
    if times.op then
        points[#points + 1] = {times.op[1], "Opening"}
        points[#points + 1] = {times.op[2], "Episode"}
    end
    if times.ed then
        points[#points + 1] = {times.ed[1], "Ending"}
        points[#points + 1] = {times.ed[2], "After the ending"}
    end
    table.sort(points, function(a, b) return a[1] < b[1] end)
    local list = {}
    for _, p in ipairs(points) do
        local t, title = math.max(0, p[1]), p[2]
        local last = list[#list]
        if t <= duration - 3 then
            if last and t - last.time < 3 then
                last.title = title                      -- nothing between the two
            else
                list[#list + 1] = {time = t, title = title}
            end
        end
    end
    mp.set_property_native("chapter-list", list)
end

-- ----------------------------------------------------------------- up next

local VIDEO = {mkv = true, mp4 = true, avi = true, webm = true, m4v = true, mov = true,
               ts = true, wmv = true, flv = true}
local NEXT_TEXT = "Play next episode  ▸  K"
local nxt = nil          -- {path, index (in the playlist) or nil}
local next_state = nil   -- nil, "shown" (K plays it), "done" (played, or none to play)
local next_text_until = nil
local here = nil         -- the file playing

local function full_path(p)
    return utils.join_path(mp.get_property("working-directory") or "", p)
end

-- "<Anime> Ep7.mkv" (the app's names) -> "<anime>", 7
local function episode_of(name)
    local stem = name:gsub("%.[^%.]+$", "")
    local prefix, n = stem:match("^(.-)%s*[Ee][Pp]%s*(%d+)$")
    if prefix then return prefix:lower(), tonumber(n) end
end

local function find_next(path)
    local dir, name = utils.split_path(path)
    local list = mp.get_property_native("playlist") or {}
    local prefix, n = episode_of(name)
    if prefix then
        local function wanted(file)
            local _, base = utils.split_path(file)
            local p, m = episode_of(base)
            return p == prefix and m == n + 1
        end
        for i, item in ipairs(list) do
            if wanted(item.filename) then return {path = full_path(item.filename), index = i - 1} end
        end
        for _, f in ipairs(utils.readdir(dir, "files") or {}) do
            local ext = f:match("%.([^%.]+)$")
            if ext and VIDEO[ext:lower()] and wanted(f) then
                return {path = utils.join_path(dir, f)}
            end
        end
        return nil
    end
    -- Other names: whatever plays next in the playlist.
    local pos = mp.get_property_number("playlist-pos", -1)
    local item = list[pos + 2]
    if item then return {path = full_path(item.filename), index = pos + 1} end
end

-- Put the next episode right after this one in the playlist, so mpv goes on to
-- it at the end (and K, or input.conf's Enter, can play it).
local function queue_next()
    if not nxt then return end
    local pos = mp.get_property_number("playlist-pos", 0)
    nxt.index = nil             -- mpv.net may have loaded the folder since
    for i, item in ipairs(mp.get_property_native("playlist") or {}) do
        if full_path(item.filename):lower() == nxt.path:lower() then nxt.index = i - 1 end
    end
    if not nxt.index then
        nxt.index = mp.get_property_number("playlist-count", 0)
        mp.commandv("loadfile", nxt.path, "append")
    end
    if nxt.index ~= pos + 1 and nxt.index ~= pos then
        mp.commandv("playlist-move", tostring(nxt.index), tostring(pos + 1))
    end
    nxt.index = pos + 1
end

local function hide_next()
    overlay:remove()
    mp.remove_key_binding("aed-next-play")
end

local function play_next()
    queue_next()
    next_state = "done"
    hide_next()
    mp.commandv("playlist-next", "force")
end

local function reset_next()
    if next_state == "shown" then hide_next() end
    nxt, next_state, next_text_until, here = nil, nil, nil, nil
end

local function next_trigger()
    if times.ed then return times.ed[1] end
    local duration = mp.get_property_number("duration")
    return duration and duration > 60 and duration - 15 or nil
end

-- Like "Skip opening": the text shows for 10 s, K works until the episode ends.
local function tick_next(t)
    if not o.up_next or not here or next_state == "done" then return end
    local start = next_trigger()
    if not start then return end
    if t < start - 0.3 then
        if next_state == "shown" then           -- seeked back before the ending
            next_state = nil
            hide_next()
        end
        return
    end
    if next_state == "shown" then
        if next_text_until and t >= next_text_until then
            next_text_until = nil
            overlay:remove()
        end
        return
    end
    -- Looked up now: mpv.net puts the folder in the playlist after the file opens.
    nxt = nxt or find_next(here)
    if not nxt then
        next_state = "done"
        return
    end
    next_state = "shown"
    queue_next()
    if prompt and prompt.kind == "ed" then clear() end     -- K plays the next one now
    next_text_until = t + o.prompt_seconds
    show(NEXT_TEXT)
    mp.add_forced_key_binding(KEY, "aed-next-play", play_next)
end

-- ------------------------------------------------------------------- skips

local function load()
    segments, handled, times, skip_data = {}, {}, {}, nil
    clear()
    reset_next()
    local path = mp.get_property("path")
    if not path or path:match("^%a[%w+.-]*://") then return end
    path = full_path(path)
    local dir, name = utils.split_path(path)
    here = path
    skip_data = read_json(utils.join_path(dir, ".aed-skip.json"))
    local entry = skip_data and skip_data.episodes and skip_data.episodes[name]
    if type(entry) ~= "table" then return end
    local info = utils.file_info(path)
    if not info or info.size ~= entry.size then return end   -- file replaced: stale
    for _, kind in ipairs({"op", "ed"}) do
        local s = entry[kind]
        if type(s) == "table" and tonumber(s[1]) and tonumber(s[2]) then
            times[kind] = {tonumber(s[1]), tonumber(s[2])}
            if mode(kind) ~= "off" then
                segments[#segments + 1] = {kind = kind, start = times[kind][1], stop = times[kind][2]}
            end
        end
    end
    mark_chapters()
end

local function tick(_, t)
    if t then tick_next(t) end
    if not t or #segments == 0 then return end
    if undo and t > undo["until"] then clear() end
    for _, seg in ipairs(segments) do
        local inside = t >= seg.start - 0.3 and t < seg.stop - 1
        if inside and not handled[seg.kind] and seg.kind == "ed" and next_state == "shown" then
            -- "Play next episode" has K in place of "Skip ending". auto still
            -- skips the song, without a K to go back.
            if mode("ed") == "auto" then
                skip(seg)                               -- clear() took the text away
                if next_text_until then show(NEXT_TEXT) end
            end
            return
        elseif inside and not handled[seg.kind] then
            if mode(seg.kind) == "auto" then
                skip(seg)
                undo = {seg = seg, ["until"] = seg.stop + 5}
                show("Skipped the " .. NAMES[seg.kind] .. "  ·  K to go back")
                mp.add_forced_key_binding(KEY, "aed-skip", function()
                    local back = undo and undo.seg
                    clear()
                    if back then seek(back.start) end
                end)
            else
                -- The text is shown briefly; K keeps working until the song ends.
                if prompt ~= seg then
                    prompt = seg
                    text_until = t + o.prompt_seconds
                    show("Skip " .. NAMES[seg.kind] .. "  ▸  K")
                    mp.add_forced_key_binding(KEY, "aed-skip", function()
                        if prompt then skip(prompt) end
                    end)
                elseif text_until and t >= text_until then
                    text_until = nil
                    overlay:remove()
                end
                return
            end
        end
    end
    if prompt then clear() end          -- the song ended, or a seek left it
end

mp.register_event("file-loaded", load)
mp.register_event("end-file", function() segments = {}; clear(); reset_next() end)
mp.observe_property("time-pos", "number", tick)
