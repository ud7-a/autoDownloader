-- Auto Episodes Downloader: play with Arabic subtitles when there are some.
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
local options = require "mp.options"
local utils = require "mp.utils"

local o = {arabic = true}
options.read_options(o, "aed-subs")

local CODES = {ar = true, ara = true, arb = true}
local FOLDER = "Subtitles"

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

mp.register_event("file-loaded", choose)
