# Changelog

What changed in each release. The section for a version is what appears on its
GitHub release page.

Add new entries under **Unreleased**. Under each `###` heading, an
`<!-- app: ... -->` line is the short version the app's "What's new" window shows
(hidden on the release page). Two more hidden lines say where the window has it:
`<!-- page: 1 Title -->` gives a main feature its own page (the number is its
place; it also needs a `<!-- picture: name.jpg -->`, 1350 x 450, from
`assets/whats_new`), and `<!-- also: Group: One short line. -->` puts a line on the
last page. At most five pages and twelve lines are shown; a feature with neither is
in the window's full notes. The manually dispatched Release workflow
stamps that section with the release version. For a manual tag release, run
`python tools/release_notes.py --stamp X.Y.Z` before committing and tagging.
See [the release guide](docs/RELEASING.md).

## Unreleased

## 6.0.1 — 2026-12-23

### 🧲 Several torrent episodes at once
<!-- app: Up to 3 episodes download from torrents at the same time. -->
<!-- also: Downloads: Up to 3 episodes download from torrents at the same time. -->
<!-- also: Downloads: An episode's release can be changed while it downloads. -->
- Up to 3 episodes download from torrents at the same time. They came one after
  the other before. **Settings > Downloads > Downloads at once** changes the
  number, 1 to 6, when it isn't set to use your connection speed.
- Episodes from the same season pack download together as one torrent, and each
  one is ready to watch as soon as it is complete.
- One episode can be paused or cancelled while the others go on.
- Not happy with the release an episode is downloading from? The two arrows on
  its line in Active Tasks open the release list to choose another. Only that
  episode changes: it pauses while you choose, then starts again from the new
  release.
- Fixed: pausing a torrent before it had received anything could make the app
  drop it and look for another release.

### 🐢 No more waiting for slow releases
<!-- app: A release that downloads at under a quarter of your usual speed gives way to a faster one. -->
<!-- also: Downloads: A slow release gives way to a faster one after half a minute. -->
<!-- also: Downloads: The release list rates each release's quality and speed. -->
- The app learns how fast torrents usually come on your internet connection. A
  release that comes at under a quarter of that for 30 seconds gives way to
  another one at the same resolution. If that one is slower still, the first goes
  on from where it was.
- Each internet connection has its own usual speed, so a phone's hotspot isn't
  compared with the one at home.
- A release you chose yourself is never changed without asking: a message says
  it is slow, with a **Switch** button.
- The release list says what each release is like: "Best quality, fast", "Best
  quality, slow", "Good quality, fast" and so on.
- Releases that would probably be slow are no longer chosen when there is a
  faster one.

### 📚 In the Library from the start
<!-- app: A show is in the Library as soon as its download starts, and each episode can be watched when it arrives. -->
<!-- also: Library and Search: A show is in the Library as soon as its download starts. -->
- A show you download is in the Library as soon as its download starts, marked
  "Downloading", with each episode ready to watch when it arrives. It was only
  added after the whole download had finished.

### ⚡ Smoother downloads
<!-- app: Downloading no longer keeps the drive at 100%, and a torrent that goes quiet looks for other people instead of starting over. -->
<!-- also: Downloads: The drive no longer goes to 100%, and a torrent that goes quiet carries on where it was. -->
- Fixed: the drive went to 100% and the PC lagged while downloading. Windows
  filled each new file with zeros before the episode itself was written, and with
  a season's torrent the file of the episode before it too.
- A torrent that stops getting data partway is started again to find other
  people sharing it, and keeps what it has. It was dropped after a minute, and
  another release began from zero.

### 🔄 Updates on a busy PC
<!-- also: Updates: A good update is no longer turned down when the PC is busy. -->
- Fixed: when the PC was very busy, the setup could take a new version for one
  that doesn't start, and keep or put back the old one.

## 6.0.0 — 2026-12-23

### 🎬 Watch order, with films and specials
<!-- app: See where seasons, films and specials fit into the story. -->
<!-- page: 3 Find the right watch order -->
<!-- picture: watch-order.jpg -->
- **Watch order** in a show's "…" menu, in the Library and the Watchlist, lists
  its seasons, films and specials in order. Each has its button: Watch,
  Continue or Download.
- Watched a season before the app, or somewhere else? The check button marks it
  as watched, and the button beside "Watched" takes the mark off.
- Only what continues the main story is listed (AniList's sequels and
  prequels). Side stories and recap films are left out.
- A story told twice, such as Mugen Train (a film and 7 episodes), is one step:
  you choose, and the newer version is highlighted.
- When you finish a season, the app offers the film that comes next before the
  season after it.
- Fixed: downloading a film from a torrent could bring an episode of its series
  instead. Films are now looked for as films, with their own Arabic subtitles.
- A film in the Downloader shows its length and where it stands, with no
  episodes to choose.
- The Library calls a film a film: "Film, 2 h 20 min" and "Watch the film", not
  "0 of 1 watched" and "Resume episode 1".
- Fixed: the app sometimes crashed right after its window closed. Nothing was
  lost, but Windows recorded a crash each time.
- Fixed: a downloaded film counts in Watch order, and moves to Completed once
  watched, also when its website was found meanwhile.
- Fixed: a torrent with long file names stopped at once, and the app said
  nobody was sharing it. Its temporary folder is shorter now, and when Windows
  still can't create the files, the app says so.

### ⏮️ Pick a later season, and start from the first
<!-- app: Follow, add or download a later season, and the app shows the watch order, so you can start from the first season instead. -->
<!-- also: Library and Search: Pick a later season, or click a coming one in Anime news, and the app shows the ones to watch first. -->
- When you follow a season, add it to the Library or press **Download** on it in
  Search, and haven't watched the ones before it, **Watch order** opens by
  itself. Choose the first season instead, or **I've watched them** to mark the
  earlier seasons as watched.
- In the Library, seasons marked as watched are ticked, so **Play** and
  **Download** go on from the one you added.
- A first season followed this way has its episodes ready to download in the
  Watchlist, from episode 1.
- It doesn't ask when an earlier season is already in your Library, Watchlist
  or Downloader, or when only a film comes before.

### 📣 Catch up before a new season
<!-- app: Click a coming season in Anime news to see its watch order and download the seasons before it. -->
- Click a coming season in Anime news, or choose **Watch order** in its menu, to
  see the whole story in order, with **Download** on every season that is out.

### 🧾 Failed downloads say why, and your data is backed up
<!-- app: The Library's history says why a download failed, and Settings > Help can restore your data from the last 7 days. -->
<!-- also: Downloads: Failed downloads say why, and Settings can restore your data from the last 7 days. -->
- The Library's history says why an episode failed ("No torrent was
  found", "the torrent stopped at 43%"), not only how many did.
- Episodes you cancelled one by one are kept as cancelled, not failed. Older
  lines are corrected too.
- A website download is no longer counted as finished when the browser couldn't
  start, or when the file was damaged or had no video in it. A bad file now
  sends the app to the episode's next server.
- Your settings, Library and Anime news are copied once a day, and the last 7
  copies are kept. Settings > Help > Backups goes back to one, and keeps what you
  had so you can undo it.
- The logs of the last 10 sessions are kept (the logs folder). They were deleted
  at every start.

### 🔄 Safer, quieter updates
<!-- app: Updates download in the background, show what's new first, and go back to the version you had if the new one doesn't open. -->
- A new version downloads **in the background**, and nothing pops up over what you
  are doing. The update button in the sidebar shows how far it is, and is filled in
  when the version is ready.
- Click it to see what's new and choose: **Restart now**, **When I close the app**, or
  **Skip this version**.
- Updates never stop a download. While episodes are downloading, you can choose to
  update when they finish.
- The app stays open while the new version is prepared and tried, and closes only
  for the swap. A small window shows that it is updating.
- A download that is cut off **goes on where it stopped** when you're back online,
  also after a restart.
- If the new version doesn't open, **the version you had comes back** by itself. The
  app says why, once, and doesn't offer that version again unless you check for
  updates.
- The installer says "installed" only once the app has opened. Before, it said so
  before the files were in place.
- Fixed: updating the portable version put a second copy in
  `C:\Auto Episodes Downloader` and left the portable one old. It now updates its own
  folder. This works from the next update on: get this version's portable ZIP by hand.
- Fixed: no desktop shortcut was made when the Windows user name had letters from
  another language than Windows itself.

### 🔒 Safer downloads and saved keys
<!-- app: Saved keys are encrypted by Windows, only the video is taken out of an archive, and Settings > Help can turn virus scanning of the app's folder back on. -->
<!-- also: Safety: Saved keys are encrypted, and Settings > Help can turn virus scanning back on. -->
- Your Discord, cloud, translation and captcha keys are encrypted by Windows for
  your account, in the settings and in the daily backups. On another PC, enter
  them again.
- Only the video is taken out of a downloaded archive. An archive could write
  files outside its folder before.
- The installer no longer tells Microsoft Defender to skip the app's folder. If
  an older version did, **Settings > Help > Virus scanning** undoes it.
- The hidden browser runs with Chrome's own protection on.
- The app asks before it imports a show that brings its own scripts.
- An update without a checksum is never installed, and only administrators and
  your account can change the installed program.
- Cloud service: only its owner can start a check, and it opens supported anime
  sites only. Whoever hosts it sets `AED_CHECK_TOKEN` (see the deployment guide).
- Fixed: the Download button in a Discord message did nothing for a show with an
  apostrophe in its name, such as Hell's Paradise.

### 🎧 Subtitles in time with the sound
<!-- app: Arabic subtitles from another release are matched to the episode's own sound, and the Library can fix the timing of ones you have. -->
<!-- also: Subtitles and playback: Fix the timing of Arabic subtitles from the Library. -->
- Arabic subtitles made for another release are compared with the episode's
  sound and moved into place, also when that release was cut differently halfway.
- An episode without English subtitles to compare with can now get Arabic ones
  too: the sound tells whether they are the right episode's.
- A show's "…" menu in the Library has **Fix subtitle timing**, for the
  subtitle files its episodes already have. It can be undone.
- Subtitles matched to the English lines are up to 0.1 s more exact.
- Fixed: about one line in ten of a re-timed `.srt` subtitle came up to 0.9 s
  late.

### ⏭️ Skip opening in the installed app
<!-- app: The installed app finds openings and endings from the audio again. Episodes it missed are looked at when you open the Library. -->
- Fixed: the installed app couldn't find openings and endings from the audio, so
  "Skip opening" only had times from AniSkip. Episodes it missed are looked at
  the next time you open the Library.

### 🧭 Where a download comes from
<!-- app: Active Tasks says whether episodes come from a torrent or the website, and why it switched. -->
- Active Tasks says whether the episodes come from torrents or the website. When
  it switches, it says which episodes and why ("Episode 11 comes from the
  website: no torrent was found").
- After a switch, the count covers the whole download, not only the website's part.

### 🎨 Red and cyan edges beside lines are gone
<!-- app: The anime picture profile now lines up shifted colours, so red and cyan edges beside outlines disappear. Re-apply the shaders to get it. -->
<!-- also: Subtitles and playback: Red and cyan edges beside outlines are gone in anime. -->
- In some anime the red and blue parts of the picture sit slightly off the green
  one, which leaves red and cyan edges beside every line. **Colour de-halo** now
  measures how far off they are and moves them back. Before, it only muted the
  colours, and most of the edges stayed.
- Lines get a little sharper with it, and shows without the problem are left as
  they are. 4K episodes improve less than 1080p ones.
- Re-apply the shaders in **Video Player → Picture quality** to get it.

### 🖱️ Copy an anime's name
<!-- app: Drag over an anime's name to select it, then press Ctrl+C to copy it. -->
- Anime names can be selected and copied wherever the app shows them: drag over a
  name, or double-click a word of it, then press Ctrl+C or right-click it.
  Clicking a card still opens it.
- Start selecting a name that is cut off with "…" and all of it appears, so you
  can select any part. It goes back to its short form once you copy it or click
  elsewhere.

### 🔧 Small fixes
<!-- app: Clearer seeder numbers, and no leftover temporary files. -->
- This window is six pages at most: the main features with a picture, then a short
  list of the rest. "View all release notes" on the last page shows everything.
- In Anime news, the date is right under a name again: at some window widths, one
  to two lines were left empty between them.
- A torrent says "connected to 6" instead of "6 seeders": it is how many of
  the release's seeders the download uses right now, not how many there are.
- Folders left in Windows' temporary files, when the app closed while reading an
  episode's sound, are removed at the next start.
- The Watchlist's "…" menu looks like the Library's.
- A show you stopped following, or took out of the Library, right after adding
  it no longer comes back when its website is found.

### 📋 Buttons on each Library show
<!-- app: Each show in the Library has its own buttons: play or download, open its folder, and its episodes. -->
- Each show has buttons that are always in view: play or download, open the
  folder its episodes are in, and episodes and history.
- The "…" menu keeps the rest. Each list has its own icon, groups are set apart by space instead of lines, and
  how many openings were found stands in grey at the right.
- What needs downloaded episodes is left out until there are some, and removing a
  show says that its episodes stay on the disk.

### ⭐ Ratings in Top anime
<!-- app: Each show in Search's Top anime tab now has its AniList rating. -->
- Search > Top anime shows each show's AniList rating under its name, out of ten.

### 📰 Whole posters and names in Anime news
<!-- app: In "New season coming", every poster and every name is shown in full. -->
- "New season coming" shows each picture whole. AniList has only a wide picture
  for some seasons, and just its middle was shown.
- Names are no longer cut short, and the last poster is no longer cut by the
  window's edge: the posters are sized so that a whole number of them fits.
- The row slides at the screen's refresh rate, a touchpad swipe moves it one
  page, and "View all" no longer shakes the page.

### 🌐 Website downloads, redesigned
<!-- app: Website profiles is now Website downloads: your shows on the left, and one list of servers for all the shows on a website. -->
<!-- also: Downloads: Website downloads are easier to manage: your shows on the left, one list of servers for each website. -->
- Settings > Websites opens a new page in place of Website profiles: your shows,
  grouped by website, and next to them the chosen show's address and the servers
  its episodes can be downloaded from.
- The servers belong to the website. A change is saved for every show that shares
  them, and the Save button says how many. New shows on that website get your
  list too.
- Steps read as sentences ("Press "Mediafire", then wait 5 s") instead of XPaths.
- A server you edited says so, and one click brings the app's version back. A new
  order or one edited server no longer stops the app from updating the others.
- Leaving with unsaved changes asks first, and a show can't be saved under
  another show's name, which used to replace that one.

### 🎯 Always the anime you chose
<!-- app: Downloads only take releases of exactly the anime, season and episode you chose. -->
- Torrents are matched by the show's AniList entry instead of only its name, in
  the Downloader, the Watchlist, Search and the borrowed subtitles. Fruits
  Basket (2001) no longer gets the 2019 remake, and Fullmetal Alchemist no
  longer gets Brotherhood.
- The second half of a season gets its own episodes: SPY x FAMILY Part 2 Ep 2 is
  the release named S01E14, not season 2's Ep 2.
- With several episodes chosen, the release list says that one release is for all
  of them, in its title and on the Download button.
- Downloads are checked too. Two or three small pictures from each new episode
  are looked up on trace.moe, which says what anime and episode they're from. A
  wrong file is set aside, never deleted, and the app tries another release. It
  allows 100 searches a day; episodes past that are checked later. Settings >
  Downloads turns it off.
- An episode title in a release's file name must be the right episode's, and a
  video much shorter than the episode isn't taken for it.
- Another season's episode with the same number, films, specials and fan re-cuts
  are left out.
- A release whose name doesn't say which anime it is comes last in the list, with
  a note, and is never downloaded by itself.
- AniList's answer about each show is kept, so this also works while AniList is
  down. A show it never told about is only downloaded by hand until it answers.

### 📥 A download queue, and the app stays usable
<!-- app: Add more episodes while a download is running, and keep using the app. -->
<!-- page: 2 Queue your downloads -->
<!-- picture: queue.jpg -->
- The sidebar no longer locks while a download runs. Search, the Library, the
  Watchlist and the rest work as usual, and the download goes on.
- Pressing Start during a download asks: add it to the queue, or stop the
  current one and start this. Queued downloads start by themselves, one after
  the other, and the app stays on the page you're looking at.
- Active Tasks shows which anime is downloading, with its poster, and under it
  "Up next": the waiting downloads, to move up, remove or clear. Undo brings
  back what you took out.
- "Cancel downloading" with downloads waiting asks whether to cancel just this
  one, or the queue too.
- The queue survives closing the app or a crash: the next launch offers it
  together with the unfinished download.
- What has finished stays listed on Active Tasks while the queue goes on, with
  the episodes that failed and "Try again". Before, the next download replaced
  the result, and a run in which every episode failed left nothing to retry.
- The PC no longer goes to sleep by itself while something downloads or waits
  its turn. The screen still turns off, and it may sleep while paused.
- "When everything is done" on Active Tasks: put the PC to sleep or shut it down
  once every download has ended. A one-minute countdown comes first, and the
  choice is for that time only.
- Episodes that failed are remembered when the app closes, and Active Tasks
  offers them again at the next start.
- Settings that were forgotten at every restart are kept: Free up space in the
  Library, how many downloads run at once, and opening episodes in mpv.net.
- The disk space check counts everything still to download before the one you
  add. Watchlist and Discord downloads that may not fit now say so.
- A profile that is downloading or waiting can't be renamed or deleted, and the
  app's browser can't be opened, until the download is done.
### 📅 Search shows the seasons before you type
<!-- app: Before you type, Search shows this season's anime, two seasons before and after it, and the top anime of all time. -->
<!-- also: Library and Search: Browse this season's anime, and the top ones with their ratings, before you type. -->
- Search no longer opens on an empty page. Before you type, it shows the
  anime airing this season, most watched first. Tabs switch to the two
  seasons before it, the two coming after it, and the top anime of all time.
- A coming season's shows say when they start ("starts 10 Jan"). They have no
  Download or Library button, since nothing is out yet: only the megaphone,
  which follows it in Anime news. Clicking one says when it starts.
- A show that isn't airing (finished, or not out yet) has Anime news's
  megaphone instead of the Watchlist's heart. The Watchlist looks for new
  episodes and such a show has none coming, so the megaphone follows it in
  Anime news instead. That tells you when its season starts, or when a new
  season is on the way. Shows followed there keep a small megaphone on their
  poster.
- A show airing now says which episode comes next and when, in your PC's
  time: "Ep 11 of 24, Sun 18:30", or "tomorrow 18:00".
- Clearing the search box brings the seasons back. Each page is kept for
  12 hours, so switching tabs doesn't ask AniList again.
- When AniList can't be reached, a tab shows the page it saved last time
  and says how old it is ("Saved 3 hours ago"), instead of an error.
- Posters show up fast. This season's are fetched a few seconds after the app
  starts, and the other tabs' while you look at one, so a tab opens with its
  posters (about 0.2 s). Posters not fetched yet load about a third faster
  than before.

### ✏️ Sharper icons
<!-- app: The sidebar's and the poster buttons' icons are bolder and sharper, and the open page's icon is filled in your accent colour. -->
<!-- also: Appearance: Sharper icons, text that is easier to read, and the same layout on every page. -->
- The sidebar and the app's icon buttons use new, bolder icons. Their thicker
  lines stay crisp at 125 % and 150 % display scaling, where the old thin
  lines went grey and soft.
- The open page's icon in the sidebar is filled in your accent colour.
- A poster's buttons sit on solid squares, so they look the same on a light
  poster as on a dark one. A followed show's heart or megaphone is filled in
  your accent colour, on the same square where its button was, so nothing
  moves when the pointer leaves the poster.
- Library's icon is now a stack and Video Player's is a screen with a play
  sign. Anime news has a simpler megaphone.
- Buttons with text, menus, empty pages and What's new use the same new
  icons, in a lighter weight, so every icon in the app matches.

### 🔎 Search reaches animerco when its connection is reset
<!-- app: Search tries again with a new browser when animerco resets the connection, and names the site that failed. -->
- Now and then animerco reset every connection of the hidden browser Search uses,
  until the app was restarted. Search now replaces that browser and goes on.
- When a site doesn't answer, the message names that site only. Before, it said
  both couldn't be reached, even with witanime read.

### 🎯 The release picker recommends the right show, and a faster one
<!-- app: No more look-alike shows among the releases, and the recommended one downloads faster. -->
<!-- also: Downloads: The release picker recommends faster downloads, and only of the anime you chose. -->
- Releases of another show with a similar name are left out: Monster's list had
  Re:Monster, a 2026 series and a 2017 one, and recommended Re:Monster.
- A release with Arabic subtitles that few people share is no longer recommended
  over a widely shared one, which takes the Arabic from it after the download.
- Each release shows how long it will take and its size on the right, lined up
  to compare. The time comes from the speed of your last torrents, those from
  before this version included; with none yet, the row says "Fast download" or
  "Slow download". Where a release was found is in the tooltip.
- With Windows scaling at 125%, a pink line no longer stays under the greyed-out
  Download button, nor a strip of the old rows when no release matches.

### ⌨️ Keyboard shortcuts, and a log when something goes wrong
<!-- app: Ctrl+F opens Search, Ctrl+1 to Ctrl+7 open the pages and F5 checks the page again. The app also tells you when something goes wrong. -->
- Ctrl+F opens Search, ready to type. Ctrl+1 to Ctrl+7 open the pages in
  the sidebar's order (the sidebar's tooltips say which). F5 checks the open
  page again: Search, the Watchlist, Anime news, or the Library's folder scan.
  Esc empties the Search box. They do nothing while a download runs, since
  the sidebar is locked then.
- When something goes wrong unexpectedly, the app keeps going and now tells
  you, with a button to the folder holding the details. It tells you at most
  once every ten minutes.
- The app now keeps a log, app.log, of what it did in this session and what
  failed along the way: a site that didn't answer, a poster that didn't load,
  a download step. Before, these left no trace. Settings has a new Help
  section listing the shortcuts, with a button that opens the folder.
- A download that stops on an unexpected error now says where to look
  instead of "Check console", which the installed app doesn't have.

### 📐 One layout across every page
<!-- app: Every page now starts at the same left edge, with the same title, section headings, empty states and button sizes. -->
- Every page shares one width, so the title and content no longer move left
  or right when you switch pages. Settings and Video player keep their narrower
  forms, but they now sit at the left edge instead of the middle.
- The same title size, section headings with a count ("Airing now 3"), and
  empty states (an icon, a title, a hint and a button) on every page. With
  nothing followed, the Watchlist offers **Find anime** and hides
  **Check all** and **Download all**.
- Setting rows are separate rounded tiles. Settings tabs mark a missing key
  with an amber dot, and point at a tab to see what it holds.
- Colours mean the same thing everywhere: amber for new episodes waiting for
  you (on the Watchlist too), mint for what is ready, red only for failures.
- Anime news: airing cards fill the row, **Find to download** is a smaller
  button, and coming dates are white. The header reads "Tracking 29 shows.
  Last checked …", with where they come from in its tooltip.
- No more "·" separators: "Episode 12 airs Thu 24 Dec", "Airing, Ep 6 on …".
- Settings says what each setting does in a line under its name, as the Video
  player does, instead of behind an ⓘ icon.
- The Library's Continue row shows the two anime you played last side by side
  (one alone fills the row) instead of one card on half the width.
- The download screen has the page's title ("Downloading", "Paused"), ground
  and edges, episode tiles like the setting rows, "3 of 8 episodes
  downloaded", and its status in plain words and the app's colours.
- The Downloader's cover picker is as wide as the covers it shows, so its
  arrows sit beside them. Two-line titles on Anime news break evenly.

### 🎞️ Sharper episodes: Bilibili copies go last
<!-- app: Releases made from Bilibili's or iQIYI's stream (about a third of Crunchyroll's quality) now come after the others. -->
- Releases made from Bilibili's or iQIYI's stream carry about a third of the
  picture data of Crunchyroll's (3.3 vs 9.9 Mbps for Black Clover), and the
  show's film grain turns into blocky noise. Another well-seeded release of the
  same resolution now comes first, even over the group you picked last time.
  When there's nothing else, a Bilibili release is still taken.
- The release list now names them "Bilibili stream" / "iQIYI stream" instead of
  "Streaming copy".

### 💬 Arabic from other releases works again
<!-- app: Arabic subtitles are found again in other releases of an episode, and the Library's Find Arabic subtitles looks there too. -->
- Arabic subtitles in another release of an episode (Erai-raws' MultiSub
  ones carry Crunchyroll's Arabic) were no longer found, so the episode was
  translated with Gemini instead. AnimeTosho now lists a one-file release's
  subtitle tracks for the whole release rather than for its file, and the app
  reads both.
- The Library's **Find Arabic subtitles** looks in other releases first too, so
  an episode translated with Gemini can get the real Arabic subtitles. The
  message says "From another release of the episode".

### 📰 Anime news, redesigned as shelves
<!-- app: See what's airing now, and browse upcoming seasons by release date. -->
<!-- page: 5 Anime news, redesigned -->
<!-- picture: anime-news.jpg -->
- **Airing now** is a row of cards: the poster, the next episode and its
  date, and **Find to download** / **Find in Search**.
- **New season coming** is a sideways shelf of posters with the start date
  under each. Its arrows move it a page at a time, and **View all** opens it
  into a grid. The **Coming** filter always shows the grid.
- **Waiting for news**, **Finished** and the rest are short lists, one line
  each: when the season ended and whether its story goes on ("Ended 16 Dec
  2026. Story still running"). The rest of the detail is on hover.
- Sharp posters for the anime you follow: each shows AniList's full-size cover
  (460 px instead of the 100-px thumbnail from the search list), and it is the
  cover of the season shown, so a coming sequel has its own poster. Existing
  covers are swapped with the next check.
- "New" sits on the poster or beside the name; the "Following" tag is gone
  (the ⋯ menu still offers **Stop following**).
- The page is grouped under a heading per state, each with its count:
  **Airing now**, **New season coming**, **Waiting for next season** (latest
  pinned first), **Waiting for news**, **On hold**, **Finished**.
- **New season coming** is sorted by start date, soonest first. A month comes
  after its exact days ("10 January 2027", then "January 2027"), a year after
  its months, and "No date yet" goes last. Before, it was alphabetical.
- **Waiting for news** puts the season that ended most recently first.
- **New** puts the latest news first.
- Names sort as people read them: "[Oshi no Ko]" under O, "Season 2" before
  "Season 10".
- A date that has gone by before the next daily check says so: **Aired** or
  **Was due** instead of "Next episode" or "Starts".

### 🖼️ New: preview frames on mpv.net's seek bar
<!-- app: Hover over mpv.net's seek bar to see a preview of that moment. Arabic subtitle files in the old Windows encoding now show correctly. -->
<!-- also: Subtitles and playback: Hover over the player's seek bar to see a preview of that moment. -->
<!-- picture: seek-preview.jpg -->
- Hover the mouse over **mpv.net**'s seek bar and a small preview of that
  moment appears above it, with the chapter's name. The app installs it with
  its other mpv.net scripts (thumbfast and mpv's standard controls with
  preview support); an `osc.lua` you put there yourself is left alone.
- Arabic subtitle files saved in the old Windows Arabic encoding instead of
  UTF-8 now show as Arabic. mpv used to read short ones as Cyrillic letters.

### ⏭️ New: openings on the seek bar, and Play next episode
<!-- app: See openings and endings on the seek bar, and start the next episode when the ending begins. -->
<!-- page: 4 Skip openings and play the next episode -->
<!-- picture: play-next.jpg -->
- An episode's opening and ending show as marks on **mpv.net**'s seek bar, and
  hovering over them says **Opening** or **Ending** over the preview. A
  release's own named chapters are kept.
- As the ending starts, **Play next episode ▸ K** shows in place of **Skip
  ending**, the same way as **Skip opening**: the text for 10 seconds, and K
  plays the next episode until this one ends. When the ending isn't known, it
  shows 15 seconds before the end.
- Turn it off on the **Video Player** tab, under **Openings, endings and next
  episode**.

### ⚙️ New: a simpler Downloader, and one place for settings
<!-- app: The Downloader now only asks what to download. Folder, sounds, notifications and the rest moved to the new Settings page. -->
<!-- picture: downloader.jpg -->
- The **Downloader** asks only what to download: the anime, where from, and
  which episodes. It shows the anime as your Library knows it (cover, episodes
  downloaded and watched) with one click to select the episodes not downloaded
  yet, where the episodes are saved, and your recent downloads.
- **Settings**, at the bottom of the sidebar, holds everything else: the
  download folder, concurrent downloads, the hidden browser, the FHD/HD choice,
  where Watchlist downloads come from, the SubDL key, the notification sound,
  Windows notifications, the Discord webhook and cloud notifications.
- The **Profile Manager** left the sidebar. Open it from Settings, under
  **Websites**, or with **Create Profile** in the Downloader.

### 🧲 New: download from torrents, with Arabic subtitles
<!-- app: Download episodes from torrents. If Arabic subtitles are missing, the app looks for them in other releases and can translate them if needed. -->
<!-- page: 1 Download from torrents -->
<!-- picture: torrent-releases.jpg -->
- **Torrent first, the website as a backup:** episodes come from a torrent
  when there is one, and from the profile's website for any episode no
  torrent has, in the same run. The Downloader no longer asks; change it
  under **Settings → Downloads → Where episodes come from** (or pick "The
  website only"). The profile still names the anime and its folder.
- **Choose the release**, like in Harbor: on Start, the releases of the
  first episode are listed with their resolution, codec, size, seeders, group
  and whether they carry Arabic subtitles, with resolution and codec filters.
  **Recommended** ones (Arabic in the file, or SeaDex's pick) come first.
  The next episodes follow the same group, resolution and codec. When no
  torrent has the episode yet, **Download from the website** is one click.
- **Torrentio as the second search** (the add-on Harbor uses): its releases
  from nekoBT, The Pirate Bay and other trackers join the list (4K re-encodes,
  scene releases, the right episode out of a season pack), and an episode Nyaa
  doesn't have is looked for there before giving up.
- **Watchlist and Discord downloads** do the same, looking for the release
  you picked last (1080p before your first pick).
- With torrents first, the episode boxes go past the website's last episode:
  torrents often have an airing show's new episode first.
- **Settings → Subtitles**, one place for where Arabic subtitles come from:
  the SubDL and Gemini keys, each marked **Set** or **Missing**, and what to do
  when SubDL has nothing yet (translate, Google Translate only, or wait).
- **Machine translation when SubDL has nothing yet:** the episode's English
  subtitles are translated to Arabic, by Gemini with a free Google AI Studio
  key (the whole episode at once, so it reads naturally), or by Google
  Translate without one. Gemini gets the show's characters and
  their gender from AniList and works out who is talking to whom in each
  line, so girls are spoken of and to in the feminine (ماذا ستفعلين؟، أنا
  سعيدة). Torrent episodes no longer go to the
  website for want of Arabic; it only takes episodes no torrent has.
- **Japanese voices by default:** in releases with an English dub too
  ("dual audio"), mpv.net now starts on the Japanese track, even when the
  release lists the dub first. Dub-only files are left as they are. Turn it
  off under **Video Player → Subtitles & audio**.
- **Best releases of finished shows:** the release list now shows
  [SeaDex](https://releases.moe)'s pick for a finished anime (the
  community's best Blu-ray encode, often with fixed subtitles) at the top,
  marked "Best release on SeaDex". Each episode downloads just its own file
  from the season's torrent. Airing shows are unchanged.
- More SubDL subtitles fit: one made for a release with a different cut,
  frame rate or lots of on-screen effects is re-timed to your episode
  ([alass](https://github.com/kaegi/alass)) instead of being skipped for a
  machine translation. It's kept only if it then lines up with the
  episode's English subtitles.
- **Find Arabic subtitles** in the Library (the ⋯ menu, and next to each
  season in Episodes and history): swaps a machine translation for SubDL's
  human one once SubDL has it, and translates episodes that have nothing. A
  window in the middle of the app shows which episode it's on, what it's
  doing and a progress bar; **Hide** lets it finish in the background.
- Releases with Crunchyroll's Arabic track (Erai-raws) are picked first. They
  play with official Arabic subtitles: mpv.net now switches to a file's Arabic
  track on its own, even when the release marks English as the default.
- Other releases get an Arabic subtitle file, kept in a **Subtitles** folder
  inside the anime's folder and loaded by mpv.net on its own: from
  [SubDL](https://subdl.com), lined up with the release's timing. SubDL needs
  a free API key, entered in **Settings**.
- **Pick any release, keep the Arabic:** when you choose a release without
  Arabic subtitles and another one in the list has them, the episode gets that
  release's Arabic track, lined up with yours. Only the subtitles are fetched,
  not the other video. The release list says so under the release. An
  episode still waiting for Arabic asks those releases first each time it's
  checked again, as a new episode's subtitles reach AnimeTosho a while
  after it comes out.
- **Free up space** deletes an episode's subtitle files with it, and the
  **Subtitles** folder once it's empty.
- Sharing stops as soon as an episode is complete. While a torrent downloads,
  it shares pieces with other people; that's how BitTorrent works.

### 🔒 Safer downloads
<!-- app: The app now checks its helper programs before running them, and tells you when a newer mpv.net is out. -->
<!-- picture: mpvnet-update.jpg -->
- **mpv.net update reminder:** once a week the app checks for a newer mpv.net
  and, when there is one, says so with a notification. The **Update** button
  in **Video Player** installs it. Newer versions fix playback and security
  bugs.
- The helper programs the app runs (aria2c for downloads and torrents, UnRAR
  for RAR archives) are checked against a fingerprint before use, whether
  installed, bundled or downloaded. A copy that doesn't match is replaced, and
  a download that doesn't match is thrown away, never run.
- Torrents no longer announce themselves to other devices on your home network.
- Subtitle zips too big to be subtitles are skipped without being unpacked.

### ⏭️ Skip opening from the first episode
<!-- app: "Skip opening" now works from a season's first episode: until there are 3 to compare, the times come from AniSkip. -->
<!-- picture: skip-opening.jpg -->
- Finding an opening from the audio needs 3 episodes in the folder, so the
  first two of a new season had no **Skip opening**. For those, the app now
  asks [AniSkip](https://aniskip.com), a shared database of skip times. Once
  the third episode is there, the times found from the audio replace them.
- Only times submitted for a release of the same length are used, so a
  different cut never skips part of the episode.
- The Library's **Find openings to skip** works with 1 or 2 episodes too.

### 🔤 New: your own subtitle style
<!-- app: Pick the font, size and look of English and Arabic subtitles in Video Player, with a preview. -->
<!-- also: Subtitles and playback: Choose the font, size and look of your subtitles. -->
<!-- picture: subtitle-style.jpg -->
- **Video Player → Subtitles & audio:** pick any font installed on your PC
  (each one shown in its own letters, with an Arabic sample when it has
  Arabic), and the size, bold, text colour and opacity, and an outline, a
  shadow or a box behind the text. A preview shows an English and an Arabic
  line as the player will.
- Works for English and Arabic subtitles alike, including the styled ones
  that come with torrent episodes: lines and signs keep their place.
  **Try in mpv.net** opens your latest download to check it.

### ⏩ New: the next season, when you finish one
<!-- app: Finish a season and the app offers the next one when it's out, or keeps the anime at the top of Anime news until it is. -->
<!-- also: Library and Search: Finish a season and the app offers the next one. -->
- When you watch the last episode of a season in your **Library**, the app
  looks for the next season on AniList, a few seconds after you close
  mpv.net, whichever tab is open.
- **Out already:** a window asks if you want to start watching it. **Start
  watching** puts it in the Downloader as an anime of its own, from a torrent
  first and the website as a backup.
- **Not out yet:** the anime moves to the top of **Anime news**, under
  "Waiting for next season", until a new season starts airing. **⋯ → Stop
  waiting for the next season** takes it off.
- A season you already have in the Downloader or the Library isn't offered.

### 🎨 Cleaner colours around outlines in anime
<!-- app: The anime picture profile now removes red and cyan edges beside outlines, and 4K episodes play smoothly with it. -->
- Some anime releases carry faint red and cyan edges beside dark outlines,
  and the anime profile's sharpening made them stronger. A new step in the
  profile, **Colour de-halo**, takes them out without softening the lines or
  touching their brightness. Re-apply the shaders in **Video Player →
  Picture quality** to get it.
- The anime profile's upscaler is now Anime4K's **Upscale 2× VL** instead of
  UL. Lines look the same, it takes a fifth less graphics-card time, and on a
  mid-range card episodes no longer drop frames.
- Anime plays with audio-timed frames from the first second. Smooth frame
  timing couldn't keep up with the anime upscalers, so every episode used to
  stutter for a few seconds before the player switched over by itself.
- **4K episodes on a smaller screen** no longer run the anime upscalers,
  which are made for smaller videos: on a mid-range graphics card they dropped
  most frames. A 4K episode already has the detail, so it now gets only the
  colour de-halo and plays smoothly.

### 🔤 Gemini translations work again
<!-- app: Translating subtitles to Arabic with Gemini works again: the app now asks Gemini 3.8 Flash. -->
- Every Gemini translation failed with "busy or too slow": Google had moved
  the model names the app asked for onto a model that was overloaded, or one
  that never answered. The app now asks **Gemini 3.8 Flash**, then 3.5 and 3.7
  Flash when one is busy. An episode takes 30 to 90 seconds.

### ✅ A clearer screen when downloads finish
<!-- app: When downloads finish, the screen says how many episodes landed and which failed, with Watch and Try again buttons. -->
- The finished screen says what happened: "4 episodes downloaded", or "10 of
  12 episodes downloaded" with the failed episodes named. It used to say "All
  downloads completed!" either way.
- The ring closes in your accent colour; when some failed, it shows how many
  landed and how many didn't.
- **Watch episode 9** names the episode it plays. When some failed, **Try 4
  and 7 again** downloads just those.

### 📅 Finished seasons leave the week board
<!-- app: A season that has ended is no longer on the Downloader's week board. Its episodes are still in the list of covers below it. -->
- A show whose season has ended (AniList says finished, and no episode is
  coming) is no longer on the week board, where it was listed under **Day not
  known yet**. Episodes of it you missed still show under today, and its
  Watchlist row says the season has finished.
- A show on a break, with no date for its next episode yet, keeps the day it
  aired on instead of losing it.

### 🧹 Easier to read, and the same everywhere
<!-- app: Secondary text is easier to read, checkboxes and focus lines follow your accent colour, and the Downloader opens on the first episode you don't have. -->
- Secondary text that was too dim to read comfortably (table headings,
  watched episodes, dates, counts) now uses the same grey as the rest.
- Checkboxes, focus lines and progress bars that were still Windows blue now
  follow your accent colour.
- Lighter text where many things sat side by side: the section tabs you
  aren't on, filter buttons, dropdown values, episode tiles and list titles.
- The Downloader opens an anime on the first episode you don't have yet,
  not on episode 1 or on one you already downloaded.
- **Anime news**: a show not found on AniList says so once instead of twice,
  and the filter is hidden when there's nothing to filter.
- **Watchlist**: nothing pushes the empty page down any more, and its
  **Check all now** looks like Anime news' **Check now**.
- **Hide the browser while downloading** is a switch, like the other on/off
  settings. The Downloader's folder button says **Browse**, as in Settings.
- Shorter labels in Settings (**Downloads at once**, **Download source**,
  **When 1080p isn't available yet**) and in the Library (**Resume episode 6**).

## 5.2.0 — 2026-11-04

### ✨ New: What's new after an update
<!-- app: After each update, this window shows what's new. To see it again, use Check for updates. -->
- The first launch after an update shows what changed, one page per new
  feature: **Next**, the dots or the arrow keys move through them, and a button
  on a page opens the tab it's about. Skipped several updates? It covers them
  all, up to the last three.
- To see it again, use **Check for updates**: when you're up to date, the notice
  has a **What's new** button.

### 🔁 witanime: Google Drive first
<!-- app: witanime downloads now try Google Drive first. Your profiles switch over by themselves, unless you changed them. -->
- New witanime profiles try **Google Drive first**, then Mediafire, wtsrv,
  Workupload, mp4upload, gofile and wahmi. The Google path is now called
  **"FHD - Google"**.
- Existing witanime profiles move to this order by themselves on the first launch
  after the update, if they still hold a flow the app shipped. Profiles you
  edited (a delay, an xpath, the order, a path added or removed) are left as they
  are. Spaces typed by mistake at the start or end of an xpath field don't count
  as an edit, and are cleaned up. This happens once: a profile imported after
  that keeps exactly what its file holds.

### 📰 New: Anime news tab
<!-- app: A new tab shows what's next for every anime in your Library: airing now, a new season coming, or finished. Search it to follow any other anime too. -->
- A new **Anime news** tab says what's next for every anime in your Library:
  **Airing now** (with the next episode's day), **New season coming** (with its
  start date when there is one), **Waiting for news** (the anime has ended but
  the manga or novel it adapts hasn't), or **Finished**.
- **Follow any anime**, even one that isn't in your Library: search for it at
  the top of the tab and pick it from AniList's results. It gets its news and
  notifications like the rest, marked **Following**; **Stop following** is in
  its **⋯** menu. Once it airs, **Find to download** searches the anime sites
  for it.
- The news comes from AniList, needs no account, and is checked once a day in
  the background. **Check now** asks straight away.
- A wrong match is fixed from the **⋯** menu: **Not the right anime?** lists
  AniList's entries to pick from, and the show keeps that pick.
- A Windows notification says when a season is announced, gets a date or starts
  airing; clicking it opens the tab on **New**, the news of the last 7 days. It
  can be turned off at the bottom of the tab. Airing shows are listed by their
  next episode, soonest first.
- **Finished** means the anime and its source have both ended. AniList can't
  tell whether the whole story was animated.

## 5.1.0 — 2026-10-30

### ⏭️ New: skip openings and endings
<!-- app: The app finds each episode's opening and ending. Press K in the player to skip them. -->
- Once an anime has **three or more episodes** downloaded, the app finds each
  episode's opening and ending by itself, from the audio: the songs repeat from
  one episode to the next, wherever the episode puts them. It runs in the
  background after each download (about a second per episode), works offline
  and needs nothing extra installed.
- In mpv.net, **"Skip opening ▸ K"** shows for 10 seconds; **K** jumps to the
  end of the opening any time until it ends. Outside it, K does nothing.
  Endings skip to the end of the song, so a scene after the credits still plays.
- Video Player tab: openings and endings can each be **Off**, **Ask** (default
  for openings) or **Skip automatically** (K within 5 seconds goes back).
  Endings start Off.
- Library: the **⋯** menu shows how many openings were found and can look again.

### 🧹 New: free up space
<!-- app: Watched episodes can be deleted for you to save space. Turn it on in the Library. -->
- Library → **Free up space**: delete episodes after you watch them, keeping the
  last 1, 2, 3 or 5. Off until you choose a number. Deleted episodes go to the
  **Recycle Bin** or are **deleted permanently**, your choice.
- Only episodes you watched to the end in mpv.net are deleted on their own --
  never ones ticked by hand or skipped over, never the one you're on, and always
  at least 3 per anime. "Download missing" doesn't bring them back.
- In an anime's details: **Keep every episode** for the shows you rewatch, and
  **Delete watched** to clear one anime now (it asks first).

### 🎬 Video Player
<!-- app: Shortcuts work on any keyboard language, playback is smoother, and both picture profiles look better. -->
- **Shortcuts work on Arabic, Russian and Hebrew keyboard layouts**: with one
  of those active, mpv.net ignored letter shortcuts (K, P, Ctrl+S...). They now
  do the same as on an English layout. Installed automatically.
- **Check for updates** for mpv.net: the button now also looks for a newer
  mpv.net release and offers **Update** (through winget). If winget doesn't
  have the new version yet, or mpv.net wasn't installed with it, you get a link
  to the download page instead.
- **Smoother playback on high-refresh screens**: every frame is now shown for
  the same length of time (no uneven 12/13-refresh stepping on a 300 Hz
  monitor), without inventing in-between frames. If a profile is too heavy for
  your GPU and frames start dropping, the player switches that profile to the
  old timing by itself (a message says so), and back for lighter profiles. F12
  switches by hand.
- **Better series and movie profile (F2)**: natural skin, foliage and faces
  instead of the over-sharpened "oil painting" look, with detail at the
  original's level and about a quarter less halo. Also lighter on the GPU.
- **Best-quality anime profile (F1)**: Anime4K's largest models, tuned against
  a clean release of the same episode: sharper and cleaner than before, no
  over-sharpened outlines and no coloured fringes beside black lines. Needs a
  high-end GPU; on a weaker one, playback drops to the old frame timing by
  itself. The first use takes a few seconds to prepare (up to about 30 s on some
  systems). Two profiles now: F1 anime, F2 series and movies.

## 5.0.0 — 2026-10-12

### 📚 New: the Library tab (replaces History)
<!-- app: Everything you watch, in one place: what you're watching, what's next, and one click to continue. -->
- **Watching / Watch later / Completed** lists for every anime you download or
  save from Search, with a **Continue watching** strip that plays the next
  episode in one click.
- **Tracks what you watch automatically.** Episodes you play in mpv.net are
  ticked off (90% in counts as watched) — even while the app is closed. Progress
  is saved every 30 seconds, so a player crash loses at most half a minute.
- **Brings in what you already have.** The first time you open it, every anime
  in your download folder is added, with what you had already watched in
  mpv.net, and their posters are looked up. Newer mpv.net versions (7.1 and
  later) keep where you stopped in a different folder; both are read.
- **Per-anime history and sources.** Each anime keeps its own download history,
  and each episode shows the website it was downloaded from.
- **Continue downloading** gets the episodes the site has that aren't on disk yet.
- **Episodes and history** window: tick episodes and change the status, then
  press **Done** to save or **Close** to discard.
- Every download now shows up in the Library, including ones from a profile you
  never added there.
- **Keyboard shortcuts** (button next to *Scan anime folder*), working from
  anywhere in Windows:
  - **Open the Library** — jumps there instantly when the app is open, starts
    on it when it isn't.
  - **Continue watching** — continues the anime you watched last in mpv.net,
    without opening the app at all: an episode you stopped part-way resumes
    where you left off, otherwise the next one starts. If it isn't downloaded
    yet, the app opens on the Downloader with that anime and its missing
    episodes already selected.
  - Any key with Ctrl, Alt or Shift; the app checks it against Windows, other
    shortcuts and running apps, lets you test it live, and repairs a shortcut
    that stopped working when it starts.

### ⚡ Opens faster
<!-- app: The app opens about a third faster. -->
- The window appears about a third sooner: it no longer waits for the cloud
  check before opening, the other tabs are built right after the window shows,
  and libraries the app never uses are no longer loaded at launch.

### ⬇️ Downloads
<!-- app: Downloads try another server when a link is dead, and check for free space before they start. -->
- A download link that turns out to be dead now makes the episode try its next
  server, instead of counting it as downloaded.
- Episodes with no working FHD mirror fall back to HD.
- Before starting, the app checks there is enough free space on the download
  drive and the temp drive.
- When witanime shows the hidden browser its "session expired" screen, the
  download carries on in a visible browser instead of failing every server.
- Hidden download browsers no longer steal focus or pop up windows (ads
  included), and stay out of the taskbar and Alt+Tab.
- A season's last episode is saved with **(Final)** in its file name.
- Loading an anime that already has a profile opens that profile instead of
  making a copy, and its episode range grows as new episodes come out.

### 🔔 Notifications
<!-- app: Windows notifications when downloads finish or new episodes come out, and no more repeated Discord posts. -->
- **Windows notifications** when downloads finish and when new episodes are
  found (skipped while you are using the app).
- **Discord: each new episode is posted once.** No more repeats every 30
  minutes, and no second copy next to the cloud service's message.
- Downloading an episode from the Discord button now marks it as seen in your
  Watchlist.

### ✨ Look and feel
<!-- app: Smoother menus and tooltips that match the rest of the app. -->
- Every hint now uses the app's own Fluent tooltip, and dropdowns open smoothly
  instead of stuttering.
- mpv.net: **Ctrl+1** (shaders off/on) works again on newer mpv.net versions.

### 🔄 Updates
<!-- app: Updates can be checked for any time, cancelled, and retried if they fail. -->
- **Check for updates** button at the bottom of the sidebar.
- The update download can be cancelled, and a stalled connection no longer
  freezes the app.
- The downloaded setup is checked against the release before it runs, and the
  app closes normally to install it (your settings are saved first). You're
  warned if a download is still running.
- If an update fails, you can try again right away, and the reason is shown
  and written to `updater.log`.
- Updating works for Windows user names with an apostrophe or non-English
  letters.
- An update now replaces the app's files cleanly instead of copying the new
  ones over the old (old files were left behind), and leftover update
  downloads are deleted.
