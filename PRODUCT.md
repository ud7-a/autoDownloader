# Product

Auto Episodes Downloader (AED): a Windows desktop app that finds, downloads and
plays anime episodes, and follows weekly releases.

## Platform

web

(The app itself is a Windows desktop app in PyQt6 + qfluentwidgets, not HTML.
Design concepts and previews are made in HTML; the Qt code under `ui/` is the
implementation.)

## Stack

Python 3.13, PyQt6 6.11, PyQt6-Fluent-Widgets 1.11.2, Selenium + Chrome, aria2c,
mpv.net. Windows 10/11, high-DPI. Dark theme only.

## Users

Mainly the author: one anime fan who watches with Arabic subtitles, at a desk on
a wide monitor, usually in the evening. The app is also published on GitHub for
other people like them.

## Product Purpose

Keep a personal anime library current without effort: search a show, download
its episodes (from witanime / animerco, or Nyaa torrents with Arabic subtitles),
follow weekly releases, get told when a new episode or season arrives, and play
episodes in mpv.net with upscaling and skip-opening.

## Positioning

A downloader and library, not a streaming client. Episodes are files the user
keeps. Its neighbours are desktop media apps: Harbor, Stremio, Plex, Seanime,
Taiga, qBittorrent.

## Operating Context

Operate mode. Screens: Anime news, Search, Downloader and its progress screen,
Library, Watchlist, Video Player, Profile Manager, settings, dialogs. Used daily
in short visits (check what's new, start a download) and longer ones (browse,
organise). Downloads run for minutes; status must be readable at a glance.

## Capabilities and Constraints

- UI changes must not touch logic, threading, signals, config or Selenium code.
- Widget attribute names, label texts and button texts stay: tests find widgets
  by them.
- High-DPI rendering (`ui/styles.py` `render_scale`, `rounded_from_image`).
- Fast startup: no heavy imports on the launch path.
- Text contrast at least 4.5:1.

## Brand Commitments

- Dark and calm. Inspired by desktop apps that do a similar job, not by
  marketing sites.
- The old identity (generic Fluent dark, accent `#4cc2ff`, Segoe UI Variable) is
  being replaced (redesign brief, November 2026).

## Evidence on Hand

Real library content (titles, posters from the sites and AniList, air dates),
the current screens, and Harbor installed on the author's PC as a reference.

## Product Principles

- Status first: what's airing, what's new, what's downloading.
- Quiet until something needs the user.
- Skipping or deleting the wrong thing is worse than doing nothing.

## Accessibility & Inclusion

Keyboard reachable, visible focus, 4.5:1 text contrast. Anime titles are mostly
romaji with some Arabic; shortcuts work on Arabic, Russian and Hebrew layouts.
