-- Auto Episodes Downloader: play with Arabic subtitles when there are some, in
-- the subtitle style chosen in the app's Video Player tab.
--
-- Torrent releases carry several subtitle tracks and mark one as the default --
-- Erai-raws' Crunchyroll releases mark English, with Arabic further down
-- (CR_Arabic), so mpv picked English. Torrent episodes without an Arabic track
-- get a file instead, in a "Subtitles" folder inside the anime's folder
-- ("Subtitles/<video name>.ar.ass", utils/arabic_subs.py); mpv doesn't look
-- there on its own, so this loads it as the video opens.
--
-- When a file is opened and its chosen subtitle isn't Arabic, this switches to
-- the Arabic one: a track whose language is ar / ara / arb, or whose name says
-- Arabic. Only once, as the file opens; choosing another track by hand stays.
-- Files with the subtitles in the picture (the sites' episodes) have no tracks
-- and are left alone. Installed by the app with its other scripts; turn the
-- switching off with arabic=no in script-opts/aed-subs.conf.
--
-- Subtitle style (utils/sub_style.py writes it to the same file, custom=yes):
-- plain subtitles get it through mpv's sub-* options; ASS subtitles keep their
-- line positions and get the font, colours and outline swapped inside each
-- style (sub-ass-style-overrides). ASS sizes are in the script's own units
-- (PlayResY lines high), so outline and shadow are converted from mpv's
-- 720-line units per track. The file is read again for every video, so a
-- change in the app applies to the next one even while mpv.net stays open.
local options = require "mp.options"
local utils = require "mp.utils"

local o = {arabic = true, japanese = true, custom = false, font = "", scale = 100, bold = false,
           color = "#FFFFFF", opacity = 100, look = "outline", edge_color = "#000000",
           outline = 2.6, shadow = 2.0, box_color = "#000000", box_opacity = 60}
options.read_options(o, "aed-subs")

-- Arabic subtitle files that aren't UTF-8 (the old Windows Arabic encoding):
-- mpv's guess read short ones as Cyrillic ("نعم" as "дЪг"). Set before any file
-- loads, and only over mpv's own "auto", so a codepage set by hand stays. UTF-8
-- files are still read as UTF-8. (mpv.conf says the same once shaders are applied.)
if (mp.get_property("sub-codepage") or "auto") == "auto" then
    mp.set_property("sub-codepage", "cp1256")
end

local CODES = {ar = true, ara = true, arb = true}
local JAPANESE = {ja = true, jpn = true, jp = true}
local FOLDER = "Subtitles"

-- What mpv.conf set, put back when the style is turned off.
local STYLE_PROPS = {"sub-font", "sub-bold", "sub-color", "sub-border-color", "sub-border-size",
                     "sub-shadow-offset", "sub-shadow-color", "sub-back-color", "sub-border-style",
                     "sub-scale", "sub-ass-style-overrides", "sub-ass-override"}
local original = {}
for _, p in ipairs(STYLE_PROPS) do original[p] = mp.get_property(p) end
local applied = false

local function is_arabic(t)
    if CODES[(t.lang or ""):lower()] then return true end
    return (t.title or ""):lower():find("arab", 1, true) ~= nil
end

local function load_file()
    local path = mp.get_property("path") or ""
    if path == "" or path:find("://", 1, true) then return end
    local dir, name = utils.split_path(path)
    local base = name:gsub("%.[^%.]+$", "")
    for _, ext in ipairs({".ass", ".srt"}) do
        local sub = utils.join_path(utils.join_path(dir, FOLDER), base .. ".ar" .. ext)
        if utils.file_info(sub) then
            for _, t in ipairs(mp.get_property_native("track-list") or {}) do
                if t.type == "sub" and t["external-filename"] == sub then return end
            end
            mp.commandv("sub-add", sub, "auto", "Arabic", "ar")
            return
        end
    end
end

-- Dual-audio releases (Japanese + an English dub) don't all put Japanese
-- first: switch to the Japanese track as the file opens. A dub-only file has
-- none and is left alone. japanese=no in script-opts/aed-subs.conf turns it off.
local function is_japanese(t)
    if JAPANESE[(t.lang or ""):lower()] then return true end
    return (t.title or ""):lower():find("japanese", 1, true) ~= nil
end

local function choose_audio()
    if not o.japanese then return end
    local first
    for _, t in ipairs(mp.get_property_native("track-list") or {}) do
        if t.type == "audio" then
            if t.selected and is_japanese(t) then return end     -- already Japanese
            if not first and is_japanese(t) then first = t end
        end
    end
    if first then
        mp.set_property_number("aid", first.id)
    end
end

local function choose()
    load_file()
    if not o.arabic then return end
    local first
    for _, t in ipairs(mp.get_property_native("track-list") or {}) do
        if t.type == "sub" then
            if t.selected and is_arabic(t) then return end    -- already Arabic
            if not first and is_arabic(t) then first = t end
        end
    end
    if first then
        mp.set_property_number("sid", first.id)
    end
end

-- "#RRGGBB" + opacity % -> "&HAABBGGRR" (ASS: 00 is opaque) / "#AARRGGBB" (mpv: FF is).
local function rgb(c)
    local r, g, b = (c or ""):match("^#(%x%x)(%x%x)(%x%x)$")
    return (r or "FF"):upper(), (g or "FF"):upper(), (b or "FF"):upper()
end
local function alpha(percent)
    return math.floor(255 * math.max(0, math.min(100, percent or 100)) / 100 + 0.5)
end
local function ass_colour(c, percent)
    local r, g, b = rgb(c)
    return string.format("&H%02X%s%s%s", 255 - alpha(percent), b, g, r)
end
local function mpv_colour(c, percent)
    local r, g, b = rgb(c)
    return string.format("#%02X%s%s%s", alpha(percent), r, g, b)
end

local function play_res_y()
    local extradata = mp.get_property("sub-ass-extradata") or ""
    return tonumber(extradata:match("PlayResY:%s*(%d+)")) or 288     -- libass's default
end

local function restore()
    if not applied then return end
    for _, p in ipairs(STYLE_PROPS) do
        if original[p] then mp.set_property(p, original[p]) end
    end
    applied = false
end

local function apply_style()
    if not o.custom then return restore() end
    local k = play_res_y() / 720
    local function n(x) return string.format("%.2f", x) end
    local ass = {}
    local font = (o.font or ""):gsub("[,=]", "")
    if font ~= "" then
        ass[#ass + 1] = "Fontname=" .. font
        mp.set_property("sub-font", font)
    elseif original["sub-font"] then
        mp.set_property("sub-font", original["sub-font"])
    end
    if o.bold then ass[#ass + 1] = "Bold=-1" end
    mp.set_property_bool("sub-bold", o.bold)
    ass[#ass + 1] = "PrimaryColour=" .. ass_colour(o.color, o.opacity)
    mp.set_property("sub-color", mpv_colour(o.color, o.opacity))
    if o.look == "box" then
        local back = ass_colour(o.box_color, o.box_opacity)
        -- libass's background box (BorderStyle 4) is drawn in BackColour.
        ass[#ass + 1] = "BorderStyle=4"
        ass[#ass + 1] = "BackColour=" .. back
        ass[#ass + 1] = "OutlineColour=" .. back
        ass[#ass + 1] = "Outline=" .. n(2 * k)
        ass[#ass + 1] = "Shadow=0"
        mp.set_property("sub-border-style", "background-box")
        mp.set_property("sub-back-color", mpv_colour(o.box_color, o.box_opacity))
        mp.set_property_number("sub-border-size", 2)
        mp.set_property_number("sub-shadow-offset", 0)
    elseif o.look == "shadow" then
        ass[#ass + 1] = "BorderStyle=1"
        ass[#ass + 1] = "Outline=0"
        ass[#ass + 1] = "Shadow=" .. n(o.shadow * k)
        ass[#ass + 1] = "BackColour=" .. ass_colour(o.edge_color, 100)
        mp.set_property("sub-border-style", "outline-and-shadow")
        mp.set_property_number("sub-border-size", 0)
        mp.set_property_number("sub-shadow-offset", o.shadow)
        mp.set_property("sub-shadow-color", mpv_colour(o.edge_color, 100))
    else
        ass[#ass + 1] = "BorderStyle=1"
        ass[#ass + 1] = "Outline=" .. n(o.outline * k)
        ass[#ass + 1] = "OutlineColour=" .. ass_colour(o.edge_color, 100)
        ass[#ass + 1] = "Shadow=0"
        mp.set_property("sub-border-style", "outline-and-shadow")
        mp.set_property_number("sub-border-size", o.outline)
        mp.set_property("sub-border-color", mpv_colour(o.edge_color, 100))
        mp.set_property_number("sub-shadow-offset", 0)
    end
    mp.set_property("sub-ass-style-overrides", table.concat(ass, ","))
    mp.set_property("sub-ass-override", "scale")      -- "scale" applies sub-scale to ASS too
    mp.set_property_number("sub-scale", (o.scale or 100) / 100)
    applied = true
end

mp.register_event("file-loaded", function()
    options.read_options(o, "aed-subs")               -- the app may have changed it since
    choose_audio()
    choose()
    apply_style()
end)
-- Another subtitle track (its own PlayResY): convert the outline again.
mp.observe_property("sub-ass-extradata", "string", function()
    if o.custom then apply_style() end
end)
