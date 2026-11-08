-- Auto Episodes Downloader: play with Arabic subtitles when the file has them.
--
-- Torrent releases carry several subtitle tracks and mark one as the default --
-- Erai-raws' Crunchyroll releases mark English, with Arabic further down
-- (CR_Arabic), so mpv picked English. Torrent episodes without an Arabic track
-- get one beside the video instead ("<name>.ar.ass", utils/arabic_subs.py).
--
-- When a file is opened and its chosen subtitle isn't Arabic, this switches to
-- the Arabic one: a track whose language is ar / ara / arb, or whose name says
-- Arabic. Only once, as the file opens; choosing another track by hand stays.
-- Files with the subtitles in the picture (the sites' episodes) have no tracks
-- and are left alone. Installed by the app with its other scripts; turn it off
-- with arabic=no in script-opts/aed-subs.conf.
local options = require "mp.options"

local o = {arabic = true}
options.read_options(o, "aed-subs")

local CODES = {ar = true, ara = true, arb = true}

local function is_arabic(t)
    if CODES[(t.lang or ""):lower()] then return true end
    return (t.title or ""):lower():find("arab", 1, true) ~= nil
end

local function choose()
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
