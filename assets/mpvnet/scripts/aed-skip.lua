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
-- Up next (up_next=no turns it off): when the ending starts -- or 15 s before
-- the end when the ending isn't known -- a card shows the next episode with a
-- frame from it. K plays it now (the card takes K from "Skip ending"; ending=auto
-- still skips the song); Esc hides it and stops at the end of this
-- one instead of going on. In the last 10 s it counts down to the next one.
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

-- Bottom right, above the seek bar (osc.lua's bar covered it), under the Up next card.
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
local THUMB_ID = 51                     -- thumbfast draws on 42
local card = mp.create_osd_overlay("ass-events")
local nxt = nil          -- {path, name, label, index (in the playlist) or nil}
local card_state = nil   -- nil, "shown", "dismissed"
local thumb = nil        -- {file, w, h} once the frame is made
local thumb_asked = false
local keep_open = nil    -- keep-open before Esc changed it
local THUMB_FILE = utils.join_path(os.getenv("TEMP") or os.getenv("TMP") or ".",
                                   "aed-upnext-" .. tostring(utils.getpid()) .. ".bgra")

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
        local label = "Episode " .. (n + 1)
        for i, item in ipairs(list) do
            if wanted(item.filename) then
                local p = full_path(item.filename)
                local _, base = utils.split_path(p)
                return {path = p, name = base, label = label, index = i - 1}
            end
        end
        for _, f in ipairs(utils.readdir(dir, "files") or {}) do
            local ext = f:match("%.([^%.]+)$")
            if ext and VIDEO[ext:lower()] and wanted(f) then
                return {path = utils.join_path(dir, f), name = f, label = label}
            end
        end
        return nil
    end
    -- Other names: whatever plays next in the playlist.
    local pos = mp.get_property_number("playlist-pos", -1)
    local item = list[pos + 2]
    if item then
        local p = full_path(item.filename)
        local _, base = utils.split_path(p)
        return {path = p, name = base, label = base:gsub("%.[^%.]+$", ""), index = pos + 1}
    end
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

local function rect(w, h)
    return string.format("m 0 0 l %d 0 l %d %d l 0 %d", w, w, h, h)
end

-- The seek-bar preview's size (thumbfast tells osc.lua; this listens too), so
-- the card's frame is the same size. Before it says, thumbfast's own default:
-- 200 px wide at 100 % display scaling.
local preview = nil
mp.register_script_message("thumbfast-info", function(json)
    local info = utils.parse_json(json or "")
    if type(info) == "table" and tonumber(info.width) and tonumber(info.width) > 0
            and tonumber(info.height) and tonumber(info.height) > 0 then
        preview = {w = math.floor(info.width), h = math.floor(info.height)}
    end
end)

local drawn = nil        -- what the card shows now, so time-pos ticks don't redraw it

local function hide_card()
    drawn = nil
    card:remove()
    mp.commandv("overlay-remove", tostring(THUMB_ID))
    mp.remove_key_binding("aed-next-play")
    mp.remove_key_binding("aed-next-hide")
end

local function render_card(remaining)
    local w = mp.get_property_number("osd-width", 0)
    local h = mp.get_property_number("osd-height", 0)
    if w <= 0 or h <= 0 then return end
    -- mpv's controls (osc.lua, bottombar): a square black box at boxalpha 80,
    -- white text in the OSD font, grey (999999) for the quieter parts, and the
    -- seek-bar preview's frame -- 2 units of white with a 1 px black edge. Sizes
    -- in the OSC's units: 720 to the window's height.
    local s = h / 720
    local pad = math.floor(10 * s)
    local small, big = math.floor(18 * s), math.floor(27 * s)
    local frame = math.max(1, math.floor(2 * s + 0.5))
    local tw = thumb and thumb.w or math.floor(200 * s)
    local th = thumb and thumb.h or 0
    local gap = th > 0 and math.floor(8 * s) or 0
    local cw = tw + 2 * (pad + frame)
    local text_h = math.floor(small * 1.25 + big * 1.25 + 4 * s + small * 1.25)
    local ch = pad + (th > 0 and th + 2 * frame or 0) + gap + text_h + pad
    local x0 = w - cw - math.floor(20 * s)       -- the preview's margin from the edge
    local y0 = h - ch - math.floor(113 * s)      -- above the controls and the "Skip" text
    local white, grey = "FFFFFF", "999999"
    -- The last 10 s count down in the heading; Esc then means "stay on this one".
    local ending = remaining <= 10
    local heading = ending and string.format("Up next  ·  in %d s", math.max(1, math.ceil(remaining)))
                    or "Up next"
    local keys = string.format("{\\1c&H%s&}K{\\1c&H%s&}  play now     {\\1c&H%s&}Esc{\\1c&H%s&}  %s",
                               white, grey, white, grey, ending and "stay" or "hide")
    local now = table.concat({w, h, thumb and 1 or 0, heading, keys}, "|")
    if now == drawn then return end
    drawn = now
    local ix, iy = x0 + pad + frame, y0 + pad + frame             -- the frame's picture
    local tx = x0 + pad
    local ty = y0 + pad + (th > 0 and th + 2 * frame or 0) + gap
    local base = "{\\an7\\blur0\\bord0\\shad0\\q2"
    local label = nxt.label:gsub("[{}\\]", "")
    if #label > 28 then                         -- a long file name: cut at a UTF-8 boundary
        local cut = 26
        while cut > 1 and label:byte(cut + 1) and label:byte(cut + 1) >= 0x80
                and label:byte(cut + 1) < 0xC0 do cut = cut - 1 end
        label = label:sub(1, cut) .. "…"
    end
    local events = {
        string.format("{\\an7\\pos(%d,%d)\\blur0\\bord0\\shad0\\1c&H000000&\\1a&H50&\\p1}%s{\\p0}",
                      x0, y0, rect(cw, ch)),
        string.format("%s\\pos(%d,%d)\\fs%d\\1c&H%s&}%s", base, tx, ty, small, grey, heading),
        string.format("%s\\pos(%d,%d)\\fs%d\\1c&H%s&}%s", base, tx,
                      ty + math.floor(small * 1.25), big, white, label),
        string.format("%s\\pos(%d,%d)\\fs%d}%s", base, tx,
                      ty + math.floor(small * 1.25 + big * 1.25 + 4 * s), small, keys),
    }
    if thumb then
        table.insert(events, 2, string.format(
            "{\\an7\\pos(%d,%d)\\blur0\\bord1\\shad0\\1c&HFFFFFF&\\3c&H000000&\\1a&H20&\\p1}%s{\\p0}",
            ix - frame, iy - frame, rect(tw + 2 * frame, th + 2 * frame)))
    end
    card.res_x, card.res_y = w, h
    card.data = table.concat(events, "\n")
    card:update()
    if thumb then
        mp.commandv("overlay-add", tostring(THUMB_ID), tostring(ix), tostring(iy),
                    thumb.file, "0", "bgra", tostring(thumb.w), tostring(thumb.h),
                    tostring(4 * thumb.w))
    end
end

local function make_thumb()
    if thumb_asked or not nxt then return end
    local w = mp.get_property_number("osd-width", 0)
    local h = mp.get_property_number("osd-height", 0)
    if w <= 0 or h <= 0 then return end         -- no window yet: the next tick asks again
    thumb_asked = true
    -- The seek-bar preview's size, so both look alike.
    local aspect = mp.get_property_number("video-params/aspect") or 16 / 9
    -- thumbfast first reports its 200 x 200 maximum, before it knows the video:
    -- a square size isn't the preview's yet.
    local tw = preview and preview.w ~= preview.h and math.max(preview.w, preview.h)
               or math.floor(200 * (mp.get_property_number("display-hidpi-scale") or 1) + 0.5)
    local th = math.floor(tw / aspect + 0.5)
    -- A frame after the next episode's opening when it's known, else a quarter in.
    local start = "25%"
    local entry = skip_data and skip_data.episodes and skip_data.episodes[nxt.name]
    if type(entry) == "table" and type(entry.op) == "table" and tonumber(entry.op[2]) then
        start = string.format("%.1f", entry.op[2] + 30)
    end
    local exe = mp.get_property_native("user-data/frontend/process-path") or "mpv"
    local args = {exe, "--no-config", "--msg-level=all=no", "--really-quiet", "--no-terminal",
                  "--load-scripts=no", "--osc=no", "--ytdl=no", "--no-sub", "--no-audio",
                  "--start=" .. start, "--frames=1", "--hr-seek=no",
                  "--vf=scale=" .. tw .. ":" .. th .. ",format=bgra",
                  "--ovc=rawvideo", "--of=rawvideo", "--o=" .. THUMB_FILE, "--", nxt.path}
    local wanted = nxt
    mp.msg.verbose("making the next episode's frame:", table.concat(args, " "))
    mp.command_native_async({name = "subprocess", args = args, playback_only = false,
                             capture_stdout = true, capture_stderr = true},
        function(ok, result)
            local info = utils.file_info(THUMB_FILE)
            mp.msg.verbose("next episode's frame:", ok, result and result.status,
                           result and result.error_string, info and info.size)
            if not ok or not result or result.status ~= 0 or nxt ~= wanted
                    or not info or info.size < tw * th * 4 then
                return
            end
            thumb = {file = THUMB_FILE, w = tw, h = th}
            if card_state == "shown" then
                render_card((mp.get_property_number("duration", 0))
                            - (mp.get_property_number("time-pos", 0)))
            end
        end)
end

local function play_next()
    queue_next()
    card_state = "dismissed"
    hide_card()
    mp.commandv("playlist-next", "force")
end

local function stay()
    card_state = "dismissed"
    hide_card()
    -- Stop at the end of this episode instead of going on (put back on the next file).
    if not keep_open then keep_open = mp.get_property("keep-open") end
    mp.set_property("keep-open", "always")
end

local looked = false     -- find_next ran for this file
local here = nil         -- the file playing

local function reset_next()
    hide_card()
    nxt, card_state, thumb, thumb_asked, looked, here = nil, nil, nil, false, false, nil
    if keep_open then
        mp.set_property("keep-open", keep_open)
        keep_open = nil
    end
end

local function next_trigger()
    if times.ed then return times.ed[1] end
    local duration = mp.get_property_number("duration")
    return duration and duration > 60 and duration - 15 or nil
end

local function tick_next(t)
    if not o.up_next or not here or card_state == "dismissed" then return end
    local start = next_trigger()
    local duration = mp.get_property_number("duration")
    if not start or not duration or t < start - 30 then return end
    -- Looked up late: mpv.net puts the folder in the playlist after the file opens.
    if not looked then
        looked = true
        nxt = find_next(here)
    end
    if not nxt then return end
    make_thumb()
    if t >= start - 0.3 and t < duration then
        if card_state ~= "shown" then
            card_state = "shown"
            queue_next()
            if prompt and prompt.kind == "ed" then clear() end     -- K is the card's now
            mp.add_forced_key_binding(KEY, "aed-next-play", play_next)
            mp.add_forced_key_binding("ESC", "aed-next-hide", stay)
        end
        render_card(duration - t)
    elseif card_state == "shown" then
        card_state = nil                        -- seeked back before the ending
        hide_card()
    end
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
        if inside and not handled[seg.kind] and seg.kind == "ed" and card_state == "shown" then
            -- The Up next card has K (play the next episode) in place of "Skip
            -- ending". auto still skips the song, without a K to go back.
            if mode("ed") == "auto" then
                skip(seg)
                undo = {["until"] = seg.stop + 5}
                show("Skipped the ending")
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
-- keep-open=always (or Esc) holds the last frame instead of going on: go on
-- unless Esc was pressed.
mp.observe_property("eof-reached", "bool", function(_, eof)
    if eof and card_state == "shown" and nxt then play_next() end
end)
mp.observe_property("osd-dimensions", "native", function()
    if card_state == "shown" then
        render_card((mp.get_property_number("duration", 0)) - (mp.get_property_number("time-pos", 0)))
    end
end)
mp.register_event("shutdown", function() os.remove(THUMB_FILE) end)
