# -*- coding: utf-8 -*-
import os
import sys
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
HANDLE = int(sys.argv[1])
BASE = sys.argv[0]
sys.path.insert(0, os.path.join(ADDON.getAddonInfo("path"), "resources", "lib"))

from maglan import MaglanClient, MaglanError  # noqa: E402


def log(msg):
    if ADDON.getSettingBool("debug"):
        xbmc.log("[plugin.video.maglan] %s" % msg, xbmc.LOGINFO)


def tr(sid):
    return ADDON.getLocalizedString(sid)


def client():
    profile = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    if not xbmcvfs.exists(profile):
        xbmcvfs.mkdirs(profile)
    return MaglanClient(ADDON.getSetting("base_url") or "https://rec.maglan.ru/",
                        profile,
                        demo_url=ADDON.getSetting("demo_url"),
                        page_param=ADDON.getSetting("page_param") or "page",
                        log=log,
                        session_id=ADDON.getSetting("session_id"))


def url(**kw):
    return "%s?%s" % (BASE, urlencode(kw))


def root():
    pages = ADDON.getSettingInt("pages") or 8
    for n in range(1, pages + 1):
        li = xbmcgui.ListItem("%s %d" % (tr(30010), n))
        li.setArt({"icon": os.path.join(ADDON.getAddonInfo("path"), "icon.png")})
        xbmcplugin.addDirectoryItem(HANDLE, url(action="page", n=n), li, True)
    xbmcplugin.endOfDirectory(HANDLE)


def page(n):
    c = client()
    try:
        cams = c.get_page(n)
    except MaglanError:
        xbmcgui.Dialog().notification("МАГЛАН", tr(30011), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    except Exception as e:  # noqa
        log("page error: %s" % e)
        xbmcgui.Dialog().notification("МАГЛАН", str(e), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    if not cams:
        xbmcgui.Dialog().notification("МАГЛАН", tr(30013))
    for cam in cams:
        li = xbmcgui.ListItem(cam.get("Name") or "Camera %s" % cam["ID"])
        thumb = c.thumb(cam)
        thumb += c.kodi_headers(thumb)
        li.setArt({"thumb": thumb, "icon": thumb, "fanart": thumb})
        li.setProperty("IsPlayable", "true")
        li.setInfo("video", {"title": cam.get("Name", ""), "mediatype": "video"})
        xbmcplugin.addDirectoryItem(
            HANDLE, url(action="play", n=n, id=cam["ID"]), li, False)
    xbmcplugin.setContent(HANDLE, "videos")
    xbmcplugin.endOfDirectory(HANDLE)


def play(n, cam_id):
    c = client()
    fmt = "hls" if ADDON.getSettingInt("stream_format") == 1 else "flv"
    try:
        stream, err = c.resolve_id(cam_id, fmt)
    except MaglanError:
        xbmcgui.Dialog().notification("МАГЛАН", tr(30011), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return
    except Exception as e:  # noqa
        log("play error: %r" % e)
        xbmcgui.Dialog().notification("МАГЛАН", str(e)[:80], xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return
    if not stream:
        log("no stream, server said: %s" % err)
        xbmcgui.Dialog().notification("МАГЛАН", "%s %s" % (tr(30012), err or ""), xbmcgui.NOTIFICATION_ERROR)
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return
    li = xbmcgui.ListItem(path=stream + c.kodi_headers(stream))
    li.setContentLookup(False)
    log("playing camera %s: %s" % (cam_id, stream))
    xbmcplugin.setResolvedUrl(HANDLE, True, li)


def router():
    p = dict(parse_qsl(sys.argv[2][1:]))
    action = p.get("action")
    if action == "page":
        page(int(p["n"]))
    elif action == "play":
        play(int(p["n"]), p["id"])
    else:
        root()


router()
